"""Free provider adapters for stock research; read-only, no order placement."""
import json, math, os, subprocess, sys, tempfile, time
from pathlib import Path
from datetime import datetime,timedelta,timezone
import scanner
from upstream_runtime_v32 import command

def calendar(root):
    try:
        p=command(root,"fxmacrodata-calendar","fetch_calendar.py",["--currency","usd","--limit","50","--min-tier","2"],30)
        if p.returncode:return {"state":"source_unavailable"}
        d=json.loads(p.stdout)
        if d["currency"]!="USD" or d["data_quality"]["source_type"]!="official":return {"state":"invalid"}
        return {"state":"observed","events":[{"release":x["release"],"announcement":x["announcement_datetime"],"tier":x["market_tier"]} for x in d["events"]],"note":"official-source calendar via FXMacroData public USD endpoint"}
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired):return {"state":"source_unavailable"}

def prices(credentials):
    # No new API key; use the existing Alpaca IEX account. Never forward credentials to upstream.
    cfg=json.loads(credentials.read_text())
    for k in ("ALPACA_API_KEY","ALPACA_SECRET_KEY"):
        if cfg.get(k):os.environ[k]=cfg[k]
    now=datetime.now(scanner.NY)
    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(now.date()-timedelta(days=400)).isoformat(),"end":now.date().isoformat()})
    days=sorted(x["date"] for x in cal if datetime.fromisoformat(x["date"]+"T"+x["close"]).replace(tzinfo=scanner.NY)<=now)
    if len(days)<253:raise RuntimeError("calendar too short")
    expected=days[-253:];symbols=[s for s in scanner.SYMBOLS if s not in ("SPY","QQQ")]
    bars={s:[] for s in symbols};params={"symbols":",".join(symbols),"timeframe":"1Day","start":expected[0],"end":now.isoformat(),"limit":10000,"adjustment":"split","feed":"iex","sort":"asc"};seen=set()
    for _ in range(8):
        page=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",params)
        for s,rows in page.get("bars",{}).items():
            if s in bars:bars[s].extend(rows)
        token=page.get("next_page_token")
        if not token:break
        if token in seen:raise RuntimeError("pagination")
        seen.add(token);params["page_token"]=token
    else:raise RuntimeError("pagination")
    out={}
    for s,rows in bars.items():
        try:
            normalized=[{"date":scanner.day(x["t"]),"open":x["o"],"high":x["h"],"low":x["l"],"close":x["c"],"volume":x["v"]} for x in rows if scanner.day(x["t"]) in expected]
            normalized.sort(key=lambda x:x["date"])
            if [x["date"] for x in normalized]!=expected:continue
            if any(not all(isinstance(x[k],(int,float)) and math.isfinite(x[k]) and x[k]>0 for k in ("open","high","low","close","volume")) or not x["low"]<=min(x["open"],x["close"])<=max(x["open"],x["close"])<=x["high"] for x in normalized):continue
            out[s]=normalized
        except (KeyError,ValueError,TypeError):continue
    return out,expected[-1],len(symbols)

def stockbee(root,raw,session,total):
    result={};note="fixed configured watchlist sample; split-adjusted IEX daily bars and venue-specific volume; not full market or trade advice"
    if not raw:return {k:{"state":"no_verified_prices"} for k in ("hammer","twenty")}
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"prices.json";p.write_text(json.dumps(raw,allow_nan=False))
        for kind,skill,script,args,glob in [
          ("hammer","stockbee-exhaustion-hammer-screener","screen_exhaustion_hammer.py",["--prices-json",str(p),"--max-risk-pct-to-stop","4","--output-dir",tmp],"stockbee_exhaustion_hammer_*.json"),
          ("twenty","stockbee-20pct-study","run_20pct_study.py",["scan","--prices-json",str(p),"--as-of",session,"--state-file",str(Path(tmp)/"state.jsonl"),"--output-dir",tmp],"stockbee_20pct_events_*.json")]:
            try:
                proc=command(root,skill,script,args,40);files=list(Path(tmp).glob(glob))
                if proc.returncode or len(files)!=1:raise ValueError("report unavailable")
                d=json.loads(files[0].read_text());meta=d["metadata"]
                if kind=="hammer":
                    cov=d["evaluation_coverage"];n=cov["evaluated"]
                    picks=[{"symbol":x["symbol"],"rating":x.get("rating"),"state":x["state"]} for x in d["candidates"] if x["state"]!="REJECTED"][:5]
                else:
                    n=len(raw)-meta["skipped"].get("no_as_of_bar",0)-meta["skipped"].get("insufficient_lookback",0)
                    picks=[{"symbol":x["symbol"],"direction":x.get("direction"),"date":x.get("event_date")} for x in d["events"]][:5]
                if not isinstance(n,int) or not 0<n<=len(raw):raise ValueError("coverage")
                result[kind]={"state":"observed" if n==total else "partial_coverage","date":session,"evaluated":n,"universe":total,"candidates":picks,"note":note}
            except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired):result[kind]={"state":"source_or_dependency_unavailable"}
    return result

def run(root,data,credentials):
    import hashlib
    if subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()!="58108806bb46b39cc6ea1995d975bc97681eaa2f":raise RuntimeError("pin")
    result={"schema":1,"created":time.time(),"calendar":calendar(root)}
    try:raw,session,total=prices(credentials);result.update(stockbee(root,raw,session,total))
    except Exception:result.update({k:{"state":"price_source_unavailable"} for k in ("hammer","twenty")})
    p=data/"free-runtime-v33.tmp";p.write_text(json.dumps(result,allow_nan=False));os.chmod(p,0o600);p.replace(data/"free-runtime-v33.json")
    for k in ("calendar","hammer","twenty"):print(k.upper()+"_RUNTIME: "+result[k]["state"])
if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
