"""Adapter for unmodified upstream Stockbee scoring, using verified Alpaca sessions.
Not the original CLI/FMP workflow. All outputs are private manual-review research."""
import json, sqlite3, os, math
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import scanner
from news_v17 import CONFIG
from stockbee import screen_momentum_burst as upstream

DB=Path(os.environ.get("RETIRE_STOCKBEE_DB","/data/stockbee.sqlite3"))
VERSION="stockbee-a233e79-alpaca-calendar-v1"
class CalendarAdapter:
    def __init__(self,sessions):self.sessions=frozenset(date.fromisoformat(x) for x in sessions)
    def session_for_date(self,venue,day):
        if venue!="XNYS":raise ValueError("Unsupported venue")
        return day if day in self.sessions else None
    def count_sessions(self,venue,start,end,include_start=False,include_end=True):
        if venue!="XNYS":raise ValueError("Unsupported venue")
        return sum((d>=start if include_start else d>start) and (d<=end if include_end else d<end) for d in self.sessions)
def evaluate(symbol,raw,expected,sessions):
    dates=[scanner.day(x["t"]) for x in raw]
    if len(dates)!=len(set(dates)) or any(d not in sessions or d>expected for d in dates):
        return {"symbol":symbol,"state":"NOT_EVALUATED","reject_reasons":["invalid_or_duplicate_sessions"]}
    bars=[]
    for b,d in zip(raw,dates):
        o,h,l,c,v=(float(b[k]) for k in ("o","h","l","c","v"))
        if not all(math.isfinite(x) for x in (o,h,l,c,v)) or min(o,h,l,c)<=0 or v<0 or h<max(o,c,l) or l>min(o,c,h):
            return {"symbol":symbol,"state":"NOT_EVALUATED","reject_reasons":["invalid_ohlcv"]}
        bars.append(upstream.Bar(d,o,h,l,c,int(v)))
    args=SimpleNamespace(_expected_session=date.fromisoformat(expected),max_bar_age_sessions=0,history_days=80,
        min_price=CONFIG["min_price"],min_volume=100000,four_pct_threshold=4.0,dollar_threshold=.90,
        nine_million_volume=9000000,max_prev_day_gain_for_range=2.0,min_base_days=3,max_base_days=20,
        max_base_width_pct=15.0,max_prior_avg_range_pct=5.0,narrow_prior_day_range_pct=3.0,
        recent_breakdown_lookback=5,breakdown_threshold_pct=4.0,max_risk_pct_to_stop=CONFIG["max_risk_pct"],market_gate="neutral")
    old=upstream.calendar
    try:
        upstream.calendar=CalendarAdapter(sessions)
        result=upstream.analyze_symbol(symbol,bars,args)
    finally:upstream.calendar=old
    # Local market proxy is not a complete upstream market-regime decision.
    result["local_action"]="MANUAL_REVIEW_ONLY" if result.get("rating") in ("A","A-") and result.get("state")=="ACTIONABLE_DAY1" else "NO_PROPOSAL"
    result["adapter_version"]=VERSION
    return result
def run(expected,path=None):
    end=date.fromisoformat(expected);start=end-timedelta(days=150)
    sessions={x["date"] for x in scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":start.isoformat(),"end":expected})}
    if expected not in sessions:raise RuntimeError("Expected session absent")
    symbols=[s for s in CONFIG["symbols"] if s not in CONFIG["benchmarks"]]
    raw={s:[] for s in symbols};params={"symbols":",".join(symbols),"timeframe":"1Day","start":start.isoformat(),"end":(end+timedelta(days=1)).isoformat(),"feed":"iex","adjustment":"all","limit":10000};seen=set()
    for _ in range(20):
        page=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",params)
        for s,bs in page.get("bars",{}).items():
            if s in raw:raw[s].extend(b for b in bs if scanner.day(b["t"])<=expected)
        token=page.get("next_page_token")
        if not token:break
        if token in seen:raise RuntimeError("Repeated page")
        seen.add(token);params["page_token"]=token
    else:raise RuntimeError("Page limit")
    results={s:evaluate(s,bs,expected,sessions) for s,bs in raw.items()}
    with sqlite3.connect(path or DB,timeout=10) as db:
        db.execute("CREATE TABLE IF NOT EXISTS screenings(session TEXT,symbol TEXT,version TEXT,payload TEXT,PRIMARY KEY(session,symbol,version))")
        db.executemany("INSERT OR REPLACE INTO screenings VALUES(?,?,?,?)",[(expected,s,VERSION,json.dumps(r,allow_nan=False)) for s,r in results.items()])
    return results
def selftest():
    sessions={"2026-11-24","2026-11-25"}
    assert CalendarAdapter(sessions).count_sessions("XNYS",date(2026,11,24),date(2026,11,25))==1
    r=evaluate("TEST",[],"2026-11-25",sessions)
    assert r["state"]=="REJECTED" and "no_completed_price_data" in r["reject_reasons"]
    print("PASS: original Stockbee scoring adapter, verified session and no-evidence rejection")
if __name__=="__main__":selftest()
