"""Retire Early research engine V1.0. Read-only, no Telegram or trading."""
import argparse, json, math, os, sqlite3, statistics, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

VERSION = "1.0.0"
SYMBOLS = json.loads(Path(__file__).with_name("settings_v17.json").read_text())["symbols"]
if not 2<=len(SYMBOLS)<=100 or len(set(SYMBOLS))!=len(SYMBOLS) or not {"SPY","QQQ"}.issubset(SYMBOLS): raise ValueError("Invalid configured universe")
NY = ZoneInfo("America/New_York")
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(base, path, params):
    key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Missing Alpaca credentials")
    req = Request(base+path+"?"+urlencode(params), headers={"APCA-API-KEY-ID":key,"APCA-API-SECRET-KEY":secret})
    try:
        with build_opener(NoRedirect()).open(req, timeout=30) as res:
            return json.load(res)
    except HTTPError as e:
        raise RuntimeError(f"Alpaca HTTP {e.code}") from None
    except Exception:
        raise RuntimeError("Alpaca request or response failed") from None

def day(ts):
    return datetime.fromisoformat(ts.replace("Z","+00:00")).astimezone(NY).date().isoformat()

def rsi(closes, n=14):
    diffs=[b-a for a,b in zip(closes,closes[1:])]
    gain=sum(max(d,0) for d in diffs[:n])/n
    loss=sum(max(-d,0) for d in diffs[:n])/n
    for d in diffs[n:]:
        gain=(gain*(n-1)+max(d,0))/n
        loss=(loss*(n-1)+max(-d,0))/n
    return 50.0 if gain==loss==0 else 100.0 if loss==0 else 100-100/(1+gain/loss)

def analyze(symbol, rows, expected, benchmark):
    rows=sorted(rows,key=lambda b:b["t"])
    dates=[day(b["t"]) for b in rows]
    if len(rows)<60 or len(set(dates))!=len(dates) or dates[-1]!=expected or any(d>expected for d in dates):
        return None
    c=[float(b["c"]) for b in rows]
    if not all(math.isfinite(x) and x>0 for x in c): return None
    returns=[b/a-1 for a,b in zip(c[-21:-1],c[-20:])]
    ma20=statistics.mean(c[-20:])
    ma50=statistics.mean(c[-50:])
    mom=c[-1]/c[-21]-1
    strength=rsi(c)
    vol=statistics.stdev(returns)*math.sqrt(252)
    parts={"above_sma50":25 if c[-1]>ma50 else 0,
           "sma20_above_sma50":20 if ma20>ma50 else 0,
           "positive_20d_return":15 if mom>0 else 0,
           "relative_strength_vs_spy":15 if mom>benchmark else 0,
           "rsi_50_70":15 if 50<=strength<=70 else 0,
           "annualized_vol_below_40pct":10 if vol<.4 else 0}
    return {"symbol":symbol,"session":expected,"score":sum(parts.values()),"parts":parts,
            "adjusted_close":c[-1],"sma20":ma20,"sma50":ma50,"rsi14":strength,
            "return20":mom,"annualized_vol20":vol,"feed":"iex","version":VERSION}

def scan():
    today=datetime.now(NY).date()
    start=today-timedelta(days=180)
    end=today-timedelta(days=1)
    calendar=request("https://paper-api.alpaca.markets","/v2/calendar",{"start":start.isoformat(),"end":end.isoformat()})
    expected=max(x["date"] for x in calendar)
    # Explicitly exclude today's bar, even on early closes.
    finish=datetime.combine(today,datetime.min.time(),NY)-timedelta(seconds=1)
    params={"symbols":",".join(SYMBOLS),"timeframe":"1Day","start":start.isoformat(),
            "end":finish.isoformat(),"limit":10000,"adjustment":"all","feed":"iex","sort":"asc"}
    bars={s:[] for s in SYMBOLS}
    seen=set()
    for _ in range(20):
        page=request("https://data.alpaca.markets","/v2/stocks/bars",params)
        for s,items in page.get("bars",{}).items():
            if s in bars: bars[s].extend(b for b in items if day(b["t"])<=expected)
        token=page.get("next_page_token")
        if not token: break
        if token in seen: raise RuntimeError("Repeated pagination token")
        seen.add(token); params["page_token"]=token
    else: raise RuntimeError("Pagination limit exceeded")
    spy=sorted(bars["SPY"],key=lambda b:b["t"])
    if len(spy)<60 or day(spy[-1]["t"])!=expected: raise RuntimeError("Benchmark missing or stale")
    benchmark=float(spy[-1]["c"])/float(spy[-21]["c"])-1
    results=[r for s in SYMBOLS if (r:=analyze(s,bars[s],expected,benchmark)) is not None]
    if not any(r["symbol"]=="SPY" for r in results): raise RuntimeError("Benchmark quality check failed")
    if len(results)<math.ceil(.8*len(SYMBOLS)): raise RuntimeError("Insufficient symbol coverage")
    return expected,sorted(results,key=lambda r:(-r["score"],r["symbol"]))

def save(path, session, results):
    os.umask(0o077)
    path=Path(path)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS scans (session TEXT, symbol TEXT, version TEXT, score INTEGER, payload TEXT, PRIMARY KEY(session,symbol,version))")
        db.executemany("INSERT OR REPLACE INTO scans VALUES (?,?,?,?,?)",
                       [(session,r["symbol"],VERSION,r["score"],json.dumps(r,allow_nan=False)) for r in results])
        stored=db.execute("SELECT COUNT(*) FROM scans WHERE session=? AND version=?",(session,VERSION)).fetchone()[0]
    if stored<len(results): raise RuntimeError("Storage verification failed")
    return stored

def selftest():
    base=datetime(2025,1,1,5,tzinfo=timezone.utc)
    def rows(vals):
        return [{"t":(base+timedelta(days=i)).isoformat(),"c":v} for i,v in enumerate(vals)]
    x=rows([100+i for i in range(80)])
    end=day(x[-1]["t"])
    assert rsi([100]*80)==50
    assert rsi([100+i for i in range(80)])==100
    assert rsi([200-i for i in range(80)])==0
    a=analyze("TEST",x,end,0)
    assert a and 0<=a["score"]<=100 and a["score"]==85
    assert analyze("TEST",x[:-1],end,0) is None
    assert analyze("TEST",x[:10],end,0) is None
    assert analyze("TEST",x+[x[-1]],end,0) is None
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"test.sqlite3"
        assert save(p,end,[a])==1
        assert save(p,end,[a])==1
    print("PASS: synthetic indicators, stale/duplicate rejection and idempotent SQLite",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--selftest",action="store_true")
    parser.add_argument("--db",default=str(Path.home()/".local/share/retire-early/research.sqlite3"))
    args=parser.parse_args()
    if args.selftest: selftest()
    else:
        session,results=scan()
        stored=save(args.db,session,results)
        print(f"PASS: session={session} coverage={len(results)}/{len(SYMBOLS)} stored={stored} version={VERSION} feed=iex",flush=True)
