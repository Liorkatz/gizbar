"""Validated, persistent runtime settings for V1.8. No credentials."""
import json, os, threading
from pathlib import Path
from news_v17 import CONFIG
PATH=Path(os.environ.get("RETIRE_SETTINGS_DB","/data/settings-overrides-v18.json"))
LOCK=threading.RLock()
OPTIONS={
    "min_score": (90,95,100),
    "max_candidates": (1,2,3,4,5),
    "news_regular_minutes": (5,10,15),
    "news_extended_minutes": (15,30,60),
    "news_off_minutes": (60,120,180),
    "preopen_minutes": (15,30,45,60),
    "proposal_cycle_seconds": (300,600,900),
    "min_breakout_pct": (4,5,6),
    "min_volume_ratio": (1.5,2,3),
    "max_risk_pct": (2,3,4),
}
LABELS={
    "min_score":"ציון מינימלי","max_candidates":"מספר מועמדות",
    "news_regular_minutes":"חדשות במסחר (דק׳)","news_extended_minutes":"חדשות מחוץ למסחר (דק׳)",
    "news_off_minutes":"חדשות בלילה (דק׳)","preopen_minutes":"חלון לפני פתיחה (דק׳)",
    "proposal_cycle_seconds":"מחזור הצעות (שניות)","min_breakout_pct":"פריצה מינימלית (%)",
    "min_volume_ratio":"יחס נפח מינימלי","max_risk_pct":"סיכון מקסימלי (%)",
}
DEFAULTS={k:CONFIG[k] for k in OPTIONS}
def load(path=None):
    p=Path(path or PATH)
    with LOCK:
        if not p.exists(): return
        data=json.loads(p.read_text())
        if not isinstance(data,dict) or any(k not in OPTIONS or type(v) not in (int,float) or v not in OPTIONS[k] for k,v in data.items()):
            raise ValueError("Invalid settings override")
        CONFIG.update(DEFAULTS)
        CONFIG.update(data)
def change(key,step,path=None):
    if key not in OPTIONS or step not in (-1,1):raise ValueError("Invalid option")
    p=Path(path or PATH)
    with LOCK:
        choices=OPTIONS[key]
        index=choices.index(CONFIG[key])
        value=choices[max(0,min(len(choices)-1,index+step))]
        data={k:CONFIG[k] for k in OPTIONS}
        data[key]=value
        p.parent.mkdir(parents=True,exist_ok=True)
        tmp=p.with_suffix(".tmp")
        with open(tmp,"w",encoding="utf-8") as f:
            os.chmod(tmp,0o600)
            json.dump(data,f)
            f.flush();os.fsync(f.fileno())
        tmp.replace(p)
        CONFIG[key]=value
        return value
def markup():
    rows=[]
    for key in OPTIONS:
        rows.append([{"text":"−","callback_data":"ch:set:"+key+":-1"},
                     {"text":f"{LABELS[key]}: {CONFIG[key]}","callback_data":"ch:setting:"+key},
                     {"text":"+","callback_data":"ch:set:"+key+":1"}])
    rows.append([{"text":"↩ תפריט ראשי","callback_data":"ch:menu"}])
    return {"inline_keyboard":rows}
def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"settings.json"
        assert change("min_score",1,p)==95
        CONFIG["min_score"]=90
        load(p)
        assert CONFIG["min_score"]==95
        assert change("min_score",1,p)==100
        assert change("min_score",1,p)==100
        try:change("unknown",1,p);assert False
        except ValueError:pass
        assert all(len(b["callback_data"].encode())<=64 for r in markup()["inline_keyboard"] for b in r)
        CONFIG.update(DEFAULTS)
    print("PASS: settings persistence, bounds and callbacks")
if __name__=="__main__":selftest()
