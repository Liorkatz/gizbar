"""Concise alert presentation for simulated research, not a buy recommendation.
No network, order execution, or provider redistribution by default.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import math

def scenario(current,low,previous,max_risk_pct=4):
    """Conditional current-price reference, daily-low stop and arithmetic 2R target.
    No guarantee of execution, return, or probability; not a validated price forecast.
    """
    values=(current,low,previous,max_risk_pct)
    if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0 for v in values):return None
    if not 0<low<current or current<10 or not 0<max_risk_pct<=4:return None
    D=lambda x:Decimal(str(x))
    tick=Decimal("0.01")
    entry=D(current).quantize(tick,rounding=ROUND_HALF_UP)
    stop=D(low).quantize(tick,rounding=ROUND_DOWN)
    risk=entry-stop
    if not 0<stop<entry or risk/entry*100>D(max_risk_pct):return None
    target=entry+2*risk
    return {"current":float(D(current)),"entry":float(entry),"stop":float(stop),"target":float(target),
            "upside_pct":float(200*risk/entry),"stop_distance_pct":float(100*risk/entry),
            "gain_pct":float(100*(D(current)/D(previous)-1)),"state":"hypothetical"}

def format_candidate(symbol,plan,news_state,*,allow_price_display=False):
    if not isinstance(symbol,str) or not 1<=len(symbol)<=10 or any(x not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-" for x in symbol):raise ValueError("invalid symbol")
    if not plan:return symbol+" | אין תרחיש כניסה תקף; מחקר בלבד."
    lines=[symbol+" | מחקר מדומה בלבד","סיבה: מומנטום ומחזור מסחר מוגבר."]
    if allow_price_display:
        lines.extend([f"מחיר נצפה: ${plan['current']:.2f} | כניסה מותנית: ${plan['entry']:.2f}",
                      f"יעד תרחיש: ${plan['target']:.2f} (+{plan['upside_pct']:.1f}%)",
                      f"סטופ תרחיש: ${plan['stop']:.2f} ({plan['stop_distance_pct']:.1f}% מהכניסה)"])
    else:
        lines.append("מחירים ותרחיש כניסה/יציאה בדוח הפרטי בלבד, בכפוף לזכויות שימוש בנתונים.")
    lines.append("סיכון כולל: טרם אומת; היעד חישובי בלבד.")
    if news_state=="corporate_event":lines.append("אירוע תאגידי אפשרי; כיוון ההשפעה טרם אומת.")
    return "\n".join(lines)

def selftest():
    p=scenario(104,101,99)
    assert p and p["entry"]==104 and p["target"]==110 and p["stop"]==101
    assert scenario(104,99,99) is None
    assert scenario(float("nan"),101,99) is None
    assert scenario(104,104,99) is None
    a=format_candidate("TEST",p,"no_match")
    assert "$" not in a and "לא נמצא" not in a
    b=format_candidate("TEST",p,"corporate_event",allow_price_display=True)
    assert "$110.00" in b and "טרם אומת" in b
    print("PASS: conditional 2R calculation, risk limit and minimized alert formatting")

if __name__=="__main__":selftest()
