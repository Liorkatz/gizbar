"""Forward-only, personal research observation. No order creation and no channel data."""
import json, math, os, sqlite3, time
from datetime import datetime,timedelta
from pathlib import Path
import scanner

DB=Path(os.environ.get("RETIRE_FORWARD_DB","/data/forward.sqlite3"))
VERSION="shadow-v1-technical-only"
def connect(path=None):
    db=sqlite3.connect(path or DB,timeout=10);db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sessions(day TEXT PRIMARY KEY, prior TEXT NOT NULL, created REAL NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS observations(day TEXT NOT NULL,symbol TEXT NOT NULL,score INTEGER NOT NULL,created REAL NOT NULL, payload TEXT NOT NULL,next_day TEXT NOT NULL, r1 REAL,r2 REAL, b1 REAL,b2 REAL, PRIMARY KEY(day,symbol));
    """)
    return db
def candidates(rows,limit=5,min_score=90):
    data={r["symbol"]:r for r in rows}
    spy=data.get("SPY")
    if not spy or spy["return20"]<=0 or spy["adjusted_close"]<=spy["sma50"]:return []
    return sorted([r for r in rows if r["symbol"] not in ("SPY","QQQ") and r["score"]>=min_score and r["return20"]>0 and r["annualized_vol20"]<.4 and 50<=r["rsi14"]<=70],key=lambda x:(-x["score"],x["symbol"]))[:limit]
def freeze(db,day,prior,next_day,rows,now,open_at):
    if now>=open_at:return False
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sessions WHERE day=?",(day,)).fetchone():return False
        picks=candidates(rows)
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",(day,prior,now,"shadow_only","unvalidated technical screen; no news or full skill review"))
        db.executemany("INSERT INTO observations(day,symbol,score,created,payload,next_day) VALUES(?,?,?,?,?,?)",[(day,x["symbol"],x["score"],now,json.dumps(x,allow_nan=False),next_day) for x in picks])
    return True
def outcome(entry,exit):
    if not all(math.isfinite(x) and x>0 for x in (entry,exit)):return None
    return exit*.999/(entry*1.001)-1
def completed_bars(symbol,day,last):
    data=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",{"symbols":symbol,"timeframe":"1Day","start":day,"end":(datetime.fromisoformat(last).date()+timedelta(days=1)).isoformat(),"feed":"iex","adjustment":"raw","limit":20})
    rows=data.get("bars",{}).get(symbol,[])
    return {scanner.day(b["t"]):b for b in rows}
def cycle(scan_db,paused=False):
    now=datetime.now(scanner.NY);today=now.date()
    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(today-timedelta(days=15)).isoformat(),"end":(today+timedelta(days=10)).isoformat()})
    sessions=sorted(cal,key=lambda x:x["date"])
    done=[x["date"] for x in sessions if x["date"]<today.isoformat()]
    with connect() as db:
        pending=db.execute("SELECT * FROM observations WHERE day<? AND (r1 IS NULL OR r2 IS NULL) ORDER BY day LIMIT 30",(today.isoformat(),)).fetchall()
        for p in pending:
            bars=completed_bars(p["symbol"],p["day"],p["next_day"])
            spy=completed_bars("SPY",p["day"],p["next_day"])
            if p["day"] not in bars or p["day"] not in spy:continue
            for n,d in [(1,p["day"]),(2,p["next_day"])]:
                if d>=today.isoformat() or d not in bars or d not in spy:continue
                ret=outcome(float(bars[p["day"]]["o"]),float(bars[d]["c"]))
                bench=outcome(float(spy[p["day"]]["o"]),float(spy[d]["c"]))
                if ret is not None and bench is not None:
                    db.execute(f"UPDATE observations SET r{n}=?,b{n}=? WHERE day=? AND symbol=? AND r{n} IS NULL",(ret,bench,p["day"],p["symbol"]))
    if paused or now.hour<8 or not done:return False
    i=next((i for i,x in enumerate(sessions) if x["date"]==today.isoformat()),None)
    if i is None or i+1>=len(sessions):return False
    op=datetime.fromisoformat(sessions[i]["date"]+"T"+sessions[i]["open"]).replace(tzinfo=scanner.NY).timestamp()
    if now.timestamp()>=op:return False
    with sqlite3.connect(f"file:{scan_db}?mode=ro",uri=True) as s:
        rows=[json.loads(x[0]) for x in s.execute("SELECT payload FROM scans WHERE session=? AND version=?",(done[-1],scanner.VERSION))]
    if len(rows)<24:return False
    with connect() as db:return freeze(db,today.isoformat(),done[-1],sessions[i+1]["date"],rows,now.timestamp(),op)
def summary():
    with connect() as db:
        count=db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        total=db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        lines=[f"מבחן צל ליום–יומיים | {count} ימי סריקה | {total} תצפיות"]
        for n in (1,2):
            row=db.execute(f"SELECT COUNT(r{n}),SUM(r{n}>0),AVG(r{n}),AVG(r{n}-b{n}) FROM observations").fetchone()
            lines.append(f"{n} ימים: {row[0]} סגורות"+(f", {row[1] or 0} חיוביות, ממוצע {row[2]:+.2%}, עודף מול SPY {row[3]:+.2%}" if row[0] else ", אין תוצאות עדיין"))
        return "\n".join(lines)+"\nמחקר טכני בלבד; החלקה 0.1% לכל צד, לפני מס והמרה."
def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"test.db"
        good={"symbol":"SPY","score":100,"return20":.05,"adjusted_close":110,"sma50":100,"annualized_vol20":.2,"rsi14":60}
        other=dict(good,symbol="TEST")
        with connect(p) as db:
            assert freeze(db,"2026-12-01","2026-11-30","2026-12-02",[good,other],1,2)
            assert not freeze(db,"2026-12-01","2026-11-30","2026-12-02",[good,other],1,2)
            assert not freeze(db,"2026-12-02","2026-12-01","2026-12-03",[good,other],3,2)
            assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]==1
        assert not candidates([other]) and not candidates([dict(good,return20=-.01),other])
        assert outcome(100,102)>0 and outcome(100,100)<0 and outcome(0,100) is None
    print("PASS: forward-only dates, market gate, immutable selection and slippage")
if __name__=="__main__":selftest()
