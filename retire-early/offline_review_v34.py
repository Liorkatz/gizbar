"""Offline, read-only paper journal adapters. No credentials, network or order actions.
Only recorded facts are handed to pinned upstream reviewers.
"""
import argparse, json, math, os, sqlite3, subprocess, sys, tempfile
from datetime import date, timedelta
from pathlib import Path

PIN="58108806bb46b39cc6ea1995d975bc97681eaa2f"
def finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)

def journal(path):
    if not path.is_file():return {"state":"missing_database","trades":[],"invalid":0}
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5) as db:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        rows=db.execute("""SELECT p.id,p.symbol,p.day,p.qty,p.price,p.pnl,p.approved,p.open_at,
            s.entry_day,s.qty AS entry_qty,s.price AS entry_price,s.closed,s.symbol AS entry_symbol
            FROM proposals p LEFT JOIN positions s ON p.position_id=s.id
            WHERE p.side='sell' AND p.state='filled' ORDER BY p.day,p.id""").fetchall()
    result=[];invalid=0
    for r in rows:
        try:
            valid=all(finite(r[k]) and r[k]>0 for k in ("qty","price","entry_qty","entry_price"))
            valid=valid and finite(r["pnl"]) and r["closed"]==1 and r["symbol"]==r["entry_symbol"]
            valid=valid and abs(r["qty"]-r["entry_qty"])<1e-6
            valid=valid and math.isclose(r["pnl"],r["qty"]*(r["price"]-r["entry_price"]),abs_tol=.01)
            hold=(date.fromisoformat(r["day"])-date.fromisoformat(r["entry_day"])).days
            if not valid or hold<0:raise ValueError()
            result.append({"id":r["id"],"symbol":r["symbol"],"day":r["day"],"entry_day":r["entry_day"],
                           "qty":r["qty"],"entry_price":r["entry_price"],"exit_price":r["price"],
                           "pnl":r["pnl"],"holding_days":hold,
                           "approval_before_open":None if r["approved"] is None else finite(r["approved"]) and finite(r["open_at"]) and r["approved"]<r["open_at"]})
        except (ValueError,TypeError,KeyError):invalid+=1
    return {"state":"partial" if invalid else ("observed" if result else "no_closed_trades"),"trades":result,"invalid":invalid}

def thesis(t):
    return {"entry":{"actual_date":t["entry_day"],"actual_price":t["entry_price"]},
            "exit":{"actual_date":t["day"],"actual_price":t["exit_price"]},
            "position":{"shares":t["qty"]},
            "outcome":{"pnl_dollars":t["pnl"],"holding_days":t["holding_days"]}}
    # Historical Stop Loss and MFE/MAE are not recorded: deliberately omitted.

def realized_risk(trades):
    peak=equity=1000.;drawdown=0.;streak=worst=0
    daily={}
    for t in trades:daily[t["day"]]=daily.get(t["day"],0)+t["pnl"]
    for day,pnl in sorted(daily.items()):
        equity+=pnl;peak=max(peak,equity);drawdown=max(drawdown,(peak-equity)/peak)
    for t in trades:
        streak=streak+1 if t["pnl"]<0 else 0;worst=max(streak,worst)
    return {"state":"observed" if trades else "no_closed_trades","closed":len(trades),
            "realized_pnl":round(equity-1000,2),"realized_max_drawdown":drawdown if trades else None,
            "worst_loss_streak":worst if trades else None,"current_loss_streak":streak if trades else None,
            "approval_unknown":sum(t["approval_before_open"] is None for t in trades),
            "late_approval":sum(t["approval_before_open"] is False for t in trades),
            "scope":"paper ledger, starting capital USD 1000; daily realized equity only, not mark-to-market or original circuit breaker"}

def invoke(script,fn,payload):
    # Only reviewed pure functions receive JSON via stdin, never local database paths or credentials.
    code="import json,runpy,sys; m=runpy.run_path(sys.argv[1]); f=m[sys.argv[2]]; a=json.load(sys.stdin); print(json.dumps(f(*a),allow_nan=False))"
    try:
        p=subprocess.run([sys.executable,"-I","-c",code,str(script),fn],
            input=json.dumps(payload,allow_nan=False),text=True,capture_output=True,timeout=20,
            env={"PATH":os.defpath,"LANG":"C.UTF-8"})
        if p.returncode:return None
        return json.loads(p.stdout)
    except (OSError,ValueError,subprocess.TimeoutExpired):return None

def digest(root,trades,today):
    if not trades:return {"state":"no_closed_trades"}
    script=root/"skills/weekly-performance-digest/scripts/generate_weekly_digest.py"
    week=today-timedelta(days=today.weekday());month=today.replace(day=1)
    out={}
    for key,begin in (("week",week),("month",month)):
        ts=[thesis(t) for t in trades if begin.isoformat()<=t["day"]<=today.isoformat()]
        if not ts:out[key]={"state":"no_closed_trades","start":begin.isoformat(),"end":today.isoformat()};continue
        d=invoke(script,"calculate_metrics",[ts])
        if not isinstance(d,dict):return {"state":"dependency_or_source_unavailable"}
        if d.get("summary",{}).get("total_trades")!=len(ts) or not math.isclose(d["summary"]["total_realized_pnl"],sum(t["outcome"]["pnl_dollars"] for t in ts),abs_tol=.01):return {"state":"invalid"}
        # Upstream sums per-trade percentages; no portfolio return is supplied.
        d["summary"].pop("total_realized_pnl_pct",None)
        out[key]={"state":"observed","start":begin.isoformat(),"end":today.isoformat(),**d}
    return {"state":"calculated","periods":out,"scope":"original calculate_metrics over verified simulated closed trades only"}

def coach(root,trades):
    if not trades:return {"state":"no_closed_trades"}
    script=root/"skills/trade-performance-coach/scripts/review_trade_performance.py"
    t=trades[-1];outcome="win" if t["pnl"]>0 else ("loss" if t["pnl"]<0 else "breakeven")
    record={"review_id":"paper-"+str(t["id"]),"review_type":"single_trade","outcome":outcome,
            "planned":{},"actual":{}}
    d=invoke(script,"build_review",[record,["verified local paper ledger"]])
    if not isinstance(d,dict) or d.get("schema_version")!=1:return {"state":"dependency_or_source_unavailable"}
    # No actual stop, thesis, risk plan or behavioral notes recorded. Do not publish diagnoses.
    return {"state":"insufficient_process_evidence","closed_trade_id":t["id"],"outcome":outcome,
            "missing":["pre-entry thesis","setup confirmation","recorded stop","risk plan","journal reflection"],
            "source_review_executed":True,"note":"No behavioral conclusion or operating rule accepted from incomplete evidence."}

def fluency(root,data):
    path=data/"stockbee.sqlite3"
    if not path.is_file():return {"state":"missing_database"}
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        rows=db.execute("SELECT session,symbol,payload FROM screenings WHERE version=? ORDER BY session DESC,symbol LIMIT 3000",("stockbee-a233e79-alpaca-calendar-v1",)).fetchall()
    candidates=[];invalid=0
    for session,symbol,payload in rows:
        try:
            x=json.loads(payload)
            if x.get("local_action")!="MANUAL_REVIEW_ONLY":continue
            if x.get("symbol")!=symbol or (x.get("date") or x.get("setup_date"))!=session:raise ValueError()
            date.fromisoformat(session)
            e=x.get("entry_reference");s=x.get("stop_reference")
            if not finite(e) or not finite(s) or not 0<s<e:raise ValueError()
            if not 0<(e-s)/e<=.04:raise ValueError()
            candidates.append(x)
        except (ValueError,TypeError,AttributeError):invalid+=1
    if not candidates:return {"state":"no_verified_setups","rows_read":len(rows),"invalid":invalid}
    script=root/"skills/stockbee-setup-fluency-trainer/scripts/build_model_book.py"
    d=invoke(script,"make_studyable_records",[candidates])
    if not isinstance(d,list) or len(d)!=2:return {"state":"dependency_or_source_unavailable"}
    records,stats=d
    if len(records)!=stats.get("studyable"):return {"state":"invalid"}
    ids={r["record_id"] for r in records}
    return {"state":"ingest_only","rows_read":len(rows),"studyable":len(ids),"invalid":invalid,"pending":len(ids),
            "scope":"original setup tagging on verified stored watchlist candidates; no forward outcome claimed, no actual fill or success rate inferred"}

def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"virtual.sqlite3"
        assert journal(path)["state"]=="missing_database"
        with sqlite3.connect(path) as db:
            db.executescript("""CREATE TABLE proposals(id,symbol,day,qty,price,pnl,approved,open_at,position_id,side,state);
            CREATE TABLE positions(id,entry_day,qty,price,closed,symbol);
            INSERT INTO positions VALUES(1,'2026-11-25',2,100,1,'TEST');
            INSERT INTO proposals VALUES(1,'TEST','2026-11-26',2,95,-10,1,2,1,'sell','filled');""")
        j=journal(path);assert j["state"]=="observed" and len(j["trades"])==1
        risk=realized_risk(j["trades"]);assert risk["realized_pnl"]==-10 and abs(risk["realized_max_drawdown"]-.01)<1e-9
        assert "stop_loss" not in thesis(j["trades"][0])["exit"]
        with sqlite3.connect(path) as db:db.execute("UPDATE proposals SET pnl=999")
        assert journal(path)["invalid"]==1
    print("PASS: missing DB, validated fills, realized drawdown and rejection of inconsistent evidence")

def main(root,data):
    if subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()!=PIN:raise RuntimeError("pin")
    j=journal(data/"virtual.sqlite3");t=j.pop("trades")
    d={"schema":1,"date":date.today().isoformat(),"ledger":j,"risk":realized_risk(t),
       "digest":digest(root,t,date.today()),"coach":coach(root,t),"fluency":fluency(root,data)}
    if j["state"]=="partial":d["risk"]["state"]="partial_ledger"
    out=data/"offline-review-v34.json";tmp=out.with_suffix(".tmp")
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w") as f:json.dump(d,f,allow_nan=False)
    os.chmod(tmp,0o600);tmp.replace(out)
    print("PASS: offline paper review generated; no private values logged")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true");p.add_argument("--root",type=Path);p.add_argument("--data",type=Path);a=p.parse_args()
    if a.selftest:selftest()
    elif a.root and a.data:main(a.root,a.data)
    else:p.error("provide --root and --data")
