"""V3.1 read-only research enrichment. No orders; no provider data logged."""
import argparse, json, math, os, sqlite3, statistics, time, tempfile
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from urllib.request import Request, build_opener
from urllib.error import HTTPError, URLError
import scanner
from upstream_position_sizer import SizingParameters, calculate_position
from upstream_reaction_math import compute_daily_stdev, compute_zscore_1d

def read(db,sql,args=()):
    if not db.exists(): return []
    try:
        with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=5) as con:
            con.row_factory=sqlite3.Row
            return [dict(x) for x in con.execute(sql,args)]
    except sqlite3.Error:return []

def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)
def safe_ratio(a,b):return a/b if finite(a) and finite(b) and b else None

def plan(rows,session,account=1000):
    rows=sorted(rows,key=lambda x:x["t"])
    if len(rows)<15 or len({scanner.day(x["t"]) for x in rows})!=len(rows) or scanner.day(rows[-1]["t"])!=session:return None
    try:
        vals=[(float(x["h"]),float(x["l"]),float(x["c"])) for x in rows[-15:]]
        if any(not all(math.isfinite(v) and v>0 for v in z) or not z[1]<=z[2]<=z[0] for z in vals):return None
        atr=statistics.mean(max(h-l,abs(h-p[2]),abs(l-p[2])) for p,(h,l,c) in zip(vals,vals[1:]))
        entry=round(max(x[0] for x in vals[-5:])*1.001,2)
        stop=round(entry-2*atr,2)
        risk=entry-stop
        if not 0<stop<entry or risk/entry>.04:return {"state":"rejected_risk","session":session,"risk_pct":round(risk/entry*100,2),"atr14":atr}
        target=round(entry+2*risk,2)
        sizing=calculate_position(SizingParameters(account_size=account,entry_price=entry,stop_price=stop,risk_pct=1,max_position_pct=20,fractional_shares=True,share_precision=4))
        return {"state":"hypothetical","session":session,"entry":entry,"stop":stop,"target":target,"reward_risk":round((target-entry)/risk,2),"atr14":atr,"shares":sizing["final_recommended_shares"],"risk_usd":sizing["final_risk_dollars"],"risk_pct":round(risk/entry*100,2),"account_assumption":account,"expires_after_sessions":2,"source":"Alpaca IEX completed unadjusted daily OHLC; upstream position-sizer; no order"}
    except (KeyError,ValueError,TypeError,ArithmeticError):return None

def period_stats(data,lo,hi):
    trades=read(data/"virtual.sqlite3","SELECT side,state,pnl FROM proposals WHERE day>=? AND day<=?",(lo,hi))
    observations=read(data/"forward.sqlite3","SELECT r1,r2,b1,b2 FROM observations WHERE day>=? AND day<=?",(lo,hi))
    sold=[x["pnl"] for x in trades if x["side"]=="sell" and x["state"]=="filled" and finite(x["pnl"])]
    out={"start":lo,"end":hi,"proposals":len(trades),"filled_buys":sum(x["side"]=="buy" and x["state"]=="filled" for x in trades),"closed":len(sold),"wins":sum(x>0 for x in sold),"losses":sum(x<0 for x in sold),"flat":sum(x==0 for x in sold),"pnl":round(sum(sold),2),"win_rate":safe_ratio(sum(x>0 for x in sold),len(sold)),"forward_observations":len(observations)}
    for n in (1,2):
        vals=[x["r"+str(n)] for x in observations if finite(x["r"+str(n)])]
        excess=[x["r"+str(n)]-x["b"+str(n)] for x in observations if finite(x["r"+str(n)]) and finite(x["b"+str(n)])]
        out["day"+str(n)]={"n":len(vals),"positive_rate":safe_ratio(sum(x>0 for x in vals),len(vals)),"mean_return":statistics.mean(vals) if vals else None,"benchmark_n":len(excess),"mean_excess":statistics.mean(excess) if excess else None}
    return out

def performance(data,today):
    week=today-timedelta(days=today.weekday());month=today.replace(day=1)
    return {"weekly":[period_stats(data,(week-timedelta(days=7*i)).isoformat(),min(today,week+timedelta(days=6-7*i)).isoformat()) for i in range(5)],"monthly":[period_stats(data,(m:=((month-timedelta(days=1)).replace(day=1) if i==1 else month)).isoformat(),(today if i==0 else month-timedelta(days=1)).isoformat()) for i in range(2)],"note":"realized simulated P/L by scheduled trade date; forward cohorts by observation date, pending outcomes excluded; no mark-to-market"}

def annual_facts(facts,tags,unit,today):
    # Choose a single taxonomy tag; do not mix concepts across fiscal years.
    for tag in tags:
        series=facts.get(tag,{}).get("units",{}).get(unit,[])
        by_end={}
        for x in series:
            try:
                end=date.fromisoformat(x["end"]);start=date.fromisoformat(x["start"]);filed=date.fromisoformat(x["filed"])
                if x["form"] not in ("10-K","10-K/A") or not 330<=(end-start).days<=400 or not end<=filed<=today or not finite(x["val"]):continue
                k=end.isoformat()
                if k not in by_end or x["filed"]>by_end[k]["filed"]:by_end[k]={"end":k,"filed":x["filed"],"value":x["val"],"accession":x.get("accn"),"tag":tag,"unit":unit}
            except (KeyError,ValueError,TypeError):continue
        if by_end:return [by_end[k] for k in sorted(by_end,reverse=True)[:3]]
    return []

def fundamentals(f,today):
    g=f.get("facts",{}).get("us-gaap",{})
    tags={"revenue":(["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"],"USD"),"net_income":(["NetIncomeLoss","ProfitLoss"],"USD"),"operating_cashflow":(["NetCashProvidedByUsedInOperatingActivities"],"USD"),"capex":(["PaymentsToAcquirePropertyPlantAndEquipment"],"USD"),"diluted_eps":(["EarningsPerShareDiluted"],"USD/shares")}
    data={k:annual_facts(g,*v,today) for k,v in tags.items()}
    revenue=data["revenue"];profit=data["net_income"];cash=data["operating_cashflow"];cap=data["capex"]
    same=lambda a,b:bool(a and b and a[0]["end"]==b[0]["end"])
    growth=safe_ratio(revenue[0]["value"]-revenue[1]["value"],abs(revenue[1]["value"])) if len(revenue)>1 and 330<=(date.fromisoformat(revenue[0]["end"])-date.fromisoformat(revenue[1]["end"])).days<=400 else None
    return {"state":"annual_filing" if revenue else "insufficient","company":f.get("entityName"),"cik":f.get("cik"),"facts":data,"revenue_growth":growth,"net_margin":safe_ratio(profit[0]["value"],revenue[0]["value"]) if same(profit,revenue) else None,"free_cash_flow":cash[0]["value"]-cap[0]["value"] if same(cash,cap) else None,"stale":not revenue or (today-date.fromisoformat(revenue[0]["end"])).days>550,"source":"SEC EDGAR 10-K XBRL annual facts; not TTM or full valuation"}

def sec_get(url):
    agent=os.getenv("RETIRE_SEC_USER_AGENT","RetireEarly/3.1 research https://github.com/Liorkatz/gizbar/issues")
    with build_opener(scanner.NoRedirect()).open(Request(url,headers={"User-Agent":agent,"Accept":"application/json"}),timeout=12) as r:
        return json.loads(r.read(25_000_000))
def sec_data(symbols,data,today):
    cache=data/"fundamentals-v31.json";old={}
    try:old=json.loads(cache.read_text())
    except (OSError,ValueError):pass
    out={};wanted=[s for s in symbols if s not in ("SPY","QQQ")]
    missing=[s for s in wanted if old.get(s,{}).get("checked")!=today.isoformat() or old.get(s,{}).get("state")=="unavailable"]
    mapping={};mapping_reason=None
    if missing:
        try:mapping={x["ticker"]:x["cik_str"] for x in sec_get("https://www.sec.gov/files/company_tickers.json").values()}
        except HTTPError as e:mapping_reason="ticker_mapping_http_"+str(e.code)
        except (URLError,TimeoutError,OSError):mapping_reason="ticker_mapping_network"
        except (ValueError,KeyError,TypeError):mapping_reason="ticker_mapping_invalid"
    for s in wanted:
        if s not in missing:out[s]=old[s];continue
        try:
            if s not in mapping:
                out[s]={"state":"unavailable","source":"SEC EDGAR","stale":True,"checked":today.isoformat(),"reason":mapping_reason or "no_cik_mapping"};continue
            time.sleep(.25)
            f=sec_get("https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json"%mapping[s])
            x=fundamentals(f,today)
        except HTTPError as e:x={"state":"unavailable","source":"SEC EDGAR","stale":True,"reason":"companyfacts_http_"+str(e.code)}
        except (URLError,TimeoutError,OSError):x={"state":"unavailable","source":"SEC EDGAR","stale":True,"reason":"companyfacts_network"}
        except (ValueError,KeyError,TypeError):x={"state":"unavailable","source":"SEC EDGAR","stale":True,"reason":"companyfacts_invalid"}
        x["checked"]=today.isoformat();out[s]=x
    old.update(out);write_json(cache,old)
    reasons=sorted({x.get("reason","filing_missing_or_stale") for x in out.values() if x.get("state")!="annual_filing" or x.get("stale")})
    print("SEC_RUNTIME: "+(",".join(reasons) if reasons else ("annual_filing_available" if out else "no_candidates")))
    return out

def news_reactions(data,bars,calendar,symbols):
    sessions=sorted(calendar,key=lambda x:x["date"])
    dates=[x["date"] for x in sessions];close={x["date"]:datetime.fromisoformat(x["date"]+"T"+x["close"]).replace(tzinfo=scanner.NY) for x in sessions}
    prices={s:{scanner.day(b["t"]):float(b["c"]) for b in rows if finite(b.get("c")) and b["c"]>0} for s,rows in bars.items()}
    articles=read(data/"news.sqlite3","SELECT id,published,source,symbols FROM articles ORDER BY published DESC LIMIT 500")
    events={};result=[]
    for a in articles:
        try:
            at=datetime.fromisoformat(a["published"].replace("Z","+00:00"));syms=json.loads(a["symbols"])
            if at.tzinfo is None:continue
            at=at.astimezone(scanner.NY)
            ix=next(i for i,d in enumerate(dates) if close[d]>at)
            if ix==0:continue
            for s in syms:
                if s not in symbols or s=="SPY":continue
                key=(s,dates[ix]);events.setdefault(key,{"symbol":s,"session":dates[ix],"index":ix,"news_count":0});events[key]["news_count"]+=1
        except (ValueError,TypeError,KeyError,StopIteration):continue
    for e in sorted(events.values(),key=lambda x:x["session"],reverse=True)[:30]:
        i=e.pop("index");s=e["symbol"];p=prices.get(s,{});b=prices.get("SPY",{})
        for n in (1,2):
            if i+n-1>=len(dates):continue
            a,z=dates[i-1],dates[i+n-1]
            if all(k in p and k in b for k in (a,z)):
                e["return"+str(n)]=p[z]/p[a]-1;e["spy"+str(n)]=b[z]/b[a]-1;e["excess"+str(n)]=e["return"+str(n)]-e["spy"+str(n)]
        series=[(d,p[d]) for d in dates if d in p]
        stdev=compute_daily_stdev(series,e["session"])
        e["zscore1"]=compute_zscore_1d(e.get("return1"),stdev)
        e["state"]="observed" if "excess1" in e else "pending";result.append(e)
    return result

def market_data(symbols,now):
    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(now.date()-timedelta(days=120)).isoformat(),"end":now.date().isoformat()})
    cal=[x for x in cal if datetime.fromisoformat(x["date"]+"T"+x["close"]).replace(tzinfo=scanner.NY)<=now]
    cal.sort(key=lambda x:x["date"])
    if len(cal)<15:raise RuntimeError("calendar")
    p={"symbols":",".join(symbols),"timeframe":"1Day","start":cal[0]["date"],"end":now.isoformat(),"limit":10000,"adjustment":"raw","feed":"iex","sort":"asc"}
    bars={s:[] for s in symbols};seen=set()
    for _ in range(10):
        page=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",p)
        for s,v in page.get("bars",{}).items():
            if s in bars:bars[s].extend(x for x in v if scanner.day(x["t"])<=cal[-1]["date"])
        token=page.get("next_page_token")
        if not token:return bars,cal
        if token in seen:break
        seen.add(token);p["page_token"]=token
    raise RuntimeError("pagination")

def write_json(path,x):
    tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(x,ensure_ascii=False,allow_nan=False));os.chmod(tmp,0o600);tmp.replace(path)
def run(data,credentials):
    now=datetime.now(scanner.NY)
    cfg=json.loads(credentials.read_text())
    for k in ("ALPACA_API_KEY","ALPACA_SECRET_KEY"):
        if cfg.get(k):os.environ[k]=cfg[k]
    rows=read(data/"research.sqlite3","SELECT symbol FROM scans WHERE session=(SELECT MAX(session) FROM scans) AND symbol NOT IN ('SPY','QQQ') ORDER BY score DESC,symbol LIMIT 5")
    manual=read(data/"alerts-v19.sqlite3","SELECT symbol FROM manual_items WHERE run_id=(SELECT MAX(id) FROM manual_runs) ORDER BY rank LIMIT 5")
    signals=read(data/"alerts-v19.sqlite3","SELECT symbol FROM signals WHERE day=(SELECT MAX(day) FROM signals) ORDER BY created DESC LIMIT 5")
    symbols=list(dict.fromkeys([x["symbol"] for x in manual+signals+rows if x["symbol"] not in ("SPY","QQQ")]))[:5]
    out={"schema":1,"created":now.timestamp(),"symbols":symbols,"performance":performance(data,now.date()),"fundamentals":{},"plans":{},"news_reactions":[],"market_state":"unavailable","note":"research only; daily close reaction is association, not causation; not a live quote or order"}
    out["fundamentals"]=sec_data(symbols,data,now.date())
    if symbols:
        try:
            bars,cal=market_data(symbols+["SPY"],now)
            out["market_state"]="completed_session";out["session"]=cal[-1]["date"]
            out["plans"]={s:plan(bars[s],out["session"]) for s in symbols}
            out["news_reactions"]=news_reactions(data,bars,cal,symbols)
        except Exception:out["market_state"]="unavailable"
    write_json(data/"advanced-v31.json",out)
    print("PASS: advanced snapshot written; no research values logged")
def selftest():
    d=date(2026,11,27);bars=[{"t":(datetime(2026,11,1,5,tzinfo=timezone.utc)+timedelta(days=i)).isoformat(),"h":101,"l":100,"c":100.5} for i in range(20)]
    p=plan(bars,scanner.day(bars[-1]["t"]))
    assert p and p["state"]=="hypothetical" and p["stop"]<p["entry"]<p["target"] and p["risk_usd"]<=10
    assert plan(bars,"2000-01-01") is None
    assert compute_zscore_1d(.02,.01)==2
    f={"facts":{"us-gaap":{"Revenues":{"units":{"USD":[{"start":"2024-01-01","end":"2024-12-31","filed":"2025-02-01","form":"10-K","val":100},{"start":"2025-01-01","end":"2025-12-31","filed":"2026-02-01","form":"10-K","val":110}]}}}}}
    assert abs(fundamentals(f,d)["revenue_growth"]-.1)<1e-9
    assert len(annual_facts(f["facts"]["us-gaap"],["Revenues"],"USD",date(2025,3,1)))==1
    with tempfile.TemporaryDirectory() as t:
        assert performance(Path(t),d)["weekly"][0]["win_rate"] is None
    print("PASS: upstream sizing, risk bounds, stale prices, filing dates and empty-performance semantics")
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--selftest",action="store_true");a.add_argument("--data",type=Path);a.add_argument("--credentials",type=Path);x=a.parse_args()
    if x.selftest:selftest()
    else:run(x.data,x.credentials)
