const fs = require('fs')

const RUNNER_PATH = '/app/live/runner.js'
const BOOT_PATH = '/app/live/features_v5_boot.js'
const originalReadFileSync = fs.readFileSync.bind(fs)

const oldStartConnect = `  async function startConnect(target) {
    const chats = await client.getChats()
    const list = chats.filter(c=>c.isGroup).sort((a,b)=>(a.name||'').localeCompare(b.name||'','he'))
    if (!list.length) return client.sendMessage(target,'❌ לא נמצאו קבוצות WhatsApp.')
    state={mode:'connect_select',groups:list.map(g=>({id:g.id._serialized,name:g.name||'קבוצה'}))}
    await client.sendMessage(target,['🔗 *חיבור קבוצה*','',...state.groups.map((g,i)=>\`\${i+1}. \${g.name}\`),'','0. חזרה'].join('\\n'))
  }`

const newStartConnect = `  async function startConnect(target) {
    let list = []
    try {
      list = await client.pupPage.evaluate(() => {
        const chats = window.require('WAWebCollections')?.Chat
        if (!chats || typeof chats.getModelsArray !== 'function') return []

        return chats.getModelsArray()
          .map(chat => {
            const id = chat?.id?._serialized || ''
            const isGroup = typeof chat?.id?.isGroup === 'function'
              ? chat.id.isGroup()
              : id.endsWith('@g.us')
            if (!id || !isGroup) return null
            return {
              id,
              name: chat.formattedTitle || chat.name || 'קבוצה'
            }
          })
          .filter(Boolean)
      })
    } catch (err) {
      console.error('❌ שגיאה בקריאת רשימת קבוצות קלה:', err?.message || err)
      return client.sendMessage(target,'❌ לא הצלחתי לקרוא כרגע את רשימת הקבוצות. החיבור נשאר פעיל; נסה שוב בעוד רגע.')
    }

    list = Array.isArray(list)
      ? list.filter(g=>g?.id).sort((a,b)=>(a.name||'').localeCompare(b.name||'','he'))
      : []

    if (!list.length) return client.sendMessage(target,'❌ לא נמצאו קבוצות WhatsApp.')
    state={mode:'connect_select',groups:list.map(g=>({id:g.id,name:g.name||'קבוצה'}))}
    await client.sendMessage(target,['🔗 *חיבור קבוצה*','',...state.groups.map((g,i)=>\`\${i+1}. \${g.name}\`),'','0. חזרה'].join('\\n'))
  }`

const oldFinishConnect = `  async function finishConnect(target,text) {
    if (text==='0') return showMain(target)
    const n=Number(text), list=state.groups||[]
    if (!Number.isInteger(n)||n<1||n>list.length) return client.sendMessage(target,'❌ מספר קבוצה לא תקין.')
    const g=list[n-1], cfg=getConfig()
    if (!(cfg.connectedGroups||[]).some(x=>x.id===g.id)) {
      cfg.connectedGroups.push(g); saveConfig(cfg)
      await client.sendMessage(target,\`✅ הקבוצה *\${g.name}* חוברה להגיזבר.\`)
    } else await client.sendMessage(target,\`ℹ️ הקבוצה *\${g.name}* כבר מחוברת.\`)
    return showMain(target)
  }`

const newFinishConnect = `  async function finishConnect(target,text) {
    if (text==='0') return showMain(target)
    const n=Number(text), list=state.groups||[]
    if (!Number.isInteger(n)||n<1||n>list.length) return client.sendMessage(target,'❌ מספר קבוצה לא תקין.')
    const g=list[n-1], cfg=getConfig()
    if (!(cfg.connectedGroups||[]).some(x=>x.id===g.id)) {
      cfg.connectedGroups.push(g); saveConfig(cfg)
      await client.sendMessage(target,\`✅ הקבוצה *\${g.name}* חוברה להגיזבר.\`)

      const welcomeText = [
        '👋 *ברוכים הבאים, אני הגזבר – הבוט של הקבוצה.*',
        '',
        'המטרה שלי היא לעשות סדר בחובות בין חברי הקבוצה, כדי שתמיד יהיה ברור מי חייב למי.',
        '',
        'אני מאפשר לפתוח חובות, לאשר אותם, לעדכן החזרים ולראות את מצב החובות בצורה מסודרת.',
        '',
        '💰 אני לא שופט, לא גובה כסף ולא לוקח צד — רק דואג שהרישום יהיה ברור והוגן.',
        '',
        'כתבו *„גזבר”* כדי לראות את כל האפשרויות.'
      ].join('\\n')

      try {
        await client.sendMessage(g.id, welcomeText)
      } catch (err) {
        console.error('❌ שליחת הודעת ברוכים הבאים לקבוצה נכשלה:', err?.message || err)
        await client.sendMessage(target,\`⚠️ הקבוצה *\${g.name}* חוברה, אבל הודעת ברוכים הבאים לא נשלחה.\`)
      }
    } else await client.sendMessage(target,\`ℹ️ הקבוצה *\${g.name}* כבר מחוברת.\`)
    return showMain(target)
  }`

fs.readFileSync = function safeGroupListReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  if (String(path) !== RUNNER_PATH) return value

  const wasBuffer = Buffer.isBuffer(value)
  let source = wasBuffer ? value.toString('utf8') : String(value)
  if (!source.includes(oldStartConnect)) {
    throw new Error('Safe group-list patch failed: startConnect marker not found')
  }
  if (!source.includes(oldFinishConnect)) {
    throw new Error('Welcome-message patch failed: finishConnect marker not found')
  }
  source = source.replace(oldStartConnect, newStartConnect)
  source = source.replace(oldFinishConnect, newFinishConnect)
  console.log('✅ SAFE_GROUP_LIST_WITHOUT_GETCHATS_ACTIVE')
  console.log('✅ NEW_GROUP_WELCOME_MESSAGE_ACTIVE')
  return wasBuffer ? Buffer.from(source, 'utf8') : source
}

require(BOOT_PATH)
