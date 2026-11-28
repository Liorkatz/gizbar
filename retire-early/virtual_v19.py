"""Approval-only local simulation. No broker order endpoint."""
import math, sqlite3, json, time, os
from pathlib import Path
from datetime import datetime, timedelta
import scanner
from news_v17 import CONFIG

CAPITAL=1000.0
ALLOCATION=200.0
SLIPPAGE=.001
THRESHOLD=CONFIG["min_score"]
DB=Path(os.environ.get("RETIRE_VIRTUAL_DB","/data/virtual.sqlite3"))
def connect(path=None):
    p=Path(path or DB); p.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(p,timeout=10);db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS proposals(id INTEGER PRIMARY KEY, day TEXT NOT NULL, open_at REAL NOT NULL, side TEXT NOT NULL, symbol TEXT NOT NULL, score INTEGER, position_id INTEGER, state TEXT NOT NULL DEFAULT 'pending', created REAL NOT NULL, approved REAL, qty REAL, price REAL, pnl REAL, reason TEXT, UNIQUE(day,side,symbol));
    CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, entry_day TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL NOT NULL, proposal_id INTEGER, action TEXT NOT NULL, detail TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS notices(day TEXT PRIMARY KEY);
    """)
    return db
def event(db,pid,action,detail=""):
    db.execute("INSERT INTO events(ts,proposal_id,action,detail) VALUES(?,?,?,?)",(time.time(),pid,action,detail))
def propose(db,day,op,side,symbol,score=None,position_id=None):
    cur=db.execute("INSERT OR IGNORE INTO proposals(day,open_at,side,symbol,score,position_id,created) VALUES(?,?,?,?,?,?,?)",(day,op,side,symbol,score,position_id,time.time()))
    if cur.rowcount: event(db,cur.lastrowid,"proposed")
def usage(db,month):
    r=db.execute("SELECT COUNT(*) n,COALESCE(SUM(qty),0) q,SUM(side='buy') b,SUM(side='sell') s FROM proposals WHERE state='filled' AND substr(day,1,7)=?",(month,)).fetchone()
    return int(r["n"]),float(r["q"]),int(r["b"] or 0),int(r["s"] or 0)
def daily_usage(db,day):
    r=db.execute("SELECT COUNT(*) n,COALESCE(SUM(qty),0) q,SUM(side='buy') b,SUM(side='sell') s FROM proposals WHERE state='filled' AND day=?",(day,)).fetchone()
    return int(r["n"]),float(r["q"]),int(r["b"] or 0),int(r["s"] or 0)
def positions(db): return db.execute("SELECT * FROM positions WHERE closed=0 ORDER BY id").fetchall()
def cash(db):
    return CAPITAL+db.execute("SELECT COALESCE(SUM(CASE WHEN side='buy' THEN -qty*price ELSE qty*price END),0) FROM proposals WHERE state='filled'").fetchone()[0]
def decide(pid,approve,path=None,now=None):
    now=time.time() if now is None else now
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        p=db.execute("SELECT * FROM proposals WHERE id=?",(pid,)).fetchone()
        if not p or p["state"]!="pending":return "ההצעה כבר טופלה או אינה קיימת."
        if now>=p["open_at"]:
            db.execute("UPDATE proposals SET state='expired',reason='deadline' WHERE id=?",(pid,));event(db,pid,"expired")
            return "מועד האישור חלף. לא נרשמה עסקה."
        if not approve:
            db.execute("UPDATE proposals SET state='declined' WHERE id=?",(pid,));event(db,pid,"declined")
            return "ההצעה נדחתה ונשמרה ביומן."
        n,q,b,s=daily_usage(db,p["day"])
        ps=positions(db)
        pending=db.execute("SELECT COUNT(*) FROM proposals WHERE state='approved' AND side='buy' AND day=?",(p["day"],)).fetchone()[0]
        if p["side"]=="buy":
            if b+pending>=5 or len(ps)+pending>=5 or cash(db)<(pending+1)*ALLOCATION or any(x["symbol"]==p["symbol"] for x in ps):
                return "אין מכסה, יתרת מזומן או מקום מספיק, כולל שריון מכירות."
        else:
            if not any(x["id"]==p["position_id"] for x in ps) or s>=5 or n>=10:
                return "אין פוזיציה פתוחה או מכסת מכירה זמינה."
        db.execute("UPDATE proposals SET state='approved',approved=? WHERE id=?",(now,pid));event(db,pid,"approved")
        return "✅ אושר לניסוי בלבד. הביצוע יירשם לפי פתיחת המסחר המתוכננת, לאחר שהנתון יהיה זמין."
def fill(db,p,raw):
    if not math.isfinite(raw) or raw<=0:return
    n,q,b,s=daily_usage(db,p["day"]);ps=positions(db)
    price=raw*(1+SLIPPAGE if p["side"]=="buy" else 1-SLIPPAGE)
    reason=None; pnl=None
    if p["side"]=="buy":
        qty=math.floor(ALLOCATION/price*1e6)/1e6
        if qty<=0 or b>=5 or len(ps)>=5 or cash(db)+1e-8<qty*price or any(x["symbol"]==p["symbol"] for x in ps):
            reason="limit_or_cash"
        else:
            db.execute("INSERT INTO positions(symbol,entry_day,qty,price) VALUES(?,?,?,?)",(p["symbol"],p["day"],qty,price))
    else:
        pos=next((x for x in ps if x["id"]==p["position_id"]),None)
        qty=pos["qty"] if pos else 0
        if not pos or s>=5 or n>=10:reason="limit_or_position"
        else:
            pnl=qty*(price-pos["price"])
            db.execute("UPDATE positions SET closed=1 WHERE id=?",(pos["id"],))
    if reason:
        db.execute("UPDATE proposals SET state='unfilled',reason=? WHERE id=?",(reason,p["id"]));event(db,p["id"],"unfilled",reason)
    else:
        db.execute("UPDATE proposals SET state='filled',qty=?,price=?,pnl=? WHERE id=?",(qty,price,pnl,p["id"]));event(db,p["id"],"filled","IEX daily open plus simulated 0.1% adverse slippage")
def summary(path=None):
    with connect(path) as db:
        month=datetime.now(scanner.NY).strftime("%Y-%m")
        n,q,b,s=usage(db,month)
        dn,dq,buys,sells=daily_usage(db,datetime.now(scanner.NY).date().isoformat())
        r=db.execute("SELECT COUNT(*) n,COALESCE(SUM(pnl),0) pnl,SUM(pnl>0) wins,SUM(pnl<0) losses FROM proposals WHERE state='filled' AND side='sell'").fetchone()
        ps=positions(db)
        waiting=db.execute("SELECT COUNT(*) FROM proposals WHERE state='approved'").fetchone()[0]
        states=db.execute("SELECT state,COUNT(*) n FROM proposals GROUP BY state").fetchall()
        return (f"🏦 תיק וירטואלי בלבד\nהון התחלתי: ${CAPITAL:.2f}\nמזומן: ${cash(db):.2f}\nעלות פוזיציות פתוחות: ${sum(x['qty']*x['price'] for x in ps):.2f}\nרווח/הפסד ממומש: ${r['pnl']:+.2f}\nסגורות: {r['n']} | רווחיות: {r['wins'] or 0} | מפסידות: {r['losses'] or 0}\nהיום: {dn}/10 פעולות; קניות {buys}/5; מכירות {sells}/5\nחודש {month}: {n} פעולות\nפתוחות: {len(ps)} | ממתינות לביצוע: {waiting}\nיומן: "+", ".join(f"{x['state']}={x['n']}" for x in states)+"\nשווי שוק פתוח טרם מחושב; לפני מס והמרה.")
def history(path=None):
    with connect(path) as db:
        rows=db.execute("SELECT * FROM proposals ORDER BY id DESC LIMIT 15").fetchall()
    return "📋 15 רשומות אחרונות (כל הרשומות נשמרות)\n"+("\n".join(f"#{p['id']} {p['day']} {p['side']} {p['symbol']} {p['state']}"+(f" P/L ${p['pnl']:+.2f}" if p["pnl"] is not None else "") for p in rows) or "טרם נוצרו הצעות.")
def pending_message(day=None):
    with connect() as db:
        rows=db.execute("SELECT * FROM proposals WHERE state='pending' AND open_at>? ORDER BY side DESC,score DESC,id LIMIT 12",(time.time(),)).fetchall()
    text="🎯 מועמדות לניסוי קבוצתי בלבד — לא המלצת קנייה.\nסינון טכני ו-Stockbee A/A-; חובה לבצע בדיקת גרף, חדשות וסיכון ידנית לפני אישור. אין כאן המלצה מאומתת.\nאישור עד הפתיחה; ביצוע מדומה לפי פתיחת IEX והחלקה. מכירה דורשת אישור נפרד."
    buttons=[]
    for p in rows:
        side="קנייה" if p["side"]=="buy" else "מכירה"
        text+=f"\n#{p['id']} {side} {p['symbol']} | {p['day']}"+(f" | ציון {p['score']}/100" if p["score"] is not None else "")
        buttons.append([{"text":f"אשר {side} {p['symbol']}","callback_data":f"vp:a:{p['id']}"},{"text":"דחה","callback_data":f"vp:d:{p['id']}"}])
    if not rows:text+="\nאין הצעות ממתינות."
    return text,{"inline_keyboard":buttons+[[{"text":"🏦 תיק","callback_data":"ch:portfolio"},{"text":"☰ תפריט","callback_data":"ch:menu"}]]}
def cycle(scan_db, notify, paused=False):
    now=datetime.now(scanner.NY);today=now.date()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        expired=db.execute("SELECT id FROM proposals WHERE state='pending' AND open_at<=?",(now.timestamp(),)).fetchall()
        for p in expired:
            db.execute("UPDATE proposals SET state='expired',reason='deadline' WHERE id=?",(p["id"],));event(db,p["id"],"expired")
        approved=db.execute("SELECT * FROM proposals WHERE state='approved' AND day<? ORDER BY day,side DESC,id",(today.isoformat(),)).fetchall()
        for p in approved:
            # Use the now-completed session's unadjusted daily opening bar, not a current quote.
            data=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",{"symbols":p["symbol"],"timeframe":"1Day","start":p["day"],"end":(datetime.fromisoformat(p["day"]).date()+timedelta(days=1)).isoformat(),"feed":"iex","adjustment":"raw","limit":10})
            bars=[x for x in data.get("bars",{}).get(p["symbol"],[]) if scanner.day(x["t"])==p["day"]]
            if len(bars)==1:fill(db,p,float(bars[0]["o"]))
            elif (today-datetime.fromisoformat(p["day"]).date()).days>7:
                db.execute("UPDATE proposals SET state='unfilled',reason='missing_open' WHERE id=?",(p["id"],));event(db,p["id"],"unfilled","missing_open")
    if paused:return
    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":(today-timedelta(days=15)).isoformat(),"end":today.isoformat()})
    prior=[x["date"] for x in cal if x["date"]<today.isoformat()]
    cur=next((x for x in cal if x["date"]==today.isoformat()),None)
    if not cur or not prior:return
    op=datetime.fromisoformat(cur["date"]+"T"+cur["open"]).replace(tzinfo=scanner.NY).timestamp()
    if now.timestamp()>=op or now.timestamp()<op-CONFIG["preopen_minutes"]*60:return
    with connect() as db:
        if db.execute("SELECT 1 FROM notices WHERE day=?",(cur["date"],)).fetchone():return
        with sqlite3.connect(f"file:{scan_db}?mode=ro",uri=True) as scan:
            rows=[json.loads(x[0]) for x in scan.execute("SELECT payload FROM scans WHERE session=? AND version=?",(max(prior),scanner.VERSION))]
        from forward import candidates
        picks=candidates(rows,limit=None,min_score=CONFIG["min_score"]) if len(rows)>=math.ceil(.8*len(scanner.SYMBOLS)) else []
        # Require a fresh, successful news query. Headlines are for owner review, not an automated sentiment verdict.
        screened=[]
        # Upstream scoring is an additional manual-review gate, not a trading signal.
        if picks:
            try:
                import stockbee_v17
                upstream_results=stockbee_v17.run(max(prior))
            except Exception:
                upstream_results={}
        else:upstream_results={}
        for r in picks:
            if upstream_results.get(r["symbol"],{}).get("local_action")!="MANUAL_REVIEW_ONLY":continue
            try:
                news=scanner.request("https://data.alpaca.markets","/v1beta1/news",{"symbols":r["symbol"],"start":(now-timedelta(days=3)).isoformat(),"end":now.isoformat(),"limit":10})
                if not isinstance(news.get("news"),list):continue
                bars=scanner.request("https://data.alpaca.markets","/v2/stocks/bars",{"symbols":r["symbol"],"timeframe":"1Day","start":(today-timedelta(days=30)).isoformat(),"end":today.isoformat(),"feed":"iex","adjustment":"all","limit":30})
                seq=sorted([x for x in bars.get("bars",{}).get(r["symbol"],[]) if scanner.day(x["t"])<=max(prior)],key=lambda x:x["t"])
                if len(seq)<15 or scanner.day(seq[-1]["t"])!=max(prior):continue
                b=seq[-1]; prev=seq[-2]
                avg=sum(x["v"] for x in seq[-11:-1])/10
                # Conservative local breakout filter inspired by Stockbee; not the original skill.
                if not (b["c"]>=CONFIG["min_price"] and b["c"]/prev["c"]>=1+CONFIG["min_breakout_pct"]/100 and avg>0 and b["v"]>=CONFIG["min_volume_ratio"]*avg and b["v"]*b["c"]>=CONFIG["min_iex_dollar_volume"] and b["h"]>b["l"] and (b["c"]-b["l"])/(b["h"]-b["l"])>=CONFIG["min_close_location"] and 0<(b["c"]-b["l"])/b["c"]<=CONFIG["max_risk_pct"]/100):continue
                screened.append((r["symbol"],r["score"]))
            except Exception:continue
        rows=screened
        if time.time()>=op:return
        db.execute("BEGIN IMMEDIATE")
        ps=positions(db)
        for p in ps:
            if p["entry_day"]<cur["date"]:propose(db,cur["date"],op,"sell",p["symbol"],position_id=p["id"])
        held={p["symbol"] for p in ps}
        n,q,b,s=daily_usage(db,cur["date"])
        if b<5 and len(ps)<5:
            for symbol,score in [r for r in rows if r[0] not in held and r[0] not in CONFIG["benchmarks"]][:min(CONFIG["max_candidates"],5-b,5-len(ps))]:
                propose(db,cur["date"],op,"buy",symbol,score)
    # No user IDs or prices in logs. Retry notification on failure, without duplicating ledger entries.
    text,markup=pending_message()
    notify(text,markup)
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO notices VALUES(?)",(cur["date"],))
        event(db,None,"daily_notice",cur["date"])
def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"v.db";future=time.time()+1000
        with connect(p) as db:propose(db,"2026-11-27",future,"buy","TEST",90)
        assert "אושר" in decide(1,True,p)
        assert "כבר" in decide(1,True,p)
        with connect(p) as db:
            row=db.execute("SELECT * FROM proposals WHERE id=1").fetchone();fill(db,row,100)
            assert len(positions(db))==1 and usage(db,"2026-11")[0]==1
            pos=positions(db)[0];propose(db,"2026-11-30",future,"sell","TEST",position_id=pos["id"])
        assert "אושר" in decide(2,True,p)
        with connect(p) as db:
            fill(db,db.execute("SELECT * FROM proposals WHERE id=2").fetchone(),105)
            assert not positions(db) and usage(db,"2026-11")[0]==2 and cash(db)>CAPITAL
            propose(db,"2026-11-30",future,"buy","OTHER",90)
        assert "נדחתה" in decide(3,False,p)
    print("PASS: virtual approval, duplicate prevention, fill, P/L, decline and monthly count")
if __name__=="__main__":selftest()
