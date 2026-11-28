"""On-demand research for current regular session or last completed session.
Derived watchlist results, not an order or an assurance of profit."""
import json, math, os, sqlite3, time, re
from pathlib import Path
from datetime import datetime,timedelta,timezone
import scanner, alerts_v19 as alerts
from news_v17 import CONFIG

def connect(path=None):
    db=alerts.connect(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS manual_runs(id INTEGER PRIMARY KEY, created REAL NOT NULL, mode TEXT NOT NULL, session TEXT NOT NULL, coverage INTEGER NOT NULL, universe INTEGER NOT NULL, matched INTEGER NOT NULL, status TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS manual_items(run_id INTEGER NOT NULL,symbol TEXT NOT NULL,rank INTEGER NOT NULL,context TEXT NOT NULL,PRIMARY KEY(run_id,symbol));
    """)
    return db

def session_times(session):
    return tuple(datetime.fromisoformat(session["date"]+"T"+session[k]).replace(tzinfo=scanner.NY) for k in ("open","close"))

def classify_daily(rows,expected,previous):
    try:
        rows=sorted(rows,key=lambda b:b["t"])
        if len(rows)<11 or scanner.day(rows[-1]["t"])!=expected or scanner.day(rows[-2]["t"])!=previous:return None
        dates=[scanner.day(b["t"]) for b in rows]
        if len(dates)!=len(set(dates)):return None
        b,p=rows[-1],rows[-2]
        c,prior,o,h,l,v=(float(x) for x in (b["c"],p["c"],b["o"],b["h"],b["l"],b["v"]))
        avg=sum(float(x["v"]) for x in rows[-11:-1])/10
        if not all(math.isfinite(x) and x>0 for x in (c,prior,o,h,l,v,avg)) or h<=l or not l<=c<=h:return None
        gain=(c/prior-1)*100;ratio=v/avg;risk=(c-l)/c*100
        if c<CONFIG["min_price"] or c*v<CONFIG["min_iex_dollar_volume"] or gain<CONFIG["min_breakout_pct"] or ratio<CONFIG["min_volume_ratio"] or not 0<risk<=CONFIG["max_risk_pct"] or (c-l)/(h-l)<CONFIG["min_close_location"] or c<=o:return None
        return gain*ratio
    except (KeyError,ValueError,TypeError,ZeroDivisionError,OverflowError):return None

def history(symbols,expected):
    end=datetime.fromisoformat(expected).date()
    result={s:[] for s in symbols}
    for batch in alerts.chunks(symbols):
        params={"symbols":",".join(batch),"timeframe":"1Day","start":(end-timedelta(days=35)).isoformat(),"end":(end+timedelta(days=1)).isoformat(),"feed":"iex","adjustment":"all","limit":10000,"sort":"asc"}
        seen=set()
        for _ in range(10):
            page=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",params)
            if not isinstance(page.get("bars"),dict):raise RuntimeError("Malformed bars")
            for s,rows in page["bars"].items():
                if s in result:result[s].extend(b for b in rows if scanner.day(b["t"])<=expected)
            token=page.get("next_page_token")
            if not token:break
            if token in seen:raise RuntimeError("Repeated page")
            seen.add(token);params["page_token"]=token
        else:raise RuntimeError("History page limit")
    return result

def context(symbol,now):
    # Check news for each selected candidate, including expanded-universe symbols.
    # No raw headlines, prices or unverified direction are sent to the channel.
    try:
        page=scanner.request("https://data.alpaca.markets","/v1beta1/news",{"symbols":symbol,"start":(now-timedelta(hours=24)).isoformat(),"end":now.isoformat(),"limit":20,"sort":"desc","include_content":"false"})
        rows=page.get("news")
        if not isinstance(rows,list):raise ValueError()
        if not rows:return "לא נמצאו אזכורים ב-24 שעות במקור שנבדק; אין ודאות שאין חדשות"
        for r in rows:
            t=datetime.fromisoformat(r["created_at"].replace("Z","+00:00"))
            if not t.tzinfo or not now-timedelta(hours=24)<=t<=now or not r.get("source") or not r.get("headline"):raise ValueError()
            if re.search(r"\b(earnings|guidance|revenue|profit|forecast|offering|acquisition|merger|bankruptcy|lawsuit|investigation)\b",r["headline"],re.I):
                return "אירוע תאגידי אפשרי; נדרש אימות השפעה"
        return "נמצאו אזכורים חדשותיים; כיוון השפעה לא אומת"+("; כיסוי חלקי" if page.get("next_page_token") else "")
    except Exception:return None

def run(now=None):
    now=now or datetime.now(scanner.NY)
    now=now.astimezone(scanner.NY);day=now.date().isoformat()
    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(now.date()-timedelta(days=15)).isoformat(),"end":day})
    cal=sorted(cal,key=lambda x:x["date"])
    today=next((x for x in cal if x["date"]==day),None)
    live=bool(today and session_times(today)[0]<=now<session_times(today)[1])
    completed=[s for s in cal if session_times(s)[1]<=now]
    if len(completed)<2:raise RuntimeError("Missing completed sessions")
    expected,previous=completed[-1]["date"],completed[-2]["date"]
    symbols,eligible,ranked=alerts.refresh_universe(day)
    scores=[];coverage=0
    if live:
        data=alerts.snapshots(symbols)
        def fresh(s):
            try:
                ts=datetime.fromisoformat(s["minuteBar"]["t"].replace("Z","+00:00"))
                return ts.tzinfo and 0<=(now-ts).total_seconds()<=600 and scanner.day(s["dailyBar"]["t"])==day and scanner.day(s["prevDailyBar"]["t"])==expected
            except Exception:return False
        fresh_data={s:r for s,r in data.items() if fresh(r)}
        coverage=len(fresh_data)
        spy=fresh_data.get("SPY",{})
        gate=bool(spy) and float(spy["minuteBar"]["c"])>float(spy["prevDailyBar"]["c"])>0
        if gate:
            for s,r in fresh_data.items():
                if s in CONFIG["benchmarks"]:continue
                score=alerts.classify_snapshot(r,now)
                if score is not None:scores.append((score,s))
        mode="regular";asof=day
    else:
        data=history(symbols,expected)
        valid={}
        for s,rows in data.items():
            rows=sorted(rows,key=lambda b:b["t"])
            if len(rows)>=11 and len({scanner.day(b["t"]) for b in rows})==len(rows) and scanner.day(rows[-1]["t"])==expected and scanner.day(rows[-2]["t"])==previous:valid[s]=rows
        coverage=len(valid)
        spy=valid.get("SPY")
        gate=bool(spy) and float(spy[-1]["c"])>float(spy[-2]["c"])>0
        if gate:
            for s,rows in valid.items():
                if s in CONFIG["benchmarks"]:continue
                score=classify_daily(rows,expected,previous)
                if score is not None:scores.append((score,s))
        mode="completed";asof=expected
    if coverage<math.ceil(.8*len(symbols)):raise RuntimeError("Insufficient fresh coverage")
    picks=[]
    for _,symbol in sorted(scores,reverse=True):
        if len(picks)>=CONFIG["max_candidates"]:break
        n=context(symbol,now)
        if n is not None:picks.append((symbol,n))
    with connect() as db:
        cur=db.execute("INSERT INTO manual_runs(created,mode,session,coverage,universe,matched,status) VALUES(?,?,?,?,?,?,?)",(now.timestamp(),mode,asof,coverage,len(symbols),len(scores),"complete"))
        run_id=cur.lastrowid
        db.executemany("INSERT INTO manual_items VALUES(?,?,?,?)",[(run_id,s,i+1,c) for i,(s,c) in enumerate(picks)])
    title="סריקה לפי דרישה | "+("מסחר פעיל, נתוני IEX טריים" if live else "השוק סגור — ניתוח יום המסחר האחרון שהושלם")
    lines=[f"🔎 {title}",f"נבדק ב-{now:%d.%m %H:%M} NY | תאריך נתונים {asof} | כיסוי {coverage}/{len(symbols)} במדגם מתוך {eligible} נכסים."]
    if picks:
        lines.extend(f"{i+1}. {s} — {c}" for i,(s,c) in enumerate(picks))
    else:lines.append("אין מועמדות שעברו את תנאי הסינון ובדיקת זמינות החדשות.")
    lines.append("סינון מומנטום מקומי בלבד; לא אימות פונדמנטלי מלא ולא המלצת קנייה מאומתת. אין מסחר אמיתי.")
    return "\n".join(lines)

def selftest():
    import tempfile
    from datetime import date
    now=datetime(2026,11,30,10,tzinfo=scanner.NY)
    session={"date":"2026-11-30","open":"09:30","close":"16:00"}
    assert session_times(session)[0]<now<session_times(session)[1]
    dates=["2026-11-11","2026-11-12","2026-11-13","2026-11-16","2026-11-17","2026-11-18","2026-11-19","2026-11-20","2026-11-23","2026-11-24","2026-11-25"]
    rows=[{"t":d+"T14:30:00Z","o":99,"h":100,"l":98,"c":99,"v":100000} for d in dates]
    rows[-1].update(o=100,h=104,l=101,c=104,v=200000)
    assert classify_daily(rows,dates[-1],dates[-2]) is not None
    assert classify_daily(rows,dates[-2],dates[-3]) is None
    with tempfile.TemporaryDirectory() as t:
        with connect(Path(t)/"manual.db") as db:
            assert db.execute("SELECT COUNT(*) FROM manual_runs").fetchone()[0]==0
    print("PASS: on-demand completed-session filter and persistent scan ledger")
if __name__=="__main__":selftest()
