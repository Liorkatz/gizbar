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
import settings_v18 as settings
import reports_v18 as reports
import alerts_v19 as alerts
import manual_v20 as manual
from urllib.parse import urlsplit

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
    except HTTPError as e:
        if e.code==400:
            try: description=json.loads(e.read(8192)).get("description","")
            except Exception:description=""
            if "message is not modified" in description.lower():raise BotError("MESSAGE_NOT_MODIFIED") from None
        raise BotError(f"{method} HTTP {e.code}") from None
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

def group_send(text,markup=None):
    for i in range(0,len(text),3800):
        payload={"chat_id":CHANNEL,"text":text[i:i+3800]}
        if markup and i+3800>=len(text):payload["reply_markup"]=markup
        sent=api("sendMessage",payload)
        if sent.get("chat",{}).get("id")!=CHANNEL or not sent.get("message_id"):raise BotError("Group delivery unverified")

WEB_FILE=Path(__file__).with_name("dashboard-url.txt")
MANUAL_LOCK=threading.Lock()
MANUAL_LAST=0
SITE_URL="https://liorkatz.github.io/gizbar/"
DASH_KEY=DB.parent/"dashboard-key-v3.hex"
def web_markup():
    return {"inline_keyboard":[[{"text":"🌐 תוצאות, גרפים ומידע באתר","url":SITE_URL}],
        [{"text":"🔎 סרוק עכשיו","callback_data":"ch:scan"},{"text":"☰ תפריט ראשי","callback_data":"ch:menu"}]]}

def send_dashboard_key(uid):
    # Only the verified group owner receives the portfolio key, on explicit request.
    if role(uid)!="owner":return False
    try:
        key=DASH_KEY.read_text().strip()
        if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):return False
        sent=api("sendMessage",{"chat_id":uid,"text":"מפתח צפייה אישי לאתר RetireEarly. אין לשתף אותו.\n"+key+"\n"+SITE_URL})
        return sent.get("chat",{}).get("id")==uid and bool(sent.get("message_id"))
    except (OSError,BotError):return False

def manual_scan():
    global MANUAL_LAST
    if STATE["paused"]:return "המערכת בהשהיה."
    if not MANUAL_LOCK.acquire(blocking=False):return "סריקה לפי דרישה כבר מתבצעת."
    if MANUAL_LAST and time.monotonic()-MANUAL_LAST<60:
        MANUAL_LOCK.release();return "ניתן לבצע סריקה לפי דרישה אחת בדקה."
    MANUAL_LAST=time.monotonic()
    def run():
        try:
            group_send(manual.run(),web_markup())
        except Exception:
            logging.warning("On-demand scan failed")
            try:group_send("⚠️ סריקה לפי דרישה נכשלה: נתונים חסרים או שגיאת ספק. לא נוצרו המלצות.",web_markup())
            except BotError:logging.warning("Group error delivery failed")
        finally:MANUAL_LOCK.release()
    threading.Thread(target=run,daemon=True).start()
    return "✅ סריקה מיידית התקבלה. התוצאות יופיעו בקבוצה."

def get_status():
    with LOCK:
        state=dict(STATE)
    return "🏝️ Retire Early V2.2\n"+("⏸ בהשהיה" if state["paused"] else "🟢 זמין")+"\n"+("סריקה מתבצעת" if state["running"] else "אין סריקה כרגע")+"\n"+state["result"]+"\n"+alerts.status()+"\nסריקה אוטומטית: כל שעתיים בשעות המסחר.\nמסחר אמיתי כבוי."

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
        msg=f"סריקה: {date} | {len(results)}/{len(scanner.SYMBOLS)} ניירות | הושלמה."
        logging.info("Research scan succeeded")
    except Exception:
        msg="סריקה אחרונה: נכשלה. נדרשת בדיקה."
        logging.warning("Research scan failed")
        try:alerts.fault("סריקה יומית",group_send)
        except Exception:logging.warning("Group fault delivery failed")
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
CHANNEL_TEXT=("🏝️ Retire Early V2.2 | מרכז הבקרה\n"
              "הגדרות נשמרות; מחקר אישי ומסחר מדומה בלבד.\n"
              "סריקה אוטומטית כל שעתיים; אפשר לסרוק ידנית בין הסריקות.\n"
              "התראות מחקר וסטטוס נשלחים כאן; ללא מחירים וכותרות גולמיים.\n"
              "כלי מקור שלא הוטמעו מופיעים בקטלוג בלבד.")
CHANNEL_ROWS=[
[("📊 מצב המערכת","status"),("🔎 סרוק עכשיו","scan")],
[("🎯 הזדמנויות 1–2 ימים","picks"),("📈 מצב השוק","market")],
[("🚀 מומנטום ופריצות","momentum"),("📰 חדשות וקטליזטורים","news")],
[("🛡 כללי סיכון","risk"),("📉 מבחן צל","shadow")],
[("🏦 תיק וירטואלי","portfolio"),("📋 יומן המלצות","journal")],
[("📉 בדיקות עבר","backtest"),("🧰 74 כלי ניתוח","skills")],
[("▶ בדיקת עבר חדשה","runbt"),("ℹ️ שיטת הסינון","rules")],
[("⚙️ הגדרות מנוע","settings"),("📋 מאגר מניות","universe")],
[("🌐 פתח אתר וגרפים","web")]]
def channel_markup():
    return {"inline_keyboard":[[{"text":t,"callback_data":"ch:"+a} for t,a in row] for row in CHANNEL_ROWS]}
MENU_LOCK=threading.RLock()
MENU_REVISION="2.2"
def verify_menu_message(sent,markup):
    if not isinstance(sent,dict) or sent.get("chat",{}).get("id")!=CHANNEL or not isinstance(sent.get("message_id"),int):
        raise BotError("Menu delivery not verified")
    rows=sent.get("reply_markup",{}).get("inline_keyboard")
    if rows!=markup["inline_keyboard"]:raise BotError("Full menu markup not verified")
    return sent["message_id"]

def publish_channel_menu(force=False):
    with MENU_LOCK:
        markup=channel_markup()
        mid=None
        try:
            stored=json.loads(CHANNEL_MENU_FILE.read_text())
            if stored.get("revision")==MENU_REVISION and isinstance(stored.get("message_id"),int):mid=stored["message_id"]
        except (OSError,ValueError,AttributeError):pass
        if force:mid=None
        if mid:
            try:
                sent=api("editMessageText",{"chat_id":CHANNEL,"message_id":mid,"text":CHANNEL_TEXT,"reply_markup":markup})
                if verify_menu_message(sent,markup)!=mid:raise BotError("Unexpected menu message ID")
            except BotError as e:
                if str(e)=="MESSAGE_NOT_MODIFIED":pass
                elif "HTTP 400" in str(e):mid=None
                else:raise
        if mid is None:
            sent=api("sendMessage",{"chat_id":CHANNEL,"text":CHANNEL_TEXT,"reply_markup":markup,"disable_notification":True})
            mid=verify_menu_message(sent,markup)
        CHANNEL_MENU_FILE.parent.mkdir(parents=True,exist_ok=True)
        temp=CHANNEL_MENU_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"message_id":mid,"revision":MENU_REVISION}))
        temp.replace(CHANNEL_MENU_FILE)
        try:
            if api("pinChatMessage",{"chat_id":CHANNEL,"message_id":mid,"disable_notification":True}) is not True:raise BotError("Pin unverified")
            logging.info("PASS: full 17-button channel menu verified and pinned")
        except BotError:
            logging.warning("NOTICE: full channel menu delivered; pin unavailable")
        return mid

def channel_callback(callback):
    msg=callback.get("message",{})
    if msg.get("chat",{}).get("id")!=CHANNEL:return False
    uid=callback.get("from",{}).get("id")
    action=callback.get("data","")
    if not isinstance(uid,int):return True
    if action.startswith("vp:"):
        parts=action.split(":")
        if role(uid)!="owner":result="אישור מסחר מדומה לבעל הערוץ בלבד."
        elif len(parts)!=3 or parts[1] not in ("a","d") or not parts[2].isdigit():result="פעולה שגויה."
        elif STATE["paused"] and parts[1]=="a":result="המערכת בהשהיה."
        else:result=virtual.decide(int(parts[2]),parts[1]=="a")
        api("answerCallbackQuery",{"callback_query_id":callback["id"],"text":result[:200],"show_alert":True})
        if role(uid)=="owner":group_send(result)
        return True
    if not action.startswith("ch:"):
        try:api("answerCallbackQuery",{"callback_query_id":callback["id"],"text":"תפריט ישן; פתח /menu מחדש.","show_alert":False})
        except BotError:pass
        return True
    code=action[3:]
    acknowledged=False
    def answer(text=None):
        # Telegram needs an acknowledgement, not a modal confirmation.
        # An expired callback must not prevent an authorized report from running.
        nonlocal acknowledged
        if acknowledged:return
        acknowledged=True
        payload={"callback_query_id":callback["id"]}
        if text:payload.update(text=text[:200],show_alert=False)
        try:api("answerCallbackQuery",payload)
        except BotError:logging.warning("Callback acknowledgement unavailable")
    permission=role(uid)
    if not permission:answer("הגישה לחברי הערוץ בלבד.");return True
    owner=permission=="owner"
    def private(text,markup=None):
        group_send(text,markup)
    def edit(markup):
        mid=json.loads(CHANNEL_MENU_FILE.read_text())["message_id"]
        try:api("editMessageReplyMarkup",{"chat_id":CHANNEL,"message_id":mid,"reply_markup":markup})
        except BotError as e:
            if str(e)!="MESSAGE_NOT_MODIFIED":raise
    try:
        if code=="menu":
            answer();publish_channel_menu();return True
        if code=="settings":
            if not owner:answer("שינוי הגדרות שמור לבעל הערוץ.");return True
            answer();edit(settings.markup());return True
        if code.startswith("set:"):
            if not owner:answer("אין הרשאה לשינוי.");return True
            _,key,step=code.split(":")
            if key not in settings.LABELS or step not in ("-1","1"):
                answer("פעולה לא זמינה.");return True
            answer();settings.change(key,int(step))
            edit(settings.markup());return True
        if code.startswith("setting:"):
            # The current value is already visible on the button.
            answer();return True
        if code=="scan":
            result=manual_scan()
            answer(None if result.startswith("✅") else result);return True
        if code=="web":
            answer()
            group_send("🌐 אתר המחקר: לפתיחת הנתונים בעל הקבוצה יכול ללחוץ על קבלת מפתח צפייה.",{"inline_keyboard":web_markup()["inline_keyboard"]+[[{"text":"🔐 קבלת מפתח צפייה (בעלים בלבד)","callback_data":"ch:webkey"}]]});return True
        if code=="webkey":
            if not owner:answer("מפתח התיק זמין לבעל הקבוצה בלבד.");return True
            answer(None if send_dashboard_key(uid) else "המפתח לא זמין. פתח שיחה עם הבוט ולחץ Start.");return True
        if code=="status":answer();group_send(get_status());return True
        if code=="risk":
            answer();group_send(f"ניסוי בלבד | סף ציון {CONFIG['min_score']} | סיכון מקסימלי בסינון {CONFIG['max_risk_pct']}% | ללא מינוף; אין פקודות Stop Loss אמיתיות.");return True
        if code=="rules":
            answer();group_send(f"עד {CONFIG['max_candidates']} מועמדות, ציון {CONFIG['min_score']} ומעלה, Stockbee A/A-, חדשות לבדיקה ידנית; ללא השלמה מלאכותית של מכסה.");return True
        if code=="universe":
            answer();group_send(alerts.status());return True
        if code=="runbt":
            if not owner:answer("בדיקת עבר חדשה לבעל הערוץ בלבד.");return True
            result=reports.start_backtest(private)
            answer(None if result.startswith("בדיקת עבר התחילה") else result);return True
        if code=="picks":
            answer();body,markup=virtual.pending_message();group_send(body,markup);return True
        handlers={"market":lambda:reports.market(DB),"momentum":reports.momentum,"news":news.summary,
                  "portfolio":virtual.summary,"journal":virtual.history,"shadow":forward.summary,
                  "backtest":reports.backtest_report,"skills":reports.skills}
        if code in handlers:
            if code in ("portfolio","journal","shadow","backtest") and not owner:answer("דוח תיק מדומה לבעל הערוץ בלבד.");return True
            answer();private(handlers[code]());return True
        answer("פעולה לא זמינה.")
    except Exception:
        logging.warning("Channel action failed: %s",code.split(":")[0])
        try:
            if acknowledged:group_send("⚠️ הפעולה נכשלה; בדוק את מצב המערכת.")
            else:answer("הפעולה נכשלה; בדוק את מצב המערכת.")
        except BotError:pass
    return True

def handle(update):
    callback=update.get("callback_query")
    if callback and channel_callback(callback): return
    channel_post=update.get("channel_post",{})
    if channel_post.get("chat",{}).get("id")==CHANNEL and time.time()-channel_post.get("date",0)<=300 and channel_post.get("text","").strip().split("@")[0].lower() in ("/menu","תפריט","פתח תפריט"):
        publish_channel_menu();return
    group_msg=update.get("message",{})
    if group_msg.get("chat",{}).get("id")==CHANNEL and time.time()-group_msg.get("date",0)<=300 and group_msg.get("text","").strip().split("@")[0].lower() in ("/menu","/status","/scan","תפריט","פתח תפריט"):
        who=group_msg.get("from",{}).get("id")
        if isinstance(who,int) and role(who):
            cmd=group_msg["text"].strip().split("@")[0].lower()
            if cmd in ("/menu","תפריט","פתח תפריט"):publish_channel_menu()
            elif cmd=="/status":group_send(get_status())
            else:
                result=manual_scan()
                if not result.startswith("✅"):group_send(result)
        elif group_msg.get("sender_chat",{}).get("id")==CHANNEL and group_msg.get("text","").strip().split("@")[0].lower() in ("/menu","תפריט","פתח תפריט"):
            publish_channel_menu()
        return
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
    elif action=="scan": result=manual_scan()
    elif action=="pause" or action=="resume":
        with LOCK: STATE["paused"]=action=="pause"
        result="המערכת בהשהיה; סריקה שכבר החלה תסתיים." if action=="pause" else "המערכת זמינה."
    elif action=="research": result=research()
    elif action=="skills": result=reports.skills()[:3900]
    elif action=="channel": result="📣 פתח את הערוץ בכפתור למטה."
    elif action=="help": result="המנוע בודק מגמות, RSI, מומנטום ותנודתיות. זוהי מערכת מחקר בלבד. בשלב זה לא מופצים נתוני שוק לחברים."
    else: result="🏝️ פנסיה או פשיטת רגל\nבחר פעולה:"
    send(uid,result,owner)

def selftest():
    global api,send,CHANNEL_MENU_FILE
    original=api
    def fake(method,payload):
        return {"status":{1:"creator",2:"member",3:"left"}.get(payload.get("user_id"),"kicked")}
    api=fake
    assert role(1)=="owner" and role(2)=="member" and role(3) is None
    assert len(menu(False)["inline_keyboard"])==3
    assert len(menu(True)["inline_keyboard"])==7
    assert len(channel_markup()["inline_keyboard"])==9
    api=original
    import tempfile
    old_path=CHANNEL_MENU_FILE
    try:
        with tempfile.TemporaryDirectory() as t:
            CHANNEL_MENU_FILE=Path(t)/"menu.json"
            calls=[]
            mode=["normal"]
            def menu_fake(method,payload):
                calls.append(method)
                if method=="pinChatMessage":return True
                if method=="editMessageText" and mode[0]=="deleted":raise BotError("editMessageText HTTP 400")
                if method=="editMessageText" and mode[0]=="unchanged":raise BotError("MESSAGE_NOT_MODIFIED")
                return {"chat":{"id":CHANNEL},"message_id":payload.get("message_id",123),"reply_markup":payload["reply_markup"]}
            api=menu_fake
            CHANNEL_MENU_FILE.write_text(json.dumps({"message_id":42}))
            assert publish_channel_menu()==123 and calls==["sendMessage","pinChatMessage"]
            calls.clear();mode[0]="unchanged"
            assert publish_channel_menu()==123 and calls==["editMessageText","pinChatMessage"]
            calls.clear();mode[0]="deleted"
            assert publish_channel_menu()==123 and calls==["editMessageText","sendMessage","pinChatMessage"]
            assert sum(map(len,channel_markup()["inline_keyboard"]))==17
    finally:api=original;CHANNEL_MENU_FILE=old_path
    print("PASS: menu migration, deleted-message recovery, no-op edit, complete markup and membership")
    # Mock only Telegram and reports; do not contact the bot or change settings.
    originals=(api,globals()["group_send"],globals()["get_status"],globals()["manual_scan"])
    calls=[];sent=[]
    try:
        def callback_api(method,payload):
            calls.append((method,payload))
            if method=="getChatMember":return {"status":"creator" if payload["user_id"]==1 else "left"}
            if method=="answerCallbackQuery":return True
            raise AssertionError(method)
        api=callback_api
        globals()["group_send"]=lambda text,markup=None:sent.append(text)
        globals()["get_status"]=lambda:"STATUS"
        globals()["manual_scan"]=lambda:"✅ סריקה מיידית התקבלה."
        def click(action,uid=1):
            return channel_callback({"id":"test","from":{"id":uid},"message":{"chat":{"id":CHANNEL}},"data":action})
        assert click("ch:status") and sent==["STATUS"]
        assert calls[-1]==("answerCallbackQuery",{"callback_query_id":"test"})
        assert click("ch:scan") and sent==["STATUS"]
        assert calls[-1]==("answerCallbackQuery",{"callback_query_id":"test"})
        assert click("ch:status",3) and sent==["STATUS"]
        assert calls[-1][1]["show_alert"] is False and "text" in calls[-1][1]
        def expired(method,payload):
            if method=="answerCallbackQuery":raise BotError("answerCallbackQuery HTTP 400")
            return callback_api(method,payload)
        api=expired
        assert click("ch:status") and sent==["STATUS","STATUS"]
    finally:
        api,globals()["group_send"],globals()["get_status"],globals()["manual_scan"]=originals
    print("PASS: silent callback acknowledgement, direct result, access control and expired acknowledgement recovery")


def main():
    settings.load()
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
    # The full menu itself is the startup notification; avoid a second, partial menu.
    logging.info("READY: verified channel membership and Telegram menu")
    offset=None
    last_daily=""
    last_forward=0
    def notify_owner(text,markup):
        admins=api("getChatAdministrators",{"chat_id":CHANNEL})
        owners=[x["user"]["id"] for x in admins if x.get("status")=="creator" and not x["user"].get("is_bot")]
        if len(owners)!=1 or role(owners[0])!="owner": raise BotError("Owner verification failed")
        group_send(text,markup)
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
    ALERT_LOCK=threading.Lock()
    alert_calendar={}
    def alert_cycle():
        if not ALERT_LOCK.acquire(blocking=False):return
        try:
            now=datetime.now(scanner.NY)
            day=now.date().isoformat()
            if day not in alert_calendar:
                cal=scanner.request("https://paper-api.alpaca.markets","/v2/calendar",{"start":day,"end":day})
                alert_calendar.clear()
                alert_calendar[day]=next((x for x in cal if x["date"]==day),None)
            alerts.run(now,alert_calendar[day],lambda text:group_send(text,web_markup()))
            alerts.news_alert(now,group_send)
        except Exception:
            logging.warning("Intraday monitoring failed")
            try:alerts.fault("ניטור תוך-יומי",group_send)
            except Exception:logging.warning("Group fault delivery failed")
        finally:ALERT_LOCK.release()
    def research_cycle():
        if not CYCLE_LOCK.acquire(blocking=False):return
        try:
            try: forward.cycle(DB,STATE["paused"])
            except Exception: logging.warning("Forward cycle failed")
            virtual.cycle(DB,notify_owner,paused=STATE["paused"])
        except Exception:
            logging.warning("Virtual cycle failed; no fabricated results")
            try:alerts.fault("מחזור תיק מדומה",group_send)
            except Exception:logging.warning("Group fault delivery failed")
        finally:
            CYCLE_LOCK.release()
    last_alert=0
    while True:
        try:
            now=datetime.now(scanner.NY)
            today=now.date().isoformat()
            if now.hour>=1 and (last_daily!=today or ("נכשלה" in STATE["result"] and time.monotonic()-STATE["last_try"]>=300)):
                response=request_scan()
                if response.startswith("✅"): last_daily=today
            # Scheduler heartbeat; alerts.run checks durable two-hour exchange slots before data calls.
            if not STATE["paused"] and time.monotonic()-last_alert>=60:
                last_alert=time.monotonic()
                threading.Thread(target=alert_cycle,daemon=True).start()
            if time.monotonic()-last_news>=60:
                last_news=time.monotonic()
                threading.Thread(target=news_cycle,daemon=True).start()
            if time.monotonic()-last_forward>=CONFIG["proposal_cycle_seconds"]:
                last_forward=time.monotonic()
                threading.Thread(target=research_cycle,daemon=True).start()
            params={"timeout":20,"limit":50,"allowed_updates":["message","channel_post","callback_query"]}
            if offset is not None: params["offset"]=offset
            for update in api("getUpdates",params):
                offset=update["update_id"]+1
                try: handle(update)
                except Exception: logging.warning("A bot command failed")
        except BotError as e:
            logging.warning(str(e));time.sleep(10)

if __name__=="__main__":
    import sys
    if "--selftest" in sys.argv: selftest(); settings.selftest(); alerts.selftest(); manual.selftest()
    else: main()
