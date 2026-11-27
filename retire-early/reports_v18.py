"""Read-only research reports with explicit provenance and coverage."""
import json, sqlite3, threading, os, time
from pathlib import Path
import scanner, stockbee_v17, backtest
from news_v17 import CONFIG
CATALOG=Path(__file__).with_name("skills_catalog.json")
BACKTEST_PATH=Path(os.environ.get("RETIRE_BACKTEST_REPORT","/data/backtest-v18.json"))
LOCK=threading.Lock()
STATE={"running":False,"error":False}
def rows(path):
    if not Path(path).exists():return None,[]
    with sqlite3.connect(f"file:{path}?mode=ro",uri=True) as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scans'").fetchone()
        if not exists:return None,[]
        date=db.execute("SELECT MAX(session) FROM scans WHERE version=?",(scanner.VERSION,)).fetchone()[0]
        if not date:return None,[]
        result=[json.loads(x[0]) for x in db.execute("SELECT payload FROM scans WHERE session=? AND version=? ORDER BY score DESC,symbol",(date,scanner.VERSION))]
    return date,result
def market(path):
    date,data=rows(path)
    if not data:return "אין סריקת שוק שמורה."
    lines=[f"מצב מדדי ייחוס | סריקת {date} | IEX | {len(data)}/{len(scanner.SYMBOLS)} ניירות"]
    for r in data:
        if r["symbol"] in CONFIG["benchmarks"]:
            lines.append(f"{r['symbol']}: {'מעל' if r['adjusted_close']>r['sma50'] else 'מתחת'} SMA50 | תשואת 20 ימים {r['return20']:+.2%} | RSI {r['rsi14']:.1f}")
    lines.append("צילום מצב היסטורי; אינו מחיר חי, אינו Market Environment המלא ואינו איתות.")
    return "\n".join(lines)
def momentum():
    p=stockbee_v17.DB
    if not p.exists():return "טרם נשמרה תוצאת Stockbee."
    with sqlite3.connect(f"file:{p}?mode=ro",uri=True) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='screenings'").fetchone():return "אין תוצאות Stockbee."
        day=db.execute("SELECT MAX(session) FROM screenings WHERE version=?",(stockbee_v17.VERSION,)).fetchone()[0]
        data=[json.loads(x[0]) for x in db.execute("SELECT payload FROM screenings WHERE session=? AND version=?",(day,stockbee_v17.VERSION))]
    good=[r for r in data if r.get("local_action")=="MANUAL_REVIEW_ONLY"]
    return f"Stockbee | {day} | {len(data)} ניירות נבדקו\n"+("\n".join(f"{r.get('symbol','?')} | {r.get('rating','?')} | {r.get('state','?')}" for r in good[:15]) if good else "אין מועמדות A/A- לבדיקה ידנית.")+"\nתוצאה היסטורית, לא המלצת קנייה."
def skills():
    data=json.loads(CATALOG.read_text())["skills"]
    categories={}
    for item in data:categories.setdefault(item["category"],[]).append(item)
    lines=[f"קטלוג: {len(data)} מודולים. Stockbee משולב חלקית דרך Alpaca; יתר המודולים אינם מותקנים כמנועי המקור."]
    for cat,items in categories.items():
        lines.append(cat+": "+", ".join(x["id"] for x in items))
    return "\n".join(lines)
def backtest_report():
    if not BACKTEST_PATH.exists():return "אין בדיקת עבר שמורה."
    report=json.loads(BACKTEST_PATH.read_text())
    lines=[f"בדיקת עבר טכנית ל-5 ימי מסחר | {report['first_calendar_session']} עד {report['last_calendar_session']} | {report['windows']} חלונות"]
    for key in ("all","score_ge_80","score_lt_80"):
        row=report[key]
        lines.append(f"{key}: {row['n']} תצפיות"+(f" | ממוצע {row['mean_return']:+.2%} | עודף {row['mean_excess']:+.2%} | חיוביות {row['positive_fraction']:.1%}" if row["n"] else ""))
    lines.append("מדגם ניירות נוכחי, הטיית הישרדות, ללא עמלות או החלקה; אינו מבחן מלא של Stockbee או ראיה לרווחיות.")
    return "\n".join(lines)
def start_backtest(notify):
    with LOCK:
        if STATE["running"]:return "בדיקת עבר כבר מתבצעת."
        STATE.update(running=True,error=False)
    def run():
        try:
            backtest.evaluate(BACKTEST_PATH)
            notify(backtest_report())
        except Exception:
            with LOCK:STATE["error"]=True
            try:notify("בדיקת העבר נכשלה או שליחת הדוח נכשלה. לא נוצרו תוצאות משוערות.")
            except Exception:pass
        finally:
            with LOCK:STATE["running"]=False
    threading.Thread(target=run,daemon=True).start()
    return "בדיקת עבר התחילה; הדוח יישלח לבעל הערוץ בפרטי."
