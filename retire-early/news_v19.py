"""Private news collection; not a sentiment engine or trade recommendation."""
import json, sqlite3, time, os
from datetime import datetime,timedelta,timezone
from pathlib import Path
import scanner
CONFIG=json.loads(Path(__file__).with_name("settings_v17.json").read_text())
DB=Path(os.environ.get("RETIRE_NEWS_DB","/data/news.sqlite3"))
def connect(path=None):
    db=sqlite3.connect(path or DB,timeout=10)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS articles(id TEXT PRIMARY KEY, published TEXT, updated TEXT, source TEXT, headline TEXT, symbols TEXT, url TEXT, collected REAL);
    CREATE TABLE IF NOT EXISTS polls(ts REAL PRIMARY KEY, state TEXT NOT NULL, count INTEGER NOT NULL, detail TEXT NOT NULL);
    """)
    return db
def interval(now,session):
    if session:
        op=datetime.fromisoformat(session["date"]+"T"+session["open"]).replace(tzinfo=scanner.NY)
        close=datetime.fromisoformat(session["date"]+"T"+session["close"]).replace(tzinfo=scanner.NY)
        if op<=now<close:return CONFIG["news_regular_minutes"]
        if 4<=now.hour<20:return CONFIG["news_extended_minutes"]
    return CONFIG["news_off_minutes"]
def collect(now,session,path=None,force=False):
    now=now.astimezone(scanner.NY); ts=now.timestamp()
    with connect(path) as db:
        last=db.execute("SELECT MAX(ts) FROM polls").fetchone()[0]
        good=db.execute("SELECT MAX(ts) FROM polls WHERE state='complete'").fetchone()[0]
    if not force and last is not None and ts-last<interval(now,session)*60:return False
    start=max(now-timedelta(days=CONFIG["news_lookback_days"]),datetime.fromtimestamp(good,scanner.NY)-timedelta(minutes=60)) if good else now-timedelta(days=CONFIG["news_lookback_days"])
    params={"symbols":",".join(CONFIG["symbols"]),"start":start.isoformat(),"end":now.isoformat(),"limit":50,"sort":"desc","include_content":"false"}
    seen=set(); rows={};state="partial";detail="page cap"
    try:
        for _ in range(20):
            page=scanner.request("https://data.alpaca.markets","/v1beta1/news",params)
            articles=page.get("news")
            if not isinstance(articles,list):raise ValueError("malformed")
            for a in articles:
                if not isinstance(a,dict) or not a.get("id") or not a.get("created_at") or not a.get("source") or not a.get("headline"):raise ValueError("missing article metadata")
                published=datetime.fromisoformat(a["created_at"].replace("Z","+00:00"))
                if published.tzinfo is None or published>now:raise ValueError("invalid publication time")
                rows[str(a["id"])]=(str(a["id"]),a["created_at"],str(a.get("updated_at","")),str(a["source"])[:100],str(a["headline"])[:500],json.dumps(a.get("symbols",[])),str(a.get("url",""))[:1000],ts)
            token=page.get("next_page_token")
            if not token:
                state="complete";detail="provider pages exhausted";break
            if token in seen:raise ValueError("repeat page")
            seen.add(token);params["page_token"]=token
    except Exception:
        state="failed";detail="provider or validation error"
    with connect(path) as db:
        db.executemany("INSERT OR REPLACE INTO articles VALUES(?,?,?,?,?,?,?,?)",rows.values())
        db.execute("INSERT OR REPLACE INTO polls VALUES(?,?,?,?)",(ts,state,len(rows),detail))
        db.execute("DELETE FROM articles WHERE collected<?",(ts-10*86400,))
    return True
def summary(path=None):
    with connect(path) as db:
        r=db.execute("SELECT ts,state,count FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
        count=db.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    if not r:return "📰 טרם בוצעה בדיקת חדשות."
    return f"📰 ניטור חדשות: {datetime.fromtimestamp(r[0],scanner.NY):%d.%m %H:%M} ניו יורק | {r[1]} | {r[2]} פריטים בבדיקה | {count} במאגר. איסוף בלבד; אין אימות השפעה או סנטימנט."
def private_report(path=None):
    with connect(path) as db:
        rows=db.execute("SELECT published,source,headline FROM articles ORDER BY published DESC LIMIT 8").fetchall()
    return summary(path)+"\n\n"+"\n\n".join(f"{d[:16]} | {s}\n{h}" for d,s,h in rows)
def selftest():
    import tempfile
    now=datetime(2026,11,25,10,tzinfo=scanner.NY)
    s={"date":"2026-11-25","open":"09:30","close":"16:00"}
    assert interval(now,s)==5 and interval(now.replace(hour=8),s)==15 and interval(now,None)==60
    original=scanner.request
    scanner.request=lambda *a:{"news":[{"id":1,"created_at":"2026-11-25T13:00:00Z","source":"test","headline":"fixture","symbols":["AAPL"]}],"next_page_token":None}
    try:
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"news.db"
            assert collect(now,s,p) and not collect(now+timedelta(minutes=1),s,p)
            assert collect(now+timedelta(minutes=5),s,p)
            with connect(p) as db:assert db.execute("SELECT COUNT(*) FROM articles").fetchone()[0]==1
            assert "complete" in summary(p)
    finally:scanner.request=original
    print("PASS: exchange-aware news intervals, source timestamps and dedup")
if __name__=="__main__":selftest()
