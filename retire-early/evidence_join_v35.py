"""Join already-generated research evidence. No network, credentials, subprocesses or orders.
All output is contextual, never a new buy signal or calibrated probability.
"""
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

NY=ZoneInfo("America/New_York")
def number(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def age(now,stamp,seconds):
    return number(stamp) and 0<=now-stamp<=seconds
def mapping(x):
    return x if isinstance(x,dict) else {}
def records(x):
    return x if isinstance(x,list) else []
def market_day(now,stamp,limit=5):
    try:return 0<=(datetime.fromtimestamp(now,NY).date()-date.fromisoformat(stamp)).days<=limit
    except (TypeError,ValueError,OverflowError):return False

def valid_plan(p,session):
    p=mapping(p)
    if p.get("session")!=session or p.get("state")!="hypothetical":return False
    e,s,t,r=(p.get(k) for k in ("entry","stop","target","risk_usd"))
    return all(number(v) for v in (e,s,t,r)) and 0<s<e<t and 0<(e-s)/e<=.04+1e-9 and (t-e)/(e-s)>=1.99 and 0<=r<=10.01

def join(d,now):
    daily=mapping(d.get("daily"));manual=mapping(d.get("manual"));latest=mapping(manual.get("latest"))
    a=mapping(d.get("advanced"));u=mapping(d.get("upstream_runtime"))
    current_manual=latest.get("status")=="complete" and age(now,latest.get("created"),7200) and market_day(now,latest.get("session"),5)
    n,m=latest.get("coverage"),latest.get("universe")
    current_manual=current_manual and number(n) and number(m) and 0<m and .8*m<=n<=m
    a_fresh=age(now,a.get("created"),7200) and a.get("market_state")=="completed_session" and market_day(now,a.get("session"))
    u_fresh=age(now,u.get("created"),7200)
    context=[]
    for k in ("breadth","uptrend"):
        x=mapping(u.get(k))
        ok=u_fresh and x.get("state")=="observed" and market_day(now,x.get("date")) and number(x.get("score")) and 0<=x["score"]<=100
        context.append({"engine":k,"state":"available" if ok else "missing_or_stale","score":x.get("score") if ok else None,"date":x.get("date") if ok else None})
    # These sources overlap: no averaging, no independent-confirmation claim.
    context_ok=all(x["state"]=="available" for x in context)
    items={}
    for row in records(manual.get("items"))[:5]:
        if not isinstance(row,dict):continue
        s=row.get("symbol")
        if isinstance(s,str) and s not in ("SPY","QQQ") and s:items[s]={"symbol":s,"screen":"manual","screen_session":latest.get("session"),"screen_fresh":bool(current_manual),"news_context":row.get("context")}
    automatic=mapping(d.get("automatic"));cycle=mapping(automatic.get("cycle"))
    for row in records(automatic.get("items"))[:5]:
        if not isinstance(row,dict):continue
        s=row.get("symbol")
        if not isinstance(s,str) or not s or s in ("SPY","QQQ") or s in items:continue
        # Original cycle stores counts but not denominator or per-symbol evidence.
        # Never reinterpret a historical alert as a fully verified candidate.
        recent=age(now,row.get("created"),7200) and age(now,cycle.get("ts"),7200) and market_day(now,automatic.get("session"),0) and cycle.get("day")==automatic.get("session") and cycle.get("state")=="complete"
        items[s]={"symbol":s,"screen":"automatic_alert","screen_session":automatic.get("session"),"screen_fresh":False,"alert_recent":bool(recent),"news_context":row.get("reason")}
    for row in records(daily.get("items"))[:5]:
        if not isinstance(row,dict):continue
        s=row.get("symbol")
        if isinstance(s,str) and s and s not in ("SPY","QQQ") and s not in items:
            items[s]={"symbol":s,"screen":"daily_rank_only","screen_session":daily.get("session"),"screen_fresh":False,"score":row.get("score")}
    out=[]
    for s,x in items.items():
        plan=mapping(mapping(a.get("plans")).get(s));f=mapping(mapping(a.get("fundamentals")).get(s))
        # A daily ATR plan can be shown only with a completed-session screen of the same date.
        same_session=x["screen"]=="manual" and x["screen_fresh"] and x["screen_session"]==a.get("session") and latest.get("mode")=="completed"
        plan_ok=a_fresh and same_session and valid_plan(plan,a.get("session"))
        filing=f.get("state")=="annual_filing" and f.get("stale") is False and age(now,a.get("created"),7200)
        metrics=[f.get(k) for k in ("revenue_growth","net_margin","free_cash_flow")]
        fundamental="annual_facts" if filing and all(number(v) for v in metrics) else "partial_annual_facts" if filing else "unavailable"
        news=[e for e in records(a.get("news_reactions")) if isinstance(e,dict) and e.get("symbol")==s and e.get("state")=="observed" and market_day(now,e.get("session")) and number(e.get("excess1"))] if a_fresh else []
        news.sort(key=lambda e:e["session"],reverse=True)
        blockers=[]
        if x["screen"]=="automatic_alert":blockers.append("automatic_alert_coverage_unverified")
        elif not x["screen_fresh"]:blockers.append("screen_not_current_or_rank_only")
        if not context_ok:blockers.append("market_context_missing")
        if not plan_ok:blockers.append("same_session_plan_unavailable")
        if fundamental!="annual_facts":blockers.append("fundamentals_incomplete")
        # A news check is not a validated sentiment assessment or a causal conclusion.
        blockers.append("news_direction_unverified")
        out.append({**x,"state":"research_only","blockers":blockers,"fundamental":fundamental,
                    "plan":{k:plan[k] for k in ("entry","stop","target","risk_usd")} if plan_ok else None,
                    "news_reaction":{"session":news[0]["session"],"excess1":news[0]["excess1"]} if news else None})
    return {"schema":1,"created":now,"market_context":context,"items":out,"manual_coverage_verified":bool(current_manual),"note":"Existing screens joined by ticker, time and session. No buy signal, probability, sentiment or order. Breadth and uptrend overlap."}

def group_summary(report,now):
    """Research-only text for a Telegram group; caller must verify destination and membership.
    No key, portfolio, position quantities, private identifiers, or raw news headlines.
    """
    j=mapping(report.get("evidence_join"))
    if j.get("schema")!=1 or not age(now,j.get("created"),7200):
        return "דוח משולב אינו עדכני. אין מועמדות מאומתות."
    labels={"screen_not_current_or_rank_only":"סינון לא עדכני או דירוג בלבד",
        "automatic_alert_coverage_unverified":"כיסוי התראה לא אומת",
        "market_context_missing":"חסר הקשר שוק",
        "same_session_plan_unavailable":"חסר תרחיש לאותו יום",
        "fundamentals_incomplete":"דוחות כספיים חלקיים",
        "news_direction_unverified":"השפעת חדשות לא אומתה"}
    lines=["מחקר משולב — מסחר מדומה בלבד"]
    for row in records(j.get("market_context")):
        if isinstance(row,dict) and row.get("engine") in ("breadth","uptrend"):
            lines.append(row["engine"]+": "+(str(round(row["score"],1))+"/100" if row.get("state")=="available" and number(row.get("score")) else "לא זמין"))
    items=records(j.get("items"))
    if not items:lines.append("אין מועמדות במחקר השמור.")
    for row in items[:5]:
        if not isinstance(row,dict):continue
        symbol=row.get("symbol")
        if not isinstance(symbol,str) or not 1<=len(symbol)<=10 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-" for c in symbol):continue
        lines.append(symbol+" — מחקר בלבד")
        blockers=[labels[b] for b in records(row.get("blockers")) if isinstance(b,str) and b in labels]
        if blockers:lines.append("חסר: "+"; ".join(blockers))
    lines.append("מחירי תרחיש ונתונים מפורטים בדוח המוצפן באתר. אין פקודות מסחר.")
    return "\n".join(lines)

def selftest():
    now=datetime(2026,11,28,18,tzinfo=NY).timestamp();session="2026-11-27"
    d={"manual":{"latest":{"status":"complete","mode":"completed","created":now-60,"session":session,"coverage":80,"universe":100},"items":[{"symbol":"TEST","context":"news checked"}]},"daily":{"session":session,"items":[{"symbol":"OTHER","score":99}]},"advanced":{"created":now-60,"market_state":"completed_session","session":session,"plans":{"TEST":{"state":"hypothetical","session":session,"entry":100,"stop":97,"target":106,"risk_usd":5}}},"upstream_runtime":{"created":now-60,"breadth":{"state":"observed","date":session,"score":70},"uptrend":{"state":"observed","date":session,"score":60}}}
    x=join(d,now);assert x["manual_coverage_verified"] and x["items"][0]["plan"]["entry"]==100
    assert x["items"][1]["screen"]=="daily_rank_only" and "screen_not_current_or_rank_only" in x["items"][1]["blockers"]
    assert all(x["state"]=="research_only" for x in x["items"])
    d["manual"]["latest"]["mode"]="regular";assert join(d,now)["items"][0]["plan"] is None
    assert not join(d,now+7201)["manual_coverage_verified"]
    d["manual"]["latest"]["coverage"]=79;assert not join(d,now)["manual_coverage_verified"]
    assert not valid_plan({"state":"hypothetical","session":session,"entry":100,"stop":90,"target":120,"risk_usd":5},session)
    assert join({},now)["items"]==[]
    assert "TEST" in group_summary({"evidence_join":x},now)
    assert "TEST" not in group_summary({"evidence_join":x},now+7201)
    assert "לא אומתה" in group_summary({"evidence_join":x},now)
    y=join({"automatic":{"session":session,"cycle":{"day":session,"state":"complete","ts":now-5},"items":[{"symbol":"AUTO","created":now-5}]}},now)["items"][0]
    assert y["screen"]=="automatic_alert" and not y["screen_fresh"] and "automatic_alert_coverage_unverified" in y["blockers"] and y["plan"] is None
    print("PASS: evidence join rejects stale, incomplete, mismatched-session and excessive-risk inputs")
if __name__=="__main__":selftest()
