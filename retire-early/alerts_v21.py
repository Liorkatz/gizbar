"""V1.9: bounded universe, intraday research watchlist, durable group alerts.
No broker orders, no raw provider prices/headlines in group messages."""
import json, math, os, re, sqlite3, time
from pathlib import Path
from datetime import datetime,timedelta
import scanner
from news_v17 import CONFIG

DB=Path(os.environ.get("RETIRE_ALERT_DB","/data/alerts-v19.sqlite3"))
BASE=tuple(scanner.SYMBOLS)
MAX_SYMBOLS=500
BATCH=100
AUTO_INTERVAL_SECONDS=7200

def connect(path=None):
    p=Path(path or DB);p.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(p,timeout=15)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS universe(day TEXT PRIMARY KEY,symbols TEXT,eligible INTEGER,ranked INTEGER);
    CREATE TABLE IF NOT EXISTS delivery(key TEXT PRIMARY KEY,sent REAL);
    CREATE TABLE IF NOT EXISTS signals(day TEXT,symbol TEXT,created REAL,reason TEXT,PRIMARY KEY(day,symbol));
    CREATE TABLE IF NOT EXISTS cycles(ts REAL PRIMARY KEY,day TEXT,state TEXT,coverage INTEGER,candidates INTEGER);
    """)
    return db

def chunks(items,n=BATCH):
    for i in range(0,len(items),n):yield items[i:i+n]

def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)
def snapshots(symbols):
    result={}
    for group in chunks(symbols):
        data=scanner.request("https://data.alpaca.markets","/v2/stocks/snapshots",{"symbols":",".join(group),"feed":"iex"})
        if not isinstance(data,dict):raise RuntimeError("Malformed snapshots")
        result.update({s:v for s,v in data.items() if s in group and isinstance(v,dict)})
    return result

def refresh_universe(day):
    with connect() as db:
        row=db.execute("SELECT symbols,eligible,ranked FROM universe WHERE day=?",(day,)).fetchone()
    if row:return json.loads(row[0]),row[1],row[2]
    assets=scanner.request("https://paper-api.alpaca.markets","/v2/assets",{"status":"active","asset_class":"us_equity"})
    if not isinstance(assets,list):raise RuntimeError("Malformed asset universe")
    eligible=sorted({a["symbol"] for a in assets if a.get("tradable") and a.get("exchange") in ("NYSE","NASDAQ","ARCA","AMEX","BATS") and isinstance(a.get("symbol"),str) and re.fullmatch(r"[A-Z]{1,5}",a["symbol"])})
    if len(eligible)<MAX_SYMBOLS:raise RuntimeError("Asset universe unexpectedly small")
    ranked=[]
    for symbol,s in snapshots(eligible).items():
        bar=s.get("prevDailyBar") or {}
        c,v=bar.get("c"),bar.get("v")
        if finite(c) and finite(v) and c>=CONFIG["min_price"] and v>0:
            try:age=(datetime.fromisoformat(day).date()-datetime.fromisoformat(bar["t"].replace("Z","+00:00")).astimezone(scanner.NY).date()).days
            except Exception:continue
            if 0<age<=7:ranked.append((c*v,symbol))
    if len(ranked)<MAX_SYMBOLS:raise RuntimeError("Insufficient liquid asset coverage")
    symbols=list(dict.fromkeys([*BASE,*[s for _,s in sorted(ranked,reverse=True)]]))[:MAX_SYMBOLS]
    with connect() as db:db.execute("INSERT OR REPLACE INTO universe VALUES(?,?,?,?)",(day,json.dumps(symbols),len(eligible),len(ranked)))
    return symbols,len(eligible),len(ranked)

def emit_once(key,text,notify,path=None):
    # Single caller per cycle; durable deduplication after confirmed Telegram delivery.
    with connect(path) as db:
        if db.execute("SELECT 1 FROM delivery WHERE key=?",(key,)).fetchone():return False
    notify(text)
    with connect(path) as db:db.execute("INSERT OR IGNORE INTO delivery VALUES(?,?)",(key,time.time()))
    return True

def fault(kind,notify):
    now=datetime.now(scanner.NY)
    return emit_once("fault:"+kind+":"+now.strftime("%Y-%m-%d-%H"),"⚠️ תקלה במערכת: "+kind+" | ניסיון חוזר אוטומטי. לא הופקו נתונים חלופיים.",notify)

def window(now,session):
    if not session:return "closed"
    op=datetime.fromisoformat(session["date"]+"T"+session["open"]).replace(tzinfo=scanner.NY)
    close=datetime.fromisoformat(session["date"]+"T"+session["close"]).replace(tzinfo=scanner.NY)
    if op-timedelta(minutes=CONFIG["preopen_minutes"])<=now<op:return "preopen"
    if op<=now<close:return "regular"
    if now>=close:return "after"
    return "closed"

def scan_slot(now,session):
    """Two-hour slots anchored to the actual exchange opening, including early closes."""
    if window(now,session)!="regular":return None
    op=datetime.fromisoformat(session["date"]+"T"+session["open"]).replace(tzinfo=scanner.NY)
    return int((now-op).total_seconds()//AUTO_INTERVAL_SECONDS)

def slot_done(now,session,path=None):
    slot=scan_slot(now,session)
    if slot is None:return False
    op=datetime.fromisoformat(session["date"]+"T"+session["open"]).replace(tzinfo=scanner.NY)
    start=op.timestamp()+slot*AUTO_INTERVAL_SECONDS
    with connect(path) as db:
        return db.execute("SELECT 1 FROM cycles WHERE day=? AND state='complete' AND ts>=? AND ts<? LIMIT 1",(session["date"],start,start+AUTO_INTERVAL_SECONDS)).fetchone() is not None

def classify_snapshot(s,now):
    """Local intraday watchlist rule, not the original Stockbee engine."""
    minute=s.get("minuteBar") or {}; daily=s.get("dailyBar") or {};prev=s.get("prevDailyBar") or {}
    try:
        stamp=datetime.fromisoformat(minute["t"].replace("Z","+00:00"))
        current=float(minute["c"]);previous=float(prev["c"]);v=float(daily["v"])
        op=float(daily["o"]);lo=float(daily["l"]);hi=float(daily["h"])
        if not all(math.isfinite(x) and x>0 for x in (current,previous,v,op,lo,hi)):return None
        if stamp.tzinfo is None or not 0<=(now-stamp).total_seconds()<=600:return None
        if scanner.day(daily["t"])!=now.date().isoformat() or scanner.day(prev["t"])>=now.date().isoformat():return None
        if current<CONFIG["min_price"] or current*v<CONFIG["min_iex_dollar_volume"] or hi<=lo:return None
        gain=(current/previous-1)*100
        risk=(current-lo)/current*100
        if gain<CONFIG["min_breakout_pct"] or not 0<risk<=CONFIG["max_risk_pct"] or (current-lo)/(hi-lo)<CONFIG["min_close_location"] or current<=op:return None
        # Compare cumulative IEX volume to prior full-day volume scaled by regular-session elapsed time.
        # Heuristic only; intraday volume is not uniformly distributed.
        prevvol=float(prev["v"])
        if not math.isfinite(prevvol) or prevvol<=0:return None
        elapsed=max(15,(now.hour*60+now.minute)-(9*60+30))
        ratio=v/(prevvol*min(1,elapsed/390))
        if ratio<CONFIG["min_volume_ratio"]:return None
        return gain*ratio
    except (ValueError,TypeError,KeyError,ZeroDivisionError,OverflowError):return None

def news_context(symbol):
    # News is used internally for event awareness only; no headline or provider content redistributed.
    import news_v17
    if not news_v17.DB.exists():return "חדשות: מצב לא ידוע"
    try:
        with news_v17.connect() as db:
            poll=db.execute("SELECT ts,state FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
            if not poll or poll[1]!="complete" or time.time()-poll[0]>max(600,CONFIG["news_regular_minutes"]*120):return "חדשות: לא אומתו"
            rows=db.execute("SELECT symbols,headline FROM articles WHERE published>=? ORDER BY published DESC LIMIT 500",((datetime.now(scanner.NY)-timedelta(hours=24)).astimezone(__import__("datetime").timezone.utc).isoformat(),)).fetchall()
        for syms,h in rows:
            if symbol not in json.loads(syms):continue
            if re.search(r"\b(earnings|guidance|revenue|profit|forecast)\b",h,re.I):return "קטליזטור אפשרי: דוחות/תחזית; כיוון השפעה לא אומת"
            if re.search(r"\b(acquisition|merger|offering|bankruptcy|lawsuit|investigation)\b",h,re.I):return "אירוע תאגידי אפשרי; סיכון טעון בדיקה"
            return "נמצא אזכור חדשותי; השפעה לא אומתה"
        return "אין אזכור במאגר שנבדק; לא הוכחה היעדרות חדשות"
    except Exception:return "חדשות: בדיקה נכשלה"

def compact_candidate(i,symbol,reason):
    # Keep raw market prices and unverified news headlines out of group messages.
    line=f"{i}. {symbol} — מומנטום ומחזור מוגבר"
    if reason.startswith("קטליזטור אפשרי"):line+=" | דוחות/תחזית: השפעה לא אומתה"
    elif reason.startswith("אירוע תאגידי אפשרי"):line+=" | אירוע תאגידי: נדרש בירור"
    elif reason.startswith("חדשות:"):line+=" | בדיקת חדשות לא הושלמה"
    return line

def run(now,session,notify):
    day=now.date().isoformat()
    phase=window(now,session)
    if phase=="closed":return
    if phase=="after":
        with connect() as db:
            count=db.execute("SELECT COUNT(*) FROM signals WHERE day=?",(day,)).fetchone()[0]
            cycles=db.execute("SELECT COUNT(*),MAX(coverage) FROM cycles WHERE day=? AND state='complete'",(day,)).fetchone()
        emit_once("close:"+day,f"📋 סיכום יום {day} | {count} התראות מחקר | {cycles[0]} סריקות תוך-יומיות תקינות | כיסוי מרבי {cycles[1] or 0}. מסחר מדומה בלבד.",notify)
        return
    if phase=="regular" and slot_done(now,session):return
    symbols,eligible,ranked=refresh_universe(day)
    emit_once("open:"+day,f"🔎 ניטור {day}: מדגם {len(symbols)} ניירות מתוך {eligible} נכסים זמינים; {ranked} דורגו לפי נזילות קודמת. עד 5 התראות מחקר ביום. אין התחייבות למציאת מניות.",notify)
    if phase!="regular":return
    data=snapshots(symbols)
    if len(data)<math.ceil(.8*len(symbols)):raise RuntimeError("Intraday snapshot coverage")
    # A positive market trend is required, using fresh intraday benchmark observations.
    spy=data.get("SPY",{});minute=spy.get("minuteBar") or {};prev=spy.get("prevDailyBar") or {}
    try:
        ts=datetime.fromisoformat(minute["t"].replace("Z","+00:00"))
        a,b=float(minute["c"]),float(prev["c"])
        gate=0<=(now-ts).total_seconds()<=600 and all(math.isfinite(x) and x>0 for x in (a,b)) and a>b
    except Exception:gate=False
    picks=[]
    if gate:
        for symbol in symbols:
            if symbol in CONFIG["benchmarks"]:continue
            score=classify_snapshot(data.get(symbol,{}),now)
            if score is not None:picks.append((score,symbol))
    with connect() as db:
        old={r[0] for r in db.execute("SELECT symbol FROM signals WHERE day=?",(day,))}
    remaining=max(0,CONFIG["max_candidates"]-len(old))
    selected=[]
    for _,symbol in sorted(picks,reverse=True):
        if len(selected)>=remaining:break
        if symbol in old:continue
        selected.append((symbol,news_context(symbol)))
    if selected:
        lines=[f"🔔 סריקת שוק {now:%H:%M} NY | {len(selected)} מועמדות חדשות"]
        lines.extend(compact_candidate(i,s,reason) for i,(s,reason) in enumerate(selected,1))
        lines.append("מחקר בלבד | סיכון כולל טרם אומת | אין מסחר אוטומטי.")
        key="slot:"+day+":"+str(scan_slot(now,session))
        emit_once(key,"\n".join(lines),notify)
        with connect() as db:
            db.executemany("INSERT OR IGNORE INTO signals VALUES(?,?,?,?)",[(day,s,now.timestamp(),reason) for s,reason in selected])
    elif not picks:
        emit_once("empty:"+day,"ℹ️ לא נמצאו מניות שעברו את הסינון. המעקב נמשך אחת לשעתיים.",notify)
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO cycles VALUES(?,?,?,?,?)",(now.timestamp(),day,"complete",len(data),len(picks)))

def news_alert(now,notify):
    import news_v17
    with news_v17.connect() as db:
        p=db.execute("SELECT ts,state,count FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
    if not p:return
    if p[1]!="complete":fault("איסוף חדשות חלקי או נכשל",notify)
    # Individual news is not redistributed; event awareness is attached to screened symbols.

def status():
    with connect() as db:
        u=db.execute("SELECT day,symbols,eligible FROM universe ORDER BY day DESC LIMIT 1").fetchone()
        c=db.execute("SELECT ts,coverage,candidates FROM cycles ORDER BY ts DESC LIMIT 1").fetchone()
    return ("מדגם תוך-יומי: "+(f"{len(json.loads(u[1]))}/{u[2]} ({u[0]})" if u else "טרם נטען")+
            "\nסריקה תוך-יומית: "+(f"{datetime.fromtimestamp(c[0],scanner.NY):%d.%m %H:%M} NY | {c[1]} נבדקו | {c[2]} עברו" if c else "טרם בוצעה"))

def selftest():
    import tempfile
    from datetime import timezone
    now=datetime(2026,11,30,10,0,tzinfo=scanner.NY)
    stamp=now.astimezone(timezone.utc).isoformat()
    prior="2026-11-27T14:30:00+00:00"
    s={"minuteBar":{"t":stamp,"c":104},"dailyBar":{"t":stamp,"o":100,"l":101,"h":104,"v":100000},"prevDailyBar":{"t":prior,"c":99,"v":200000}}
    assert classify_snapshot(s,now) is not None
    assert classify_snapshot(s,now+timedelta(minutes=20)) is None
    assert classify_snapshot({},now) is None
    assert compact_candidate(1,"TEST","אין אזכור במאגר שנבדק; לא הוכחה היעדרות חדשות")=="1. TEST — מומנטום ומחזור מוגבר"
    assert "נדרש בירור" in compact_candidate(1,"TEST","אירוע תאגידי אפשרי; סיכון טעון בדיקה")
    assert "לא הושלמה" in compact_candidate(1,"TEST","חדשות: לא אומתו")
    session={"date":"2026-11-30","open":"09:30","close":"16:00"}
    assert window(now,session)=="regular" and window(now.replace(hour=17),session)=="after"
    assert scan_slot(now,session)==0 and scan_slot(now.replace(hour=12),session)==1
    assert scan_slot(now.replace(hour=14),session)==2 and scan_slot(now.replace(hour=17),session) is None
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"test.db";out=[]
        assert not slot_done(now,session,p)
        with connect(p) as db:db.execute("INSERT INTO cycles VALUES(?,?,?,?,?)",(now.timestamp(),session["date"],"complete",500,0))
        assert slot_done(now+timedelta(minutes=30),session,p)
        assert not slot_done(now+timedelta(hours=2),session,p)
        assert emit_once("one","message",out.append,p)
        assert not emit_once("one","message",out.append,p)
        assert out==["message"]
        try:emit_once("two","message",lambda _:(_ for _ in ()).throw(ValueError()),p)
        except ValueError:pass
        assert emit_once("two","message",out.append,p)
    print("PASS: fresh snapshot gate, calendar window and durable message dedup")
if __name__=="__main__":selftest()
