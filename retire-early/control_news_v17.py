"""Private Telegram control plane for Retire Early. No trading or redistribution."""
import json, os, sqlite3, time, threading, logging
from pathlib import Path
from urllib.request import Request, build_opener
from urllib.error import HTTPError
from datetime import datetime
import scanner
import forward
import virtual_v17 as virtual
import news_v17 as news
from news_v17 import CONFIG

CHANNEL = -1005976259967
DB = Path(os.environ.get("RETIRE_DB","/data/research.sqlite3"))
TOKEN = os.environ.get("BOT_TOKEN","")
LOCK = threading.Lock()
STATE = {"paused": False, "running": False, "last_try": 0, "result": "טרם נבדק"}
logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
class BotError(Exception): pass

def api(method, payload):
    req=Request("https://api.telegram.org/bot"+TOKEN+"/"+method,
                data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"},method="POST")
    try:
        with build_opener(scanner.NoRedirect()).open(req,timeout=40) as response:
            out=json.load(response)
    except HTTPError as e: raise BotError(f"{method} HTTP {e.code}") from None
    except Exception: raise BotError(f"{method} failed") from None
    if not out.get("ok"): raise BotError(f"{method} rejected")
    return out["result"]

def role(uid):
    try: status=api("getChatMember",{"chat_id":CHANNEL,"user_id":uid})
    except BotError: return None
    if status.get("status")=="creator": return "owner"
    if status.get("status") in ("member","administrator") or (status.get("status")=="restricted" and status.get("is_member")):
        return "member"
    return None

def menu(owner=False):
    rows=[[{"text":"📋 מצב מערכת","callback_data":"status"},{"text":"🔄 בקש סריקה","callback_data":"scan"}],
          [{"text":"📚 הסבר על המנוע","callback_data":"help"},{"text":"🧰 כלי ניתוח","callback_data":"skills"}],
          [{"text":"📣 פתח ערוץ","url":"https://t.me/+-6kS8G4qhJpiYzA8"},{"text":"☰ תפריט","callback_data":"menu"}]]
    if owner:
        rows.append([{"text":"⏸ השהה","callback_data":"pause"},{"text":"▶️ המשך","callback_data":"resume"}])
        rows.append([{"text":"🔬 תוצאות בדיקה אישיות","callback_data":"research"}])
        rows.append([{"text":"🏦 תיק וירטואלי","callback_data":"portfolio"},{"text":"📋 יומן","callback_data":"journal"}])
        rows.append([{"text":"📉 מבחן צל","callback_data":"forward"},{"text":"🎯 הצעות לאישור","callback_data":"proposals"}])
    return {"inline_keyboard":rows}

def persistent_menu(uid):
    api("sendMessage",{"chat_id":uid,"text":"☰ כפתור התפריט הקבוע מופיע ליד שדה ההקלדה. לחץ עליו בכל עת.","reply_markup":{"keyboard":[[{"text":"☰ תפריט ראשי"}]],"resize_keyboard":True,"is_persistent":True,"one_time_keyboard":False}})
    api("setChatMenuButton",{"chat_id":uid,"menu_button":{"type":"commands"}})

def send(uid,text,owner=False):
    api("sendMessage",{"chat_id":uid,"text":text,"reply_markup":menu(owner)})

def get_status():
    with LOCK:
        state=dict(STATE)
    return "🏝️ Retire Early V1.7\n"+("⏸ בהשהיה" if state["paused"] else "🟢 זמין")+"\n"+("סריקה מתבצעת" if state["running"] else "אין סריקה כרגע")+"\n"+state["result"]+"\nמסחר אמיתי ופרסום איתותים כבויים."

def research():
    if not DB.exists(): return "אין תוצאות שמורות."
    with sqlite3.connect(DB) as db:
        row=db.execute("SELECT MAX(session) FROM scans").fetchone()
        if not row or not row[0]: return "אין תוצאות."
        data=db.execute("SELECT symbol, score FROM scans WHERE session=? AND version=? ORDER BY score DESC,symbol LIMIT 5",(row[0],scanner.VERSION)).fetchall()
    return "🔬 מחקר אישי בלבד\nיום מסחר: "+row[0]+"\n"+"\n".join(f"{s}: {v}/100" for s,v in data)+"\nציון טכני ניסיוני; לא המלצת קנייה."

def worker():
    try:
        date,results=scanner.scan()
        scanner.save(DB,date,results)
        msg="סריקה אחרונה: הושלמה בהצלחה."
        logging.info("Research scan succeeded")
    except Exception:
        msg="סריקה אחרונה: נכשלה. נדרשת בדיקה."
        logging.warning("Research scan failed")
    finally:
        with LOCK:
            STATE.update(running=False,result=msg)

def request_scan():
    with LOCK:
        if STATE["paused"]: return "המערכת בהשהיה."
        if STATE["running"]: return "סריקה כבר מתבצעת."
        if time.monotonic()-STATE["last_try"]<300 and STATE["last_try"]!=0:
            return "ניתן לבקש סריקה משותפת אחת בכל 5 דקות."
        STATE.update(running=True,last_try=time.monotonic())
    threading.Thread(target=worker,daemon=True).start()
    return "✅ בקשת סריקה התקבלה. אפשר לבדוק את מצבה בתפריט."

CHANNEL_MENU_FILE=DB.parent/"channel-menu-v14.json"
CHANNEL_TEXT=("🏝️ פנסיה או פשיטת רגל | Retire Early\n"
              "מרכז הבקרה הקבוע — לחץ על כפתור לקבלת מידע או הפעלת סריקה.\n"
              "🟢 פעיל: סריקה, תיק וירטואלי, מעקב יום–יומיים והצעות ניסוי באישור בעל הערוץ.\n"
              "📰 ניטור חדשות פרטי אוטומטי ודירוג Stockbee מקורי. ניתוח השפעה וכלי המקור הנוספים טרם הושלמו.\n"
              "לא מפרסמים מניות שאינן עומדות בתנאים. פרסום נתוני שוק ואיתותים לערוץ ממתין לאימות רישוי. אין מסחר אמיתי.")
CHANNEL_ROWS=[
[("📊 מצב המערכת","status"),("🔄 הפעל סריקה","scan")],
[("🎯 הזדמנויות 1–2 ימים","picks"),("📈 מצב השוק","market")],
[("🚀 מומנטום ופריצות","momentum"),("📰 חדשות וקטליזטורים","news")],
[("💰 דוחות ודיבידנדים","fundamental"),("🛡 ניהול סיכונים","risk")],
[("🏦 תיק וירטואלי","portfolio"),("📋 יומן המלצות","journal")],
[("📉 בדיקות עבר","backtest"),("🧰 74 כלי ניתוח","skills")],
[("🌐 ממשק WEB","web"),("ℹ️ שיטת הסינון","rules")],
[("⚙️ הגדרות מנוע","settings"),("📋 מאגר מניות","universe")]]
def channel_markup():
    return {"inline_keyboard":[[{"text":t,"callback_data":"ch:"+a} for t,a in row] for row in CHANNEL_ROWS]}
def publish_channel_menu():
    mid=None
    if CHANNEL_MENU_FILE.exists():
        mid=json.loads(CHANNEL_MENU_FILE.read_text()).get("message_id")
    if mid:
        try: api("editMessageText",{"chat_id":CHANNEL,"message_id":mid,"text":CHANNEL_TEXT,"reply_markup":channel_markup()})
        except BotError as e:
            if "HTTP 400" not in str(e): raise
    else:
        sent=api("sendMessage",{"chat_id":CHANNEL,"text":CHANNEL_TEXT,"reply_markup":channel_markup(),"disable_notification":True})
        if sent.get("chat",{}).get("id")!=CHANNEL or not sent.get("message_id"): raise BotError("Menu delivery not verified")
        mid=sent["message_id"]
        temp=CHANNEL_MENU_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"message_id":mid}))
        temp.replace(CHANNEL_MENU_FILE)
    try:
        api("pinChatMessage",{"chat_id":CHANNEL,"message_id":mid,"disable_notification":True})
        logging.info("PASS: channel menu published and pinned")
    except BotError:
        logging.info("NOTICE: channel menu published; pin permission unavailable")
def channel_callback(callback):
    msg=callback.get("message",{})
    if msg.get("chat",{}).get("id")!=CHANNEL: return False
    uid=callback.get("from",{}).get("id")
    action=callback.get("data","")
    if not isinstance(uid,int) or not action.startswith("ch:"):return True
    if not role(uid):
        result="הגישה לחברי הערוץ בלבד."
    else:
        code=action[3:]
        owner=role(uid)=="owner"
        descriptions={
            "status":get_status(),
            "picks":"הצעות מחקר אישיות נשלחות לבעל הערוץ בלבד. אין פרסום נתוני שוק ללא אישור רישוי.",
            "market":"ניתוח Market Environment דורש WebSearch/WebFetch. טרם שולב.",
            "momentum":"מנוע הדירוג המקורי Stockbee שולב באמצעות Alpaca. A/A- בלבד לבדיקה ידנית. VCP טרם שולב; טווח 1–2 ימים בניסוי.",
            "news":"ניטור חדשות מופעל; 5 דקות במסחר, 15 דקות מחוץ לשעות הרגילות ו-60 בלילה ובימי חופש. ניתוח השפעה מלא טרם שולב.",
            "settings":f"ניטור: {CONFIG['news_regular_minutes']}/{CONFIG['news_extended_minutes']}/{CONFIG['news_off_minutes']} דקות. סף {CONFIG['min_score']}. חלון {CONFIG['preopen_minutes']} דקות. קובץ settings_v17.json.",
            "universe":f"{len(scanner.SYMBOLS)} ניירות: "+", ".join(scanner.SYMBOLS),
            "fundamental":"ניתוח דוחות ודיבידנדים דורש נתוני יסוד נוספים. טרם פעיל.",
            "risk":"כללי הניסוי: ללא מינוף או מסחר אמיתי. אישור בעל הערוץ נדרש לתיק עתידי.",
            "portfolio":virtual.summary() if owner else "התיק הווירטואלי פעיל. נתונים אישיים זמינים לבעל הערוץ בלבד.",
            "journal":virtual.history() if owner else "יומן התיק פעיל; צפייה בתוצאות האישיות לבעל הערוץ בלבד.",
            "backtest":forward.summary() if owner else "מבחן צל ל-1–2 ימי מסחר פעיל. תוצאות פרטיות; טרם הוכחה רווחיות.",
            "skills":"74 כלים ב-9 קטגוריות: שוק, תיק, דיבידנדים, הזדמנויות, תכנון, יומן, מחקר, מתקדם ומערכת. טרם שולבו.",
            "web":"ממשק WEB קיים על ה-Pi; גישה מרחוק טרם זמינה.",
            "rules":"עד 5 מועמדות בלבד, ללא מילוי מכסה בכוח. נתונים טריים, התאמה למסחר קצר ואימות סיכון; אם חסר מידע אין איתות."
        }
        if owner and code=="news":
            api("sendMessage",{"chat_id":uid,"text":news.private_report()[:3900],"reply_markup":menu(True)})
            result="דוח חדשות אישי נשלח בפרטי."
        elif owner and code=="picks":
            text,markup=virtual.pending_message()
            api("sendMessage",{"chat_id":uid,"text":text,"reply_markup":markup})
            result="הצעות הניסוי נשלחו אליך בפרטי עקב מגבלות רישוי."
        elif owner and code in ("portfolio","journal","backtest"):
            api("sendMessage",{"chat_id":uid,"text":descriptions[code],"reply_markup":menu(True)})
            result="הדוח המלא נשלח אליך בפרטי."
        else:
            result=request_scan() if code=="scan" else descriptions.get(code,"פעולה לא זמינה")
    api("answerCallbackQuery",{"callback_query_id":callback["id"],"text":result[:200],"show_alert":True})
    return True

def handle(update):
    callback=update.get("callback_query")
    if callback and channel_callback(callback): return
    msg=callback.get("message",{}) if callback else update.get("message",{})
    sender=callback.get("from",{}) if callback else msg.get("from",{})
    uid=sender.get("id")
    if not isinstance(uid,int) or sender.get("is_bot") or msg.get("chat",{}).get("type")!="private" or msg["chat"]["id"]!=uid: return
    if callback:
        try: api("answerCallbackQuery",{"callback_query_id":callback["id"]})
        except BotError: pass
        action=callback.get("data","")
    else:
        if time.time()-msg.get("date",0)>300: return
        tokens=("/menu" if msg.get("text","").strip()=="☰ תפריט ראשי" else msg.get("text","").strip().lower()).split(maxsplit=1)
        action=tokens[0].split("@")[0].lstrip("/") if tokens else ""
        # Deep links open the relevant menu; they never execute state-changing actions.
        if action=="start" and len(tokens)==2 and tokens[1] in ("menu","status","research","skills","help","channel"): action=tokens[1]
        if action not in {"start","menu","status","scan","help","pause","resume","research","skills","channel","portfolio","journal","forward","proposals"}: return
    permission=role(uid)
    if not permission:
        api("sendMessage",{"chat_id":uid,"text":"הגישה זמינה לחברי הערוץ בלבד. אם אתה חבר, נסה שוב בהמשך."})
        return
    owner=permission=="owner"
    if action in ("start","menu") and not callback and msg.get("text","").strip()!="☰ תפריט ראשי": persistent_menu(uid)
    if (action in ("pause","resume","research","portfolio","journal","forward","proposals") or action.startswith("vp:")) and not owner:
        send(uid,"פעולה זו שמורה לבעל הערוץ.",owner); return
    if action=="proposals":
        text,markup=virtual.pending_message()
        api("sendMessage",{"chat_id":uid,"text":text,"reply_markup":markup})
        return
    elif action.startswith("vp:"):
        parts=action.split(":")
        if not callback or len(parts)!=3 or parts[1] not in ("a","d") or not parts[2].isdigit(): return
        if STATE["paused"] and parts[1]=="a":
            result="המערכת בהשהיה."
        else:
            result=virtual.decide(int(parts[2]),parts[1]=="a")
    elif action=="portfolio": result=virtual.summary()
    elif action=="journal": result=virtual.history()
    elif action=="forward": result=forward.summary()
    elif action=="status": result=get_status()
    elif action=="scan": result=request_scan()
    elif action=="pause" or action=="resume":
        with LOCK: STATE["paused"]=action=="pause"
        result="המערכת בהשהיה; סריקה שכבר החלה תסתיים." if action=="pause" else "המערכת זמינה."
    elif action=="research": result=research()
    elif action=="skills": result="🧰 קטלוג 74 כלי המקור\nמצב שוק, תיק השקעות, דיבידנדים, הזדמנויות, תכנון עסקאות, יומן, מחקר אסטרטגיות, כלים מתקדמים וכלי מערכת.\nכלי המקור טרם שולבו; המנוע המקומי מבצע סריקה טכנית ובדיקת עבר."
    elif action=="channel": result="📣 פתח את הערוץ בכפתור למטה."
    elif action=="help": result="המנוע בודק מגמות, RSI, מומנטום ותנודתיות. זוהי מערכת מחקר בלבד. בשלב זה לא מופצים נתוני שוק לחברים."
    else: result="🏝️ פנסיה או פשיטת רגל\nבחר פעולה:"
    send(uid,result,owner)

def selftest():
    global api,send
    original=api
    def fake(method,payload):
        return {"status":{1:"creator",2:"member",3:"left"}.get(payload.get("user_id"),"kicked")}
    api=fake
    assert role(1)=="owner" and role(2)=="member" and role(3) is None
    assert len(menu(False)["inline_keyboard"])==3
    assert len(menu(True)["inline_keyboard"])==7
    assert len(channel_markup()["inline_keyboard"])==8
    api=original
    print("PASS: membership and owner-only menu tests")

def main():
    if not TOKEN: raise SystemExit("Bot configuration missing")
    bot=api("getMe",{})
    if bot.get("username","").lower()!="retireearlystocksbot": raise SystemExit("Unexpected bot")
    member=api("getChatMember",{"chat_id":CHANNEL,"user_id":bot["id"]})
    if member.get("status")!="administrator": raise SystemExit("Bot must be channel administrator")
    if api("getWebhookInfo",{}).get("url"): raise SystemExit("Existing webhook; no changes")
    api("setMyCommands",{"commands":[{"command":"menu","description":"תפריט ראשי"},{"command":"status","description":"מצב המערכת"},{"command":"scan","description":"בקשת סריקה"},{"command":"help","description":"הסבר"},{"command":"skills","description":"קטלוג כלי ניתוח"},{"command":"channel","description":"פתח את הערוץ"}]})
    api("setChatMenuButton",{"menu_button":{"type":"commands"}})
    with virtual.connect() as db: db.execute("SELECT 1")
    with forward.connect() as db: db.execute("SELECT 1")
    with news.connect() as db: db.execute("SELECT 1")
    publish_channel_menu()
    logging.info("READY: verified channel membership and Telegram menu")
    offset=None
    last_daily=""
    last_forward=0
    def notify_owner(text,markup):
        admins=api("getChatAdministrators",{"chat_id":CHANNEL})
        owners=[x["user"]["id"] for x in admins if x.get("status")=="creator" and not x["user"].get("is_bot")]
        if len(owners)!=1 or role(owners[0])!="owner": raise BotError("Owner verification failed")
        api("sendMessage",{"chat_id":owners[0],"text":text,"reply_markup":markup})
    CYCLE_LOCK=threading.Lock()
    NEWS_LOCK=threading.Lock()
    calendar_cache={}
    def news_cycle():
        if not NEWS_LOCK.acquire(blocking=False):return
        try:
            now=datetime.now(scanner.NY)
            day=now.date().isoformat()
            if day not in calendar_cache:
                cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":day,"end":day})
                calendar_cache.clear();calendar_cache[day]=next((x for x in cal if x["date"]==day),None)
            news.collect(now,calendar_cache[day])
        except Exception:
            logging.warning("News collection unavailable; no news-based assertions")
        finally: NEWS_LOCK.release()
    last_news=0
    def research_cycle():
        if not CYCLE_LOCK.acquire(blocking=False):return
        try:
            try: forward.cycle(DB,STATE["paused"])
            except Exception: logging.warning("Forward cycle failed")
            virtual.cycle(DB,notify_owner,paused=STATE["paused"])
        except Exception:
            logging.warning("Virtual cycle failed; no fabricated results")
        finally:
            CYCLE_LOCK.release()
    while True:
        try:
            now=datetime.now(scanner.NY)
            today=now.date().isoformat()
            if now.hour>=1 and last_daily!=today:
                response=request_scan()
                if response.startswith("✅"): last_daily=today
            if time.monotonic()-last_news>=60:
                last_news=time.monotonic()
                threading.Thread(target=news_cycle,daemon=True).start()
            if time.monotonic()-last_forward>=CONFIG["proposal_cycle_seconds"]:
                last_forward=time.monotonic()
                threading.Thread(target=research_cycle,daemon=True).start()
            params={"timeout":20,"limit":50,"allowed_updates":["message","callback_query"]}
            if offset is not None: params["offset"]=offset
            for update in api("getUpdates",params):
                offset=update["update_id"]+1
                try: handle(update)
                except Exception: logging.warning("A bot command failed")
        except BotError as e:
            logging.warning(str(e));time.sleep(10)

if __name__=="__main__":
    import sys
    if "--selftest" in sys.argv: selftest()
    else: main()
