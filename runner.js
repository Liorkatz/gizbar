const fs = require('fs')
const Module = require('module')

const INDEX_PATH = '/app/live/index.js'

function installAdminPanel(ctx) {
  const {
    client, getLedger, saveLedger, getConfig, saveConfig,
    nextLedgerId, addHistory, debtKindText,
    saveObligation, applyReturn
  } = ctx

  let state = { mode: 'main' }
  let sortMode = 'group'

  const norm = text => (text || '')
    .replace(/\u00a0/gu, ' ')
    .trim()
    .replace(/\s+/gu, ' ')
    .replace(/[!?.,;:]+$/u, '')
    .trim()

  function selfTarget(msg) {
    if (!msg?.fromMe) return null
    const me = client.info?.wid?._serialized
    if (!me) return null

    const { from, to, author } = msg
    const remote = msg.id?.remote

    // Normal Message Yourself chat: all message endpoints are our own WhatsApp ID.
    if (from === me && to === me && remote === me) return me

    // WhatsApp may represent Message Yourself with an @lid ID. Do not treat every
    // outbound @lid chat as self-chat: a new/unsaved contact can also use @lid.
    // For a real self LID message, whatsapp-web.js reports the LID as both the
    // remote chat and author.
    if (
      from === me &&
      typeof to === 'string' &&
      to.endsWith('@lid') &&
      remote === to &&
      author === to
    ) return to

    return null
  }

  const groups = () => getConfig().connectedGroups || []
  const groupName = id => groups().find(g => g.id === id)?.name || id || 'קבוצה'
  const statusText = s => ({active:'פתוח',returned:'הוחזר',deleted:'נמחק',admin_deleted:'נמחק ע״י מנהל',pending:'ממתין',approved:'אושר',rejected:'נדחה',cancelled:'בוטל'})[s] || s
  const kindText = item => `${item.quantity} ${debtKindText(item.kind, item.quantity)}`
  const filterGroup = (items, gid) => gid ? items.filter(x => x.groupId === gid) : items

  function sortDebts(items) {
    const a = [...items]
    const t = (x,y) => String(x||'').localeCompare(String(y||''),'he')
    if (sortMode === 'debtor') return a.sort((x,y)=>t(x.debtorName,y.debtorName)||x.id-y.id)
    if (sortMode === 'creditor') return a.sort((x,y)=>t(x.creditorName,y.creditorName)||x.id-y.id)
    if (sortMode === 'kind') return a.sort((x,y)=>t(x.kind,y.kind)||x.id-y.id)
    if (sortMode === 'newest') return a.sort((x,y)=>y.id-x.id)
    if (sortMode === 'oldest') return a.sort((x,y)=>x.id-y.id)
    return a.sort((x,y)=>t(groupName(x.groupId),groupName(y.groupId))||x.id-y.id)
  }

  async function sendChunks(target, title, lines, footer='') {
    let buf = title ? `${title}\n` : ''
    for (const line of lines) {
      if ((buf + line).length > 3200) {
        await client.sendMessage(target, buf.trim())
        buf = ''
      }
      buf += `${line}\n`
    }
    if (footer) buf += `\n${footer}`
    if (buf.trim()) await client.sendMessage(target, buf.trim())
  }

  function menuText() {
    return [
      '💼 *ניהול הגיזבר*','',
      '1. 🔗 חיבור קבוצה',
      '2. 👥 קבוצות מחוברות',
      '3. 📊 חובות פתוחים',
      '4. ⏳ אישורים ממתינים',
      '5. 📜 היסטוריה',
      '6. 🛠️ ניהול חובות',
      '7. ❓ עזרה',
      '8. 🗄️ חובות סגורים / שנמחקו',
      '9. 📈 תמונת מצב','',
      '0. תפריט ראשי'
    ].join('\n')
  }

  async function showMain(target) {
    state = {mode:'main'}
    await client.sendMessage(target, menuText())
  }

  async function chooseGroup(target, action, label, allowAll=true) {
    const gs = groups()
    if (!gs.length) return client.sendMessage(target,'❌ אין קבוצות מחוברות.')
    state = {mode:'select_group',action,allowAll}
    const lines = gs.map((g,i)=>`${i+1}. ${g.name||'קבוצה'}`)
    if (allowAll) lines.push('0. כל הקבוצות')
    await client.sendMessage(target,[`👥 *${label}*`,'',...lines,'','בחר קבוצה.'].join('\n'))
  }

  async function showConnected(target) {
    const gs=groups()
    if (!gs.length) await client.sendMessage(target,'אין קבוצות מחוברות.')
    else await client.sendMessage(target,['👥 *קבוצות מחוברות*','',...gs.map((g,i)=>`${i+1}. ${g.name}`),'','0. חזרה'].join('\n'))
    state={mode:'connected'}
  }

  async function startConnect(target) {
    const chats = await client.getChats()
    const list = chats.filter(c=>c.isGroup).sort((a,b)=>(a.name||'').localeCompare(b.name||'','he'))
    if (!list.length) return client.sendMessage(target,'❌ לא נמצאו קבוצות WhatsApp.')
    state={mode:'connect_select',groups:list.map(g=>({id:g.id._serialized,name:g.name||'קבוצה'}))}
    await client.sendMessage(target,['🔗 *חיבור קבוצה*','',...state.groups.map((g,i)=>`${i+1}. ${g.name}`),'','0. חזרה'].join('\n'))
  }

  async function finishConnect(target,text) {
    if (text==='0') return showMain(target)
    const n=Number(text), list=state.groups||[]
    if (!Number.isInteger(n)||n<1||n>list.length) return client.sendMessage(target,'❌ מספר קבוצה לא תקין.')
    const g=list[n-1], cfg=getConfig()
    if (!(cfg.connectedGroups||[]).some(x=>x.id===g.id)) {
      cfg.connectedGroups.push(g); saveConfig(cfg)
      await client.sendMessage(target,`✅ הקבוצה *${g.name}* חוברה להגיזבר.`)
    } else await client.sendMessage(target,`ℹ️ הקבוצה *${g.name}* כבר מחוברת.`)
    return showMain(target)
  }

  function debtLine(x,includeGroup=true) {
    const g=includeGroup?`[${groupName(x.groupId)}] `:''
    return `#${x.id} ${g}${x.debtorName} → ${x.creditorName}: ${kindText(x)}`
  }

  async function showActive(target,gid=null) {
    const items=sortDebts(filterGroup(getLedger().obligations.filter(x=>x.status==='active'&&x.quantity>0),gid))
    if (!items.length) {
      await client.sendMessage(target,'✅ אין חובות פתוחים בטווח שנבחר.')
      state={mode:'active',gid}; return
    }
    await sendChunks(target,'📊 *חובות פתוחים*',items.map(x=>debtLine(x,!gid)),
      `מיון: *${sortMode}*\nפקודות: *מחק #* | *הקפץ #* | *מיון*\n0. חזרה`)
    state={mode:'active',gid}
  }

  async function showClosed(target,gid=null) {
    const items=sortDebts(filterGroup(getLedger().obligations.filter(x=>x.status!=='active'||x.quantity<=0),gid))
    if (!items.length) {
      await client.sendMessage(target,'אין חובות סגורים או שנמחקו בטווח שנבחר.')
      state={mode:'closed',gid}; return
    }
    await sendChunks(target,'🗄️ *חובות סגורים / שנמחקו*',
      items.map(x=>`${debtLine(x,!gid)} — ${statusText(x.status)}`),
      'פקודה: *חדש #*\n0. חזרה')
    state={mode:'closed',gid}
  }

  async function showPending(target,gid=null) {
    const items=filterGroup(getLedger().pending.filter(x=>x.status==='pending'),gid).sort((a,b)=>a.id-b.id)
    if (!items.length) {
      await client.sendMessage(target,'✅ אין אישורים ממתינים בטווח שנבחר.')
      state={mode:'pending',gid}; return
    }
    const lines=items.map(x=>{
      const g=gid?'':`[${groupName(x.groupId)}] `
      const d=x.action==='return'
        ? `${x.debtorName} → ${x.creditorName}: החזרת ${x.kind}`
        : `${x.debtorName} → ${x.creditorName}: ${x.quantity} ${debtKindText(x.kind,x.quantity)}`
      return `P#${x.id} ${g}${d}`
    })
    await sendChunks(target,'⏳ *אישורים ממתינים*',lines,
      'פעולות: *הקפץ P#* | *אשר P#* | *דחה P#*\n0. חזרה')
    state={mode:'pending',gid}
  }

  async function showHistory(target,gid=null) {
    const map={created:'נוצר חוב',approval_requested:'בקשת אישור',approved:'אושר',rejected:'נדחה',returned:'הוחזר',deleted:'נמחק',admin_deleted:'נמחק ע״י מנהל',admin_bulk_deleted:'מחיקה מרוכזת',reopened:'חודש',reminded:'הוקפץ',pending_reminded:'בקשה הוקפצה',admin_approved:'אושר ע״י מנהל',admin_rejected:'נדחה ע״י מנהל'}
    const items=filterGroup(getLedger().history,gid).slice().sort((a,b)=>(b.id||0)-(a.id||0)).slice(0,40)
    const lines=items.map(x=>{
      const g=gid?'':`[${groupName(x.groupId)}] `
      const ref=x.obligationId?` חוב #${x.obligationId}`:x.pendingId?` בקשה P#${x.pendingId}`:''
      return `${g}${map[x.event]||x.event}${ref}`
    })
    await sendChunks(target,'📜 *40 הפעולות האחרונות*',lines.length?lines:['אין היסטוריה.'],'0. חזרה')
    state={mode:'history',gid}
  }

  async function showDashboard(target) {
    const l=getLedger(), active=l.obligations.filter(x=>x.status==='active'&&x.quantity>0), pending=l.pending.filter(x=>x.status==='pending')
    const full=active.filter(x=>x.kind==='מלאה').reduce((s,x)=>s+x.quantity,0)
    const reduced=active.filter(x=>x.kind==='מצומצמת').reduce((s,x)=>s+x.quantity,0)
    const pairs=new Map()
    for (const x of active) {
      const k=`${x.groupId}|${x.debtorName}|${x.creditorName}`
      const r=pairs.get(k)||{groupId:x.groupId,d:x.debtorName,c:x.creditorName,f:0,r:0}
      if (x.kind==='מלאה') r.f+=x.quantity; else r.r+=x.quantity
      pairs.set(k,r)
    }
    const lines=[`חובות פתוחים: *${active.length}*`,`אישורים ממתינים: *${pending.length}*`,`סה״כ מלאות: *${full}*`,`סה״כ מצומצמות: *${reduced}*`,'','*מי חייב למי:*',
      ...[...pairs.values()].map(x=>`[${groupName(x.groupId)}] ${x.d} → ${x.c}: ${x.f} מלאות, ${x.r} מצומצמות`)]
    await sendChunks(target,'📈 *תמונת מצב*',lines,'0. חזרה')
    state={mode:'dashboard'}
  }

  async function managementMenu(target,gid=null) {
    state={mode:'management',gid}
    await client.sendMessage(target,[
      `🛠️ *ניהול חובות — ${gid?groupName(gid):'כל הקבוצות'}*`,'',
      '1. חובות פתוחים','2. סגורים / שנמחקו','3. מחק חוב','4. חדש חוב','5. הקפץ חוב',
      '6. מחק את כל החובות הפתוחים','7. אישורים ממתינים','8. מיון','9. החלף קבוצה','','0. חזרה'
    ].join('\n'))
  }

  async function sortMenu(target,back) {
    state={mode:'sort',back}
    await client.sendMessage(target,['↕️ *מיון*','1. לפי קבוצה','2. לפי חייב','3. לפי זכאי','4. לפי סוג','5. החדשים קודם','6. הישנים קודם','','0. חזרה'].join('\n'))
  }

  const findDebt=id=>getLedger().obligations.find(x=>x.id===Number(id))
  const findPending=id=>getLedger().pending.find(x=>x.id===Number(id))

  function originalQuantity(item) {
    if (item.quantity>0) return item.quantity
    const n=getLedger().history.filter(h=>h.event==='returned'&&h.obligationId===item.id).reduce((s,h)=>s+(Number(h.quantity)||1),0)
    return Math.max(1,n)
  }

  async function deleteDebt(target,id) {
    const x=findDebt(id)
    if (!x) return client.sendMessage(target,`❌ לא נמצא חוב #${id}.`)
    if (x.status!=='active'||x.quantity<=0) return client.sendMessage(target,`ℹ️ חוב #${id} כבר אינו פתוח.`)
    x.status='admin_deleted'; x.deletedAt=new Date().toISOString(); x.deletedBy='admin'
    addHistory('admin_deleted',{obligationId:x.id,groupId:x.groupId,actorId:'admin'}); saveLedger()
    await client.sendMessage(target,`🗑️ חוב #${id} נמחק. ההיסטוריה נשמרה וניתן לחדש אותו.`)
  }

  async function reopenDebt(target,id) {
    const x=findDebt(id)
    if (!x) return client.sendMessage(target,`❌ לא נמצא חוב #${id}.`)
    if (x.status==='active'&&x.quantity>0) return client.sendMessage(target,`ℹ️ חוב #${id} כבר פתוח.`)
    x.quantity=originalQuantity(x); x.status='active'; x.reopenedAt=new Date().toISOString()
    delete x.closedAt; delete x.deletedAt; delete x.deletedBy
    addHistory('reopened',{obligationId:x.id,groupId:x.groupId,actorId:'admin',quantity:x.quantity}); saveLedger()
    await client.sendMessage(target,`♻️ חוב #${id} חודש: ${x.debtorName} → ${x.creditorName}, ${kindText(x)}.`)
  }

  async function bumpDebt(target,id) {
    const x=findDebt(id)
    if (!x) return client.sendMessage(target,`❌ לא נמצא חוב #${id}.`)
    if (x.status!=='active'||x.quantity<=0) return client.sendMessage(target,`❌ חוב #${id} אינו פתוח.`)
    await client.sendMessage(x.groupId,['🔔 *תזכורת לחוב פתוח*',`${x.debtorName} חייב ל${x.creditorName} ${kindText(x)}.`,`#${x.id}`].join('\n'))
    addHistory('reminded',{obligationId:x.id,groupId:x.groupId,actorId:'admin'}); saveLedger()
    await client.sendMessage(target,`✅ חוב #${id} הוקפץ בקבוצה *${groupName(x.groupId)}*.`)
  }

  async function bumpPending(target,id) {
    const x=findPending(id)
    if (!x) return client.sendMessage(target,`❌ לא נמצאה בקשה P#${id}.`)
    if (x.status!=='pending') return client.sendMessage(target,`ℹ️ בקשה P#${id} כבר ${statusText(x.status)}.`)
    const detail=x.action==='return'
      ? `${x.debtorName} החזיר ${x.kind} ל${x.creditorName}.`
      : `${x.debtorName} חייב ל${x.creditorName} ${x.quantity} ${debtKindText(x.kind,x.quantity)}.`
    const sent=await client.sendMessage(x.groupId,['⏳ *תזכורת — ממתין לאישור*',detail,'','1. מאשר','2. דוחה','','אפשר גם Reply להודעה הזו ולכתוב *מאשר* או *דוחה*.'].join('\n'))
    if (sent?.id?._serialized) x.approvalMessageId=sent.id._serialized
    addHistory('pending_reminded',{pendingId:x.id,groupId:x.groupId,actorId:'admin'}); saveLedger()
    await client.sendMessage(target,`✅ בקשה P#${id} הוקפצה בקבוצה *${groupName(x.groupId)}*.`)
  }

  async function forceApprove(target,id) {
    const p=findPending(id)
    if (!p) return client.sendMessage(target,`❌ לא נמצאה בקשה P#${id}.`)
    if (p.status!=='pending') return client.sendMessage(target,`ℹ️ בקשה P#${id} כבר ${statusText(p.status)}.`)
    p.status='approved'; p.resolvedAt=new Date().toISOString(); p.resolvedBy='admin'
    if (p.action==='create') {
      const o=saveObligation({groupId:p.groupId,debtorId:p.debtorId,debtorName:p.debtorName,creditorId:p.creditorId,creditorName:p.creditorName,quantity:p.quantity,kind:p.kind,createdBy:p.requestedBy})
      addHistory('admin_approved',{pendingId:p.id,obligationId:o.id,groupId:p.groupId,actorId:'admin'}); saveLedger()
      await client.sendMessage(target,`✅ בקשה P#${id} אושרה כמנהל ונוצר חוב #${o.id}.`)
    } else {
      const o=applyReturn(p,'admin')
      addHistory('admin_approved',{pendingId:p.id,obligationId:o?.id||null,groupId:p.groupId,actorId:'admin'}); saveLedger()
      await client.sendMessage(target,o?`✅ בקשה P#${id} אושרה כמנהל וההחזרה נרשמה.`:`⚠️ הבקשה אושרה, אבל החוב כבר לא נמצא.`)
    }
  }

  async function forceReject(target,id) {
    const p=findPending(id)
    if (!p) return client.sendMessage(target,`❌ לא נמצאה בקשה P#${id}.`)
    if (p.status!=='pending') return client.sendMessage(target,`ℹ️ בקשה P#${id} כבר ${statusText(p.status)}.`)
    p.status='rejected'; p.resolvedAt=new Date().toISOString(); p.resolvedBy='admin'
    addHistory('admin_rejected',{pendingId:p.id,groupId:p.groupId,actorId:'admin'}); saveLedger()
    await client.sendMessage(target,`❌ בקשה P#${id} נדחתה/בוטלה ע״י מנהל.`)
  }

  async function bulkDelete(target,gid) {
    const l=getLedger()
    const debts=l.obligations.filter(x=>x.status==='active'&&x.quantity>0&&(!gid||x.groupId===gid))
    const pend=l.pending.filter(x=>x.status==='pending'&&(!gid||x.groupId===gid))
    for (const x of debts) {
      x.status='admin_deleted'; x.deletedAt=new Date().toISOString(); x.deletedBy='admin'
      addHistory('admin_bulk_deleted',{obligationId:x.id,groupId:x.groupId,actorId:'admin'})
    }
    for (const p of pend) {
      p.status='cancelled'; p.resolvedAt=new Date().toISOString(); p.resolvedBy='admin'
      addHistory('admin_rejected',{pendingId:p.id,groupId:p.groupId,actorId:'admin'})
    }
    saveLedger()
    await client.sendMessage(target,`💥 נמחקו ${debts.length} חובות פתוחים ובוטלו ${pend.length} אישורים ממתינים. ההיסטוריה נשמרה.`)
  }

  async function runAction(target,action,gid) {
    if (action==='active') return showActive(target,gid)
    if (action==='pending') return showPending(target,gid)
    if (action==='history') return showHistory(target,gid)
    if (action==='closed') return showClosed(target,gid)
    if (action==='management') return managementMenu(target,gid)
  }

  async function handleGroupChoice(target,text) {
    const gs=groups(), n=Number(text)
    if (!Number.isInteger(n)) return client.sendMessage(target,'❌ שלח מספר קבוצה.')
    const {action,allowAll}=state
    if (n===0&&allowAll) return runAction(target,action,null)
    if (n<1||n>gs.length) return client.sendMessage(target,'❌ מספר קבוצה לא תקין.')
    return runAction(target,action,gs[n-1].id)
  }

  function commandId(text,verb) {
    const m=text.match(new RegExp(`^${verb}\\s+#?(\\d+)$`,'u'))
    return m?Number(m[1]):null
  }

  async function help(target) {
    await client.sendMessage(target,[
      '❓ *עזרה — ניהול הגיזבר*','',
      '• *חובות* — מי חייב למי.',
      '• *אישורים* — בקשות שלא אושרו.',
      '• *מחק #* — מחיקת חוב בשקט.',
      '• *חדש #* — חידוש חוב שנסגר/נמחק.',
      '• *הקפץ #* — תזכורת לחוב בקבוצה.',
      '• *הקפץ P#* — בקשת אישור מחדש.',
      '• *אשר P#* / *דחה P#* — טיפול מנהל.',
      '• *מיון* — שינוי סדר התצוגה.',
      '• מחיקה מרוכזת דורשת אישור מפורש *מחק הכל*.',
      '',
      'רק פעולת הקפצה שולחת הודעה לקבוצה; שאר הניהול נשאר בפרטי.'
    ].join('\n'))
    state={mode:'help'}
  }

  async function handle(target,msg) {
    const text=norm(msg.body)
    if (!text) return false

    if (['גזבר','גיזבר','ניהול הגיזבר','תפריט'].includes(text)) return showMain(target),true
    if (text==='חובות') return chooseGroup(target,'active','חובות פתוחים',true),true
    if (text==='אישורים') return chooseGroup(target,'pending','אישורים ממתינים',true),true
    if (text==='היסטוריה') return chooseGroup(target,'history','היסטוריה',true),true
    if (['ניהול','ניהול חובות'].includes(text)) return chooseGroup(target,'management','ניהול חובות',true),true
    if (text==='סגורים') return chooseGroup(target,'closed','חובות סגורים',true),true
    if (['מצב','תמונת מצב'].includes(text)) return showDashboard(target),true

    const d=commandId(text,'מחק'); if (d!==null) return deleteDebt(target,d),true
    const r=commandId(text,'חדש'); if (r!==null) return reopenDebt(target,r),true
    const b=text.match(/^הקפץ\s+P#?(\d+)$/u); if (b) return bumpPending(target,Number(b[1])),true
    const bd=commandId(text,'הקפץ'); if (bd!==null) return bumpDebt(target,bd),true
    const ap=text.match(/^אשר\s+P#?(\d+)$/u); if (ap) return forceApprove(target,Number(ap[1])),true
    const rp=text.match(/^דחה\s+P#?(\d+)$/u); if (rp) return forceReject(target,Number(rp[1])),true

    if (state.mode==='connect_select') return finishConnect(target,text),true
    if (state.mode==='select_group') return handleGroupChoice(target,text),true

    if (state.mode==='sort') {
      const modes={'1':'group','2':'debtor','3':'creditor','4':'kind','5':'newest','6':'oldest'}
      if (text==='0') {
        const back=state.back||{mode:'main'}
        if (back.mode==='management') return managementMenu(target,back.gid),true
        if (back.mode==='active') return showActive(target,back.gid),true
        return showMain(target),true
      }
      if (!modes[text]) return client.sendMessage(target,'❌ בחר 1–6 או 0.'),true
      sortMode=modes[text]
      const back=state.back||{mode:'main'}
      await client.sendMessage(target,`✅ המיון שונה ל-*${sortMode}*.`)
      if (back.mode==='active') return showActive(target,back.gid),true
      return managementMenu(target,back.gid),true
    }

    if (state.mode==='confirm_bulk') {
      if (text==='מחק הכל') {
        const gid=state.gid; await bulkDelete(target,gid); await showMain(target); return true
      }
      if (text==='0'||text==='ביטול') return managementMenu(target,state.gid),true
      return client.sendMessage(target,'כדי לבצע כתוב בדיוק *מחק הכל*. 0 לביטול.'),true
    }

    if (['await_delete','await_reopen','await_bump'].includes(state.mode)) {
      if (text==='0') return managementMenu(target,state.gid),true
      const id=Number(text.replace(/^#/,''))
      if (!Number.isInteger(id)) return client.sendMessage(target,'❌ שלח מספר חוב בלבד.'),true
      const mode=state.mode, gid=state.gid
      if (mode==='await_delete') await deleteDebt(target,id)
      if (mode==='await_reopen') await reopenDebt(target,id)
      if (mode==='await_bump') await bumpDebt(target,id)
      return managementMenu(target,gid),true
    }

    if (state.mode==='management') {
      const gid=state.gid
      if (text==='0') return showMain(target),true
      if (text==='1') return showActive(target,gid),true
      if (text==='2') return showClosed(target,gid),true
      if (text==='3') { state={mode:'await_delete',gid}; await client.sendMessage(target,'🗑️ שלח מספר חוב למחיקה. 0 לביטול.'); return true }
      if (text==='4') { state={mode:'await_reopen',gid}; await client.sendMessage(target,'♻️ שלח מספר חוב לחידוש. 0 לביטול.'); return true }
      if (text==='5') { state={mode:'await_bump',gid}; await client.sendMessage(target,'🔔 שלח מספר חוב להקפצה. 0 לביטול.'); return true }
      if (text==='6') {
        state={mode:'confirm_bulk',gid}
        await client.sendMessage(target,[`⚠️ מחיקת כל החובות הפתוחים וביטול אישורים ב-*${gid?groupName(gid):'כל הקבוצות'}*.`,'ההיסטוריה תישמר.','','לאישור כתוב: *מחק הכל*','0. ביטול'].join('\n'))
        return true
      }
      if (text==='7') return showPending(target,gid),true
      if (text==='8') return sortMenu(target,{mode:'management',gid}),true
      if (text==='9') return chooseGroup(target,'management','בחר קבוצה לניהול',true),true
      return client.sendMessage(target,'❌ בחר אפשרות 0–9.'),true
    }

    if (state.mode==='active') {
      if (text==='0') return showMain(target),true
      if (text==='מיון') return sortMenu(target,{mode:'active',gid:state.gid}),true
      return true
    }

    if (['closed','pending','history','dashboard','connected','help'].includes(state.mode)) {
      if (text==='0') return showMain(target),true
      return true
    }

    if (state.mode==='main') {
      if (text==='1') return startConnect(target),true
      if (text==='2') return showConnected(target),true
      if (text==='3') return chooseGroup(target,'active','חובות פתוחים',true),true
      if (text==='4') return chooseGroup(target,'pending','אישורים ממתינים',true),true
      if (text==='5') return chooseGroup(target,'history','היסטוריה',true),true
      if (text==='6') return chooseGroup(target,'management','ניהול חובות',true),true
      if (text==='7') return help(target),true
      if (text==='8') return chooseGroup(target,'closed','חובות סגורים / שנמחקו',true),true
      if (text==='9') return showDashboard(target),true
      if (text==='0') return showMain(target),true
    }
    return false
  }

  client.prependListener('message_create', msg => {
    const target=selfTarget(msg)
    if (!target) return
    const text=norm(msg.body)
    const candidate =
      state.mode!=='main' ||
      ['גזבר','גיזבר','ניהול הגיזבר','תפריט','חובות','אישורים','היסטוריה','ניהול','ניהול חובות','סגורים','מצב','תמונת מצב'].includes(text) ||
      /^(?:מחק|חדש|הקפץ|אשר|דחה)\s+/u.test(text) ||
      /^[0-9]$/.test(text)
    if (!candidate) return
    msg.__gizbarAdminHandled=true
    void handle(target,msg).catch(err=>{
      console.error('❌ שגיאת פאנל מנהל:',err)
      void client.sendMessage(target,`❌ שגיאת ניהול: ${err?.message||err}`).catch(()=>{})
    })
  })
}

global.__GIZBAR_INSTALL_ADMIN_PANEL__ = installAdminPanel

let source=fs.readFileSync(INDEX_PATH,'utf8')
const needle="client.on('message_create', async msg => {\n  try {"
if (!source.includes(needle)) throw new Error('Cannot install admin panel: hook not found')

const install=`global.__GIZBAR_INSTALL_ADMIN_PANEL__({
  client,
  getLedger: () => ledger,
  saveLedger,
  getConfig: () => config,
  saveConfig,
  nextLedgerId,
  addHistory,
  debtKindText,
  saveObligation,
  applyReturn
})

`

source=source.replace(needle,`${install}client.on('message_create', async msg => {
  if (msg?.__gizbarAdminHandled) return
  try {`)

const mod=new Module(INDEX_PATH,module)
mod.filename=INDEX_PATH
mod.paths=Module._nodeModulePaths('/app/live')
mod._compile(source,INDEX_PATH)
