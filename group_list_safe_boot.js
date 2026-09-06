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

fs.readFileSync = function safeGroupListReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  if (String(path) !== RUNNER_PATH) return value

  const wasBuffer = Buffer.isBuffer(value)
  let source = wasBuffer ? value.toString('utf8') : String(value)
  if (!source.includes(oldStartConnect)) {
    throw new Error('Safe group-list patch failed: startConnect marker not found')
  }
  source = source.replace(oldStartConnect, newStartConnect)
  console.log('✅ SAFE_GROUP_LIST_WITHOUT_GETCHATS_ACTIVE')
  return wasBuffer ? Buffer.from(source, 'utf8') : source
}

require(BOOT_PATH)
