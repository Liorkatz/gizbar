"""Read-only, private-network dashboard. No quotes, scores, credentials or write API."""
import json, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import sqlite3

BASE=Path(__file__).resolve().parent
DB=Path(os.environ.get("RETIRE_DB","/data/research.sqlite3"))
CAT=json.loads((BASE/"skills_catalog.json").read_text())
HTML="""<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Retire Early</title><style>
*{box-sizing:border-box}body{margin:0;background:#0e1924;color:#ecf3f5;font:16px system-ui,sans-serif}main{max-width:1040px;margin:auto;padding:24px 18px 90px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}h1{font-size:28px;margin:8px 0}h2{font-size:20px;margin-top:30px}p{line-height:1.6;color:#b5c9d5}.sub{font-size:13px;color:#a2c7c4}.panel{border:1px solid #314554;background:#172735;border-radius:16px;padding:18px;margin:12px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px}.metric{font-size:26px;color:#9ce1c6;font-weight:700}.nav{display:flex;gap:8px;flex-wrap:wrap}.btn,button{display:inline-block;color:#0b201e;background:#a0dfc9;border:0;border-radius:10px;padding:12px 15px;text-decoration:none;font-weight:700;cursor:pointer;font-size:15px}.secondary{background:#263e4e;color:#ecf3f5}.tag{color:#e7c995;font-size:12px}.skill{display:flex;flex-direction:column;gap:8px;min-width:0;overflow-wrap:anywhere}.skill strong{font-size:15px}.skill small{color:#9db3c2}input,select{border:1px solid #486071;background:#13222d;color:white;padding:12px;border-radius:9px;font:inherit;min-width:0}input{flex:1}footer{position:fixed;bottom:0;left:0;right:0;display:flex;justify-content:center;gap:8px;padding:12px;background:#12222fed;border-top:1px solid #344b5c}a{color:#99dfca}.dim{opacity:.85}
</style><script src="/app.js" defer></script></head><body><main>
<header><div><div class="sub">RESEARCH TERMINAL • V2.3</div><h1>🏝️ פנסיה או פשיטת רגל</h1><p>Retire Early | מרכז הבקרה</p></div><div class="nav"><a class="btn" href="https://t.me/+-6kS8G4qhJpiYzA8">פתח תפריט בקבוצה</a><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">פתח את הערוץ</a></div></header>
<div class="grid"><div class="panel"><div class="sub">מנוע סריקה</div><div class="metric" id="state">בודק...</div><p>מחקר בלבד</p></div><div class="panel"><div class="sub">יום מסחר אחרון שנשמר</div><div class="metric" id="session">—</div></div><div class="panel"><div class="sub">קטלוג כלי מקור</div><div class="metric" id="count">—</div><p>כלים מוצגים, לא בהכרח משולבים</p></div><div class="panel"><div class="sub">מסחר אוטומטי</div><div class="metric">כבוי</div></div></div>
<h2>פעולות מערכת</h2><div class="grid">
<div class="panel"><strong>מצב מערכת</strong><p>לחץ על מצב המערכת בתפריט הקבוצה</p><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">לתפריט הקבוצה</a></div>
<div class="panel"><strong>סריקה לפי דרישה</strong><p>לאחר אימות חברות בערוץ</p><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">פתח קבוצה ולחץ סרוק עכשיו</a></div>
<div class="panel"><strong>מחקר אישי</strong><p>בעל הערוץ בלבד</p><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">למחקר בקבוצה</a></div>
<div class="panel"><strong>ניהול</strong><p>השהיה וחידוש — לבעל הערוץ בלבד</p><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">לניהול בקבוצה</a></div></div>
<h2>סריקה אחרונה לפי דרישה</h2><div class="panel"><p id="manual-meta">טוען...</p><div id="manual-picks" class="grid"></div><p>גרף פעילות המחקר: מספר מועמדות בכל סריקה</p><div id="activity"></div></div><h2>אפשרויות מחקר ומסחר</h2><div class="panel"><p>סריקה טכנית לפי דרישה, מעקב תוך-יומי, איסוף חדשות ותיק מדומה. ניתוח פונדמנטלי מלא ומרבית כלי המקור טרם שולבו.</p><p>כל פעולה שמצריכה הרשאה עוברת דרך התפריט בקבוצת Telegram. אין פרסום מחירים, ציונים או תוצאות השקעה בדף.</p></div>
<h2>קטלוג כלי הניתוח</h2><div class="nav"><input id="q" placeholder="חפש כלי לפי שם" aria-label="חיפוש"><select id="cat" aria-label="קטגוריה"><option value="">כל הקטגוריות</option></select></div><p id="matches"></p><div id="skills" class="grid"></div><p>מקור: <a href="https://github.com/Liorkatz/claude-trading-skills">Claude Trading Skills</a>. כלי המקור טרם הופעלו. שימוש מחייב בדיקת תלויות, רישוי ואיכות נתונים.</p></main>
<footer><a class="btn" href="https://t.me/+-6kS8G4qhJpiYzA8">☰ תפריט בקבוצה</a><a class="btn secondary" href="https://t.me/+-6kS8G4qhJpiYzA8">📣 לערוץ</a></footer></body></html>"""
JS="""'use strict';
const $=id=>document.getElementById(id);
const labels={'market-regime':'מצב השוק','core-portfolio':'תיק השקעות','dividend-income':'דיבידנדים','swing-opportunity':'הזדמנויות','trade-planning':'תכנון עסקאות','trade-memory':'יומן ומעקב','strategy-research':'מחקר אסטרטגיות','advanced-satellite':'כלים מתקדמים','meta':'כלי מערכת'};
let items=[];
function render(){const q=$('q').value.trim().toLowerCase(),cat=$('cat').value;const filtered=items.filter(x=>(!cat||x.category===cat)&&(!q||(x.id+' '+x.name+' '+labels[x.category]).toLowerCase().includes(q)));$('matches').textContent=filtered.length+' מתוך '+items.length+' כלים';$('skills').replaceChildren();for(const x of filtered){const el=document.createElement('article');el.className='panel skill';const name=document.createElement('strong');name.dir='ltr';name.textContent=x.name;const meta=document.createElement('small');meta.textContent=labels[x.category]||x.category;const tag=document.createElement('span');tag.className='tag';tag.textContent='בקטלוג • טרם שולב';el.append(name,meta,tag);$('skills').append(el);}}
async function manualResults(){try{const r=await fetch('/api/manual',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();const p=$('manual-picks'),a=$('activity');p.replaceChildren();a.replaceChildren();if(d.error){$('manual-meta').textContent='מאגר הסריקות אינו זמין כרגע';return;}if(!d.latest){$('manual-meta').textContent='אין עדיין סריקות לפי דרישה';return;}const x=d.latest;$('manual-meta').textContent=x.session+' | '+(x.mode==='regular'?'נתוני מסחר תוך-יומיים':'יום מסחר אחרון שהושלם')+' | כיסוי '+x.coverage+'/'+x.universe+' | '+x.items.length+' מועמדות';for(const v of x.items){const el=document.createElement('article');el.className='panel';const b=document.createElement('strong');b.textContent=v.symbol;const c=document.createElement('p');c.textContent=v.context;const l=document.createElement('a');l.className='btn secondary';l.href='https://www.tradingview.com/chart/?symbol='+encodeURIComponent(v.symbol);l.target='_blank';l.rel='noopener noreferrer';l.textContent='גרף מחיר חיצוני';el.append(b,c,l);p.append(el);}if(!x.items.length)p.textContent='אין מועמדות שעברו את הסינון';for(const v of d.history){const row=document.createElement('div');row.className='panel';row.textContent=new Date(v.created*1000).toLocaleString()+' | '+v.count+' מועמדות';const meter=document.createElement('progress');meter.max=5;meter.value=v.count;row.append(document.createElement('br'),meter);a.append(row);}}catch{$('manual-picks').replaceChildren();$('activity').replaceChildren();$('manual-meta').textContent='נתוני סריקה אינם זמינים';}}
async function status(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();$('state').textContent=d.session?'תוצאות שמורות':'אין תוצאות';$('session').textContent=d.session||'—';}catch{$('state').textContent='לא זמין';}}
(async()=>{try{const r=await fetch('/api/skills');if(!r.ok)throw Error();const d=await r.json();items=d.skills;$('count').textContent=items.length;for(const [k,v] of Object.entries(labels)){const o=document.createElement('option');o.value=k;o.textContent=v;$('cat').append(o);}render();}catch{$('matches').textContent='הקטלוג אינו זמין';}await status();await manualResults();setInterval(status,30000);setInterval(manualResults,30000);})();$('q').addEventListener('input',render);$('cat').addEventListener('change',render);"""
def status():
    try:
        with sqlite3.connect(f"file:{DB}?mode=ro",uri=True,timeout=2) as db:
            row=db.execute("SELECT MAX(session) FROM scans").fetchone()
        return {"session":row[0] if row else None,"trading":False,"version":"2.3"}
    except sqlite3.Error:
        return {"session":None,"trading":False,"version":"2.3"}

def manual_results():
    p=DB.parent/"alerts-v19.sqlite3"
    if not p.exists(): return {"latest":None,"history":[]}
    try:
        with sqlite3.connect(f"file:{p}?mode=ro",uri=True,timeout=2) as db:
            db.row_factory=sqlite3.Row
            row=db.execute("SELECT * FROM manual_runs ORDER BY id DESC LIMIT 1").fetchone()
            latest=dict(row) if row else None
            if latest:
                latest["items"]=[dict(x) for x in db.execute("SELECT symbol,rank,context FROM manual_items WHERE run_id=? ORDER BY rank",(latest["id"],))]
            history=[dict(x) for x in db.execute("SELECT r.created,COUNT(i.symbol) count FROM manual_runs r LEFT JOIN manual_items i ON r.id=i.run_id GROUP BY r.id ORDER BY r.id DESC LIMIT 20")]
        return {"latest":latest,"history":history}
    except sqlite3.Error:return {"latest":None,"history":[],"error":"unavailable"}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=="/": data=HTML.encode(); mime="text/html; charset=utf-8"
        elif path=="/app.js": data=JS.encode(); mime="application/javascript; charset=utf-8"
        elif path=="/api/skills": data=json.dumps(CAT,ensure_ascii=False).encode(); mime="application/json; charset=utf-8"
        elif path=="/api/status": data=json.dumps(status()).encode(); mime="application/json"
        elif path=="/api/manual": data=json.dumps(manual_results(),ensure_ascii=False).encode(); mime="application/json; charset=utf-8"
        else: self.send_error(404);return
        self.send_response(200)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers();self.wfile.write(data)

if __name__=="__main__":
    assert len(CAT["skills"])==74 and len({s["id"] for s in CAT["skills"]})==74
    ThreadingHTTPServer(("0.0.0.0",8080),Handler).serve_forever()
