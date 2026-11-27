"""Exploratory walk-forward test. No orders, no recommendation or redistribution."""
import json, math, statistics, os
from datetime import datetime,timedelta
from pathlib import Path
import scanner

def evaluate(output=None):
    today=datetime.now(scanner.NY).date()
    start=today-timedelta(days=550)
    end=today-timedelta(days=1)
    calendar=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":start.isoformat(),"end":end.isoformat()})
    sessions=sorted({x["date"] for x in calendar})
    if len(sessions)<200: raise RuntimeError("Too little calendar history")
    params={"symbols":",".join(scanner.SYMBOLS),"timeframe":"1Day","start":start.isoformat(),
            "end":(datetime.combine(today,datetime.min.time(),scanner.NY)-timedelta(seconds=1)).isoformat(),
            "limit":10000,"adjustment":"all","feed":"iex","sort":"asc"}
    history={s:{} for s in scanner.SYMBOLS}; tokens=set()
    for _ in range(20):
        page=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",params)
        for s,rows in page.get("bars",{}).items():
            if s not in history: continue
            for b in rows:
                d=scanner.day(b["t"])
                if d<=sessions[-1]:
                    if d in history[s]: raise RuntimeError("Duplicate bar")
                    history[s][d]=b
        token=page.get("next_page_token")
        if not token: break
        if token in tokens: raise RuntimeError("Repeated token")
        tokens.add(token); params["page_token"]=token
    else: raise RuntimeError("Pagination exhausted")
    outcomes=[]; windows=0
    for i in range(125,len(sessions)-5,5):
        d=sessions[i]
        floor=(datetime.fromisoformat(d).date()-timedelta(days=180)).isoformat()
        dates=[x for x in sessions[:i+1] if x>=floor]
        def hist(s):
            return [history[s][x] for x in dates if x in history[s]]
        spy=hist("SPY")
        if len(spy)<60 or scanner.day(spy[-1]["t"])!=d: continue
        benchmark=spy[-1]["c"]/spy[-21]["c"]-1
        entry,exit=sessions[i+1],sessions[i+5]
        def forward(s):
            try: a=float(history[s][entry]["o"]); b=float(history[s][exit]["c"])
            except (KeyError,ValueError,TypeError): return None
            return b/a-1 if a>0 and b>0 and math.isfinite(a) and math.isfinite(b) else None
        sp=forward("SPY")
        if sp is None: continue
        period=[]
        for s in scanner.SYMBOLS:
            if s in ("SPY","QQQ"): continue
            r=scanner.analyze(s,hist(s),d,benchmark)
            if r is None: continue
            result=forward(s)
            if result is None: continue
            period.append({"score":r["score"],"return":result,"excess":result-sp})
        if len(period)<20: continue
        windows+=1; outcomes.extend(period)
    def summarize(rows):
        if not rows: return {"n":0}
        return {"n":len(rows),"mean_return":statistics.mean(r["return"] for r in rows),
                "mean_excess":statistics.mean(r["excess"] for r in rows),
                "positive_fraction":sum(r["return"]>0 for r in rows)/len(rows)}
    if windows<10: raise RuntimeError("Insufficient evaluation windows")
    report={"version":scanner.VERSION,"first_calendar_session":sessions[0],"last_calendar_session":sessions[-1],
            "windows":windows,"all":summarize(outcomes),
            "score_ge_80":summarize([x for x in outcomes if x["score"]>=80]),
            "score_lt_80":summarize([x for x in outcomes if x["score"]<80]),
            "limitations":["Current universe survivorship/selection bias","Adjusted IEX bars; corporate action hindsight possible",
                "No fees, slippage, portfolio sizing or point-in-time universe","Exploratory sample, not out-of-sample validation"]}
    p=Path(output) if output else Path.home()/".local/share/retire-early/backtest.json"
    os.umask(0o077);p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,indent=2,allow_nan=False));tmp.replace(p)
    print("PASS: exploratory backtest saved; windows="+str(windows)+" observations="+str(len(outcomes))+" high_score_observations="+str(report["score_ge_80"]["n"]),flush=True)
if __name__=="__main__": evaluate()
