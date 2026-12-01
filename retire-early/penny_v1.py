"""Separate high-risk penny-stock research. No orders or provider data redistribution."""
import math, json, re, sqlite3, time, threading
from datetime import datetime, timedelta
from pathlib import Path
import scanner
import alerts_v19 as alerts

DB=alerts.DB.parent/"penny-v1.sqlite3"
LIMIT=200
MIN_PRICE=.10
MAX_PRICE=5.0
MAX_DAILY_ALERTS=2
LOCK=threading.Lock()

def connect():
    db=sqlite3.connect(DB,timeout=15)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS universes(day TEXT PRIMARY KEY, eligible INTEGER, ranked INTEGER, symbols TEXT);
    CREATE TABLE IF NOT EXISTS runs(day TEXT, slot INTEGER, mode TEXT, created REAL, coverage INTEGER, sample INTEGER, matched INTEGER, PRIMARY KEY(day,slot,mode));
    CREATE TABLE IF NOT EXISTS picks(day TEXT, symbol TEXT, created REAL, reason TEXT, PRIMARY KEY(day,symbol));
    """)
    return db

def positive(*values):
    return all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>0 for x in values)

def stamp(s):
    return datetime.fromisoformat(s.replace("Z","+00:00"))

def universe(day,expected):
    with connect() as db:
        r=db.execute("SELECT eligible,ranked,symbols FROM universes WHERE day=?",(day,)).fetchone()
    if r:return r[0],r[1],json.loads(r[2])
    assets=scanner.request("https://paper-api.alpaca.markets","/v2/assets",{"status":"active","asset_class":"us_equity"})
    if not isinstance(assets,list):raise RuntimeError("Malformed assets")
    symbols=sorted({a["symbol"] for a in assets if a.get("tradable") and a.get("exchange") in ("NYSE","NASDAQ","AMEX","ARCA","BATS") and re.fullmatch(r"[A-Z]{1,5}",str(a.get("symbol","")))})
    if not symbols:raise RuntimeError("Missing asset universe")
    data=alerts.snapshots(symbols)
    if len(data)<.8*len(symbols):raise RuntimeError("Asset snapshot coverage")
    ranked=[]
    for s,row in data.items():
        b=row.get("prevDailyBar") or {}
        try:
            c,v=b["c"],b["v"]
            if scanner.day(b["t"])==expected and positive(c,v) and .08<=c<=6 and c*v>=100000:
                ranked.append((c*v,s))
        except (KeyError,ValueError,TypeError):continue
    sample=[s for _,s in sorted(ranked,reverse=True)[:LIMIT]]
    with connect() as db:db.execute("INSERT OR REPLACE INTO universes VALUES(?,?,?,?)",(day,len(symbols),len(ranked),json.dumps(sample)))
    return len(symbols),len(ranked),sample

def classify(row,now,expected,elapsed,duration):
    try:
        m,d,p,q=(row[k] for k in ("minuteBar","dailyBar","prevDailyBar","latestQuote"))
        c,prior,v,prevvol,o,h,l,bid,ask=(m["c"],p["c"],d["v"],p["v"],d["o"],d["h"],d["l"],q["bp"],q["ap"])
        if not positive(c,prior,v,prevvol,o,h,l,bid,ask):return False,None
        if not 0<=(now-stamp(m["t"])).total_seconds()<=600 or scanner.day(d["t"])!=now.date().isoformat() or scanner.day(p["t"])!=expected:return False,None
        if not 0<=(now-stamp(q["t"])).total_seconds()<=120 or ask<bid:return False,None
        if not MIN_PRICE<=c<MAX_PRICE or c*v<250000 or (ask-bid)/((ask+bid)/2)>.02:return True,None
        gain=(c/prior-1)*100
        ratio=v/(prevvol*min(1,max(15,elapsed)/duration))
        if h<=l or not l<=c<=h or c<=o or not 5<=gain<=30 or ratio<2 or (c-l)/c>.06 or (c-l)/(h-l)<.75:return True,None
        return True,gain*min(ratio,5)
    except (KeyError,TypeError,ValueError,ZeroDivisionError,OverflowError):return False,None

RISK=re.compile(r"\b(offering|dilution|dilutive|reverse split|bankruptcy|delisting|warrant|at.the.market|going concern|pump.and.dump)\b",re.I)
def context(symbol,now):
    try:
        page=scanner.request("https://data.alpaca.markets","/v1beta1/news",{"symbols":symbol,"start":(now-timedelta(days=7)).isoformat(),"end":now.isoformat(),"limit":50,"include_content":"false"})
        rows=page["news"]
        if not isinstance(rows,list) or page.get("next_page_token"):return None
        for r in rows:
            if not r.get("source") or not r.get("headline") or not now-timedelta(days=7)<=stamp(r["created_at"])<=now:return None
            if RISK.search(r["headline"]):return None
        return "אזכור חדשותי נמצא; השפעה לא אומתה" if rows else "אין אזכור במקור שנבדק"
    except Exception:return None

def run(now,session,notify,manual=False):
    if not LOCK.acquire(blocking=False):return "סריקת Penny כבר מתבצעת."
    try:
        slot=alerts.scan_slot(now,session)
        if slot is None:
            return "Penny Stocks: הסריקה זמינה בשעות המסחר הרגילות בלבד." if manual else None
        day=now.date().isoformat()
        with connect() as db:
            if not manual and db.execute("SELECT 1 FROM runs WHERE day=? AND slot=? AND mode='auto'",(day,slot)).fetchone():return
            last=db.execute("SELECT MAX(created) FROM runs WHERE mode='manual'").fetchone()[0]
            if manual and last and now.timestamp()-last<120:return "ניתן לסרוק Penny ידנית אחת לשתי דקות."
        cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(now.date()-timedelta(days=15)).isoformat(),"end":day})
        expected=max(x["date"] for x in cal if x["date"]<day)
        eligible,ranked,symbols=universe(day,expected)
        op=datetime.fromisoformat(day+"T"+session["open"]).replace(tzinfo=scanner.NY)
        close=datetime.fromisoformat(day+"T"+session["close"]).replace(tzinfo=scanner.NY)
        if not manual and (now-op).total_seconds()<900:return
        elapsed=(now-op).total_seconds()/60;duration=(close-op).total_seconds()/60
        data=alerts.snapshots(symbols) if symbols else {}
        coverage=0;scores=[]
        for symbol in symbols:
            fresh,score=classify(data.get(symbol,{}),now,expected,elapsed,duration)
            coverage+=int(fresh)
            if score is not None:scores.append((score,symbol))
        # A low coverage result is explicit, not a claim about the whole market.
        with connect() as db:
            old={r[0] for r in db.execute("SELECT symbol FROM picks WHERE day=?",(day,))}
        selected=[]
        if not symbols or coverage>=math.ceil(.5*len(symbols)):
            for _,s in sorted(scores,reverse=True):
                if s in old:continue
                if len(selected)>=max(0,MAX_DAILY_ALERTS-len(old)):break
                n=context(s,now)
                if n is not None:selected.append((s,n))
        lines=[f"🔥 Penny Stocks | מחקר בסיכון גבוה | {now:%d.%m %H:%M} NY",f"כיסוי טרי {coverage}/{len(symbols)} במדגם; {ranked} עברו סינון מקדים מתוך {eligible}. מקור IEX חלקי."]
        lines.extend(f"{s} — מומנטום ומחזור חריג | {n}" for s,n in selected)
        if not selected:lines.append("אין מועמדות חדשות שעברו את הבדיקות, או שהושגה המכסה היומית.")
        if symbols and coverage<math.ceil(.5*len(symbols)):lines.append("כיסוי טרי נמוך: לא הופקו מועמדות.")
        lines.append("דילול, Float ומניפולציה לא אומתו במלואם. מחקר מדומה בלבד; אין פקודות מסחר.")
        if selected or manual:notify("\n".join(lines))
        with connect() as db:
            db.executemany("INSERT OR IGNORE INTO picks VALUES(?,?,?,?)",[(day,s,now.timestamp(),n) for s,n in selected])
            db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?,?)",(day,slot,"manual" if manual else "auto",now.timestamp(),coverage,len(symbols),len(scores)))
        return None
    finally:LOCK.release()

def selftest():
    now=datetime(2026,12,1,10,0,tzinfo=scanner.NY);t=now.isoformat();prior="2026-11-30"
    r={"minuteBar":{"t":t,"c":2.2},"dailyBar":{"t":t,"v":300000,"o":2.12,"h":2.22,"l":2.1},"prevDailyBar":{"t":prior+"T14:30:00Z","c":2,"v":300000},"latestQuote":{"t":t,"bp":2.19,"ap":2.21}}
    assert classify(r,now,prior,30,390)[1] is not None
    assert classify(r,now+timedelta(minutes=15),prior,45,390)==(False,None)
    r["latestQuote"]["ap"]=2.5
    assert classify(r,now,prior,30,390)==(True,None)
    assert RISK.search("Company announces public offering")
    print("PASS: penny price, fresh quote, spread and risk keyword filters")
if __name__=="__main__":selftest()
