"""Run reviewed, standard-library-only upstream modules on the Pi.
No credentials passed to upstream processes. No raw market or portfolio values logged.
"""
import argparse, json, math, os, subprocess, sys, time
from datetime import date
from pathlib import Path
import github_dashboard as dashboard
PIN="58108806bb46b39cc6ea1995d975bc97681eaa2f"

def sector(root):
    script=root/"skills/sector-analyst/scripts/analyze_sector_rotation.py"
    try:
        p=subprocess.run([sys.executable,"-I",str(script),"--json","--timeout","12"],capture_output=True,text=True,timeout=35,env={"PATH":os.defpath,"LANG":"C.UTF-8"})
        if p.returncode:return {"state":"source_unavailable"}
        d=json.loads(p.stdout);f=d["meta"]["freshness"];ranking=d["ranking"]
        if not f or not 0<=(date.today()-date.fromisoformat(f["date"])).days<=5:return {"state":"stale_or_unverified","date":f.get("date") if f else None}
        if len(ranking)!=11 or len({x["sector"] for x in ranking})!=11 or any(not isinstance(x["ratio"],(int,float)) or not math.isfinite(x["ratio"]) or not 0<=x["ratio"]<=1 for x in ranking):return {"state":"coverage_failed"}
        return {"state":"observed","date":f["date"],"regime":d["groups"]["regime"],"score":d["groups"]["score"],"ranking":[{"sector":x["sector"],"ratio":x["ratio"],"trend":x["trend"]} for x in ranking],"source":"Pinned upstream sector-analyst; freshness from related uptrend series, not an independently dated sector snapshot"}
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired):return {"state":"source_unavailable"}

def quality(root,data):
    script=root/"skills/data-quality-checker/scripts/check_data_quality.py"
    # Run the reviewed pure function on the generated report, never on secrets or arbitrary files.
    code="import runpy,sys,json; m=runpy.run_path(sys.argv[1]); f=m['run_checks'](sys.stdin.read()); print(json.dumps({k:sum(x.severity==k for x in f) for k in ('ERROR','WARNING','INFO')}))"
    try:
        p=subprocess.run([sys.executable,"-I","-c",code,str(script)],input=dashboard.summary_markdown(dashboard.snapshot(data)),capture_output=True,text=True,timeout=20,env={"PATH":os.defpath,"LANG":"C.UTF-8"})
        if p.returncode:return {"state":"unavailable"}
        d=json.loads(p.stdout)
        return {"state":"checked","findings":d,"scope":"format and notation of generated summary only; not a market data accuracy certification"}
    except (OSError,ValueError,subprocess.TimeoutExpired):return {"state":"unavailable"}

def run(root,data):
    sha=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    if sha!=PIN:raise RuntimeError("upstream pin mismatch")
    d={"schema":1,"created":time.time(),"sector":sector(root),"quality":quality(root,data)}
    tmp=data/"upstream-runtime-v32.tmp";tmp.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False));os.chmod(tmp,0o600);tmp.replace(data/"upstream-runtime-v32.json")
    print("SECTOR_RUNTIME: "+d["sector"]["state"])
    print("QUALITY_RUNTIME: "+d["quality"]["state"])
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--root",type=Path,required=True);a.add_argument("--data",type=Path,required=True);x=a.parse_args();run(x.root,x.data)
