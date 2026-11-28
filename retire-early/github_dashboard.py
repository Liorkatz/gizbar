"""Build a private read-only HTML report, never commit trading data."""
import argparse, json, sqlite3, time, tempfile
from pathlib import Path
from urllib.parse import quote
from evidence_join_v35 import join, group_summary, selftest as evidence_selftest

def read(path, fn, default):
    if not path.is_file():
        return default
    try:
        with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=5) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            return fn(db)
    except sqlite3.Error:
        return {**default, "error":"unavailable"} if isinstance(default,dict) else default

def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql,args)]
def exists(db,name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())
def daily(db):
    if not exists(db,"scans"):return {"session":None,"items":[]}
    r=db.execute("SELECT session,version FROM scans ORDER BY session DESC,version DESC LIMIT 1").fetchone()
    return {"session":r[0],"version":r[1],"items":rows(db,"SELECT symbol,score FROM scans WHERE session=? AND version=? ORDER BY score DESC,symbol LIMIT 5",tuple(r))} if r else {"session":None,"items":[]}
def manual(db):
    if not exists(db,"manual_runs") or not exists(db,"manual_items"):return {"latest":None,"items":[]}
    r=db.execute("SELECT id,created,mode,session,coverage,universe,matched,status FROM manual_runs ORDER BY id DESC LIMIT 1").fetchone()
    return {"latest":dict(r),"items":rows(db,"SELECT rank,symbol,context FROM manual_items WHERE run_id=? ORDER BY rank LIMIT 5",(r["id"],))} if r else {"latest":None,"items":[]}
def cycles(db):
    return rows(db,"SELECT ts,day,state,coverage,candidates FROM cycles ORDER BY ts DESC LIMIT 20") if exists(db,"cycles") else []
def automatic(db):
    if not exists(db,"signals") or not exists(db,"cycles"):return {"session":None,"items":[],"cycle":None}
    day=db.execute("SELECT MAX(day) FROM cycles WHERE state='complete'").fetchone()[0]
    if not day:return {"session":None,"items":[],"cycle":None}
    cyc=db.execute("SELECT ts,day,state,coverage,candidates FROM cycles WHERE day=? AND state='complete' ORDER BY ts DESC LIMIT 1",(day,)).fetchone()
    return {"session":day,"cycle":dict(cyc),"items":rows(db,"SELECT symbol,created,reason FROM signals WHERE day=? ORDER BY created DESC,symbol LIMIT 5",(day,))}
def portfolio(db):
    if not exists(db,"proposals") or not exists(db,"positions"):return {"summary":None,"positions":[]}
    r=db.execute("SELECT COUNT(*) n,COALESCE(SUM(pnl),0) pnl,COALESCE(SUM(pnl>0),0) wins,COALESCE(SUM(pnl<0),0) losses FROM proposals WHERE state='filled' AND side='sell'").fetchone()
    return {"summary":dict(r),"positions":rows(db,"SELECT symbol,entry_day,qty,price FROM positions WHERE closed=0 ORDER BY id LIMIT 100")}
def snapshot(data):
    try:
        advanced=json.loads((data/"advanced-v31.json").read_text())
        if advanced.get("schema")!=1:advanced=None
    except (OSError,ValueError,AttributeError):advanced=None
    try:
        upstream=json.loads((data/"upstream-runtime-v32.json").read_text())
        if upstream.get("schema")!=1:upstream=None
    except (OSError,ValueError,AttributeError):upstream=None
    try:
        free=json.loads((data/"free-runtime-v33.json").read_text())
        if free.get("schema")!=1:free=None
    except (OSError,ValueError,AttributeError):free=None
    report={"free_runtime":free,"upstream_runtime":upstream,"advanced":advanced,"schema":1,"created":time.time(),"daily":read(data/"research.sqlite3",daily,{"session":None,"items":[]}),"manual":read(data/"alerts-v19.sqlite3",manual,{"latest":None,"items":[]}),"cycles":read(data/"alerts-v19.sqlite3",cycles,[]),"automatic":read(data/"alerts-v19.sqlite3",automatic,{"session":None,"items":[],"cycle":None}),"portfolio":read(data/"virtual.sqlite3",portfolio,{"summary":None,"positions":[]})}
    report["evidence_join"]=join(report,report["created"])
    report["group_research_summary"]=group_summary(report,report["created"])
    return report
def build(data,template,out):
    out.mkdir(parents=True,exist_ok=True)
    d=snapshot(data)
    raw=json.dumps(d,ensure_ascii=False,allow_nan=False)
    (out/"snapshot.json").write_text(raw,encoding="utf-8")
    safe=raw.replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    marker='<script type="application/json" id="snapshot">null</script>'
    html=template.read_text(encoding="utf-8")
    assert html.count(marker)==1
    (out/"index.html").write_text(html.replace(marker,marker.replace(">null<",">"+safe+"<")),encoding="utf-8")
    (out/"summary.md").write_text(summary_markdown(d),encoding="utf-8")
    return d
def summary_markdown(d):
    def cell(x):
        if x is None:return "—"
        return str(x).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;").replace("|","&#124;").replace("[","&#91;").replace("]","&#93;").replace(chr(10)," ").replace(chr(13)," ").replace(chr(96),"&#96;")
    def table(headers,items):
        return "\n".join(["| "+" | ".join(headers)+" |","| "+" | ".join("---" for _ in headers)+" |"]+["| "+" | ".join(cell(v) for v in row)+" |" for row in items]) if items else "אין רשומות זמינות."
    from datetime import datetime, timezone
    stamp=datetime.fromtimestamp(d["created"],timezone.utc).isoformat(timespec="seconds")
    lines=["## תמונת מצב פרטית", "נוצר: "+stamp+" | מסחר אמיתי כבוי. הנתונים אינם פיד חי.","### מחקר יומי", "יום מסחר: "+cell(d["daily"].get("session")),table(["מניה","ציון מחקר"],[(x["symbol"],x["score"]) for x in d["daily"]["items"]]),"### סריקה לפי דרישה"]
    latest=d["manual"]["latest"]
    if latest: lines.append("כיסוי: "+cell(latest["coverage"])+"/"+cell(latest["universe"])+" | יום: "+cell(latest["session"]))
    lines.append(table(["דירוג","מניה"],[(x["rank"],x["symbol"]) for x in d["manual"]["items"]]))
    lines.extend(["### תיק מדומה",table(["מניה","כמות","מחיר כניסה"],[(x["symbol"],x["qty"],x["price"]) for x in d["portfolio"]["positions"]])])
    p=d["portfolio"]["summary"]
    if p: lines.append("רווח/הפסד ממומש מדומה ($): "+cell(p["pnl"]))
    return "\n\n".join(lines)+"\n"
def selftest():
    evidence_selftest()
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)
        assert snapshot(p)["manual"]["latest"] is None
        with sqlite3.connect(p/"alerts-v19.sqlite3") as db:
            db.executescript("CREATE TABLE manual_runs(id,created,mode,session,coverage,universe,matched,status);CREATE TABLE manual_items(run_id,rank,symbol,context);INSERT INTO manual_runs VALUES(1,10,'regular','2026-01-01',10,20,1,'complete');INSERT INTO manual_items VALUES(1,1,'TEST','</script>');")
        (p/"template").write_text('<script type="application/json" id="snapshot">null</script>')
        d=build(p,p/"template",p/"out")
        assert d["manual"]["items"][0]["symbol"]=="TEST"
        assert (p/"out/index.html").read_text().count("</script>")==1
        assert json.loads((p/"out/snapshot.json").read_text())["schema"]==1
        print("PASS: missing tables, read-only snapshot and safe HTML embedding")
if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("--selftest",action="store_true")
    a.add_argument("--data",type=Path)
    a.add_argument("--template",type=Path)
    a.add_argument("--out",type=Path)
    args=a.parse_args()
    if args.selftest:selftest()
    else:
        assert args.data and args.template and args.out
        d=build(args.data,args.template,args.out)
        assert d["schema"]==1
        print("PASS: private report generated")
