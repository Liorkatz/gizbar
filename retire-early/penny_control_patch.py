"""Apply penny feature to the known control layout without replacing unrelated code."""
import sys
from pathlib import Path

def patch(s):
    if "import penny_v1 as penny" in s:
        if not all(x in s for x in ('code=="penny"', 'penny.run(now,alert_calendar[day]', '("🔥 Penny Stocks","penny")')):
            raise RuntimeError("Incomplete previous integration")
        return s
    def replace(a,b):
        nonlocal s
        if s.count(a)!=1:raise RuntimeError("Unexpected control layout; deployment blocked: "+a[:60])
        s=s.replace(a,b)
    replace("import manual_v20 as manual","import manual_v20 as manual\nimport penny_v1 as penny")
    replace('[("🌐 פתח אתר וגרפים","web")]]','[("🌐 פתח אתר וגרפים","web"),("🔥 Penny Stocks","penny")]]')
    replace('        if code=="web":','''        if code=="penny":
            if STATE["paused"]:answer("המערכת בהשהיה.");return True
            answer()
            def penny_manual():
                try:
                    now=datetime.now(scanner.NY)
                    day=now.date().isoformat()
                    cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":day,"end":day})
                    session=next((x for x in cal if x["date"]==day),None)
                    result=penny.run(now,session,lambda text:group_send(text,web_markup()),manual=True)
                    if result:group_send(result,web_markup())
                except Exception:
                    logging.warning("Penny manual scan failed")
                    try:group_send("⚠️ סריקת Penny נכשלה; לא הופקו נתונים חלופיים.",web_markup())
                    except BotError:pass
            threading.Thread(target=penny_manual,daemon=True).start()
            return True
        if code=="web":''')
    replace('            alerts.news_alert(now,group_send)','''            alerts.news_alert(now,group_send)
            try:
                penny.run(now,alert_calendar[day],lambda text:group_send(text,web_markup()))
            except Exception:
                logging.warning("Penny automatic scan unavailable")
                try:alerts.fault("סריקת Penny",group_send)
                except Exception:pass''')
    replace('==17\n','==18\n')
    replace('PASS: full 17-button channel menu verified and pinned','PASS: full 18-button channel menu verified and pinned')
    # Keep existing message id and revision: edit the current pinned menu rather than creating duplicates.
    return s
if __name__=="__main__":
    p=Path(sys.argv[1]);s=patch(p.read_text());compile(s,str(p),"exec");p.write_text(s)
