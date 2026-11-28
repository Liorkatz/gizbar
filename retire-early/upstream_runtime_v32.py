"""Run reviewed, standard-library-only upstream modules on the Pi.
No credentials passed to upstream processes. No raw market or portfolio values logged.
"""
import argparse, json, math, os, subprocess, sys, time, tempfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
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

def fresh(s):
    try:return 0<=(date.today()-date.fromisoformat(s)).days<=5
    except (TypeError,ValueError):return False

def command(root,skill,script,args,timeout=45):
    p=root/"skills"/skill/"scripts"/script
    return subprocess.run([sys.executable,"-E","-s",str(p),*args],capture_output=True,text=True,timeout=timeout,env={"PATH":os.defpath,"LANG":"C.UTF-8"})

def chart_breadth(root):
    try:
        p=command(root,"breadth-chart-analyst","fetch_breadth_csv.py",["--json"])
        if p.returncode:return {"state":"source_unavailable"}
        d=json.loads(p.stdout)
        if not fresh(d.get("breadth_date")) or not fresh(d.get("uptrend_date")):return {"state":"stale_or_unverified"}
        keys=("breadth_200ma","breadth_8ma","uptrend_ratio")
        if any(not isinstance(d[k],(float,int)) or not math.isfinite(d[k]) for k in keys):return {"state":"invalid"}
        return {"state":"observed","date":d["breadth_date"],"uptrend_date":d["uptrend_date"],"metrics":{k:d[k] for k in keys},"trend":d.get("breadth_trend"),"dead_cross":d.get("dead_cross")}
    except (OSError,ValueError,TypeError,KeyError,subprocess.TimeoutExpired):return {"state":"source_unavailable"}

def composite(root,skill,script):
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p=command(root,skill,script,["--output-dir",tmp],50)
            if p.returncode:return {"state":"dependency_or_source_unavailable"}
            files=list(Path(tmp).glob("market_breadth_20*.json" if skill=="market-breadth-analyzer" else "uptrend_analysis_20*.json"))
            if len(files)!=1:return {"state":"invalid"}
            d=json.loads(files[0].read_text());m=d["metadata"];c=d["composite"];cov=d["evaluation_coverage"]
            stamp=m.get("latest_data_date") or m.get("data_freshness",{}).get("latest_date")
            score=c["composite_score"]
            if not fresh(stamp):return {"state":"stale_or_unverified","date":stamp}
            if not isinstance(score,(int,float)) or not math.isfinite(score) or not 0<=score<=100:return {"state":"invalid"}
            if not isinstance(cov["evaluated"],int) or cov["evaluated"]<=0 or cov["evaluated"]>cov["universe_size"]:return {"state":"coverage_failed"}
            return {"state":"observed" if cov["verdict"]=="complete" else "partial_coverage","date":stamp,"score":score,"zone":c["zone"],"evaluated":cov["evaluated"],"universe":cov["universe_size"],"coverage":cov["verdict"]}
    except (OSError,ValueError,TypeError,KeyError,subprocess.TimeoutExpired):return {"state":"dependency_or_source_unavailable"}

def finviz(root):
    try:
        p=command(root,"finviz-screener","open_finviz_screener.py",["--filters","sh_price_o10","--url-only"],10)
        url=p.stdout.strip().removeprefix("[Public] ")
        u=urlsplit(url)
        if p.returncode or u.scheme!="https" or u.hostname!="finviz.com" or u.path!="/screener.ashx":return {"state":"unavailable"}
        return {"state":"manual_link","url":url,"note":"public browser screener; not an automated data feed"}
    except (OSError,ValueError,subprocess.TimeoutExpired):return {"state":"unavailable"}

def run(root,data):
    sha=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    if sha!=PIN:raise RuntimeError("upstream pin mismatch")
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs={"sector":pool.submit(sector,root),"quality":pool.submit(quality,root,data),"breadth_chart":pool.submit(chart_breadth,root),"breadth":pool.submit(composite,root,"market-breadth-analyzer","market_breadth_analyzer.py"),"uptrend":pool.submit(composite,root,"uptrend-analyzer","uptrend_analyzer.py"),"finviz":pool.submit(finviz,root)}
        d={"schema":1,"created":time.time(),**{k:v.result() for k,v in jobs.items()}}
    for k in ("breadth_chart","breadth","uptrend","finviz"):print(k.upper()+"_RUNTIME: "+d[k]["state"])
    tmp=data/"upstream-runtime-v32.tmp";tmp.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False));os.chmod(tmp,0o600);tmp.replace(data/"upstream-runtime-v32.json")
    print("SECTOR_RUNTIME: "+d["sector"]["state"])
    print("QUALITY_RUNTIME: "+d["quality"]["state"])
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--root",type=Path,required=True);a.add_argument("--data",type=Path,required=True);x=a.parse_args();run(x.root,x.data)
