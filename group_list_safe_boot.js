const fs = require('fs')

const RUNNER_PATH = '/app/live/runner.js'
const INDEX_PATH = '/app/live/index.js'
const BOOT_PATH = '/app/live/features_v5_boot.js'
const originalReadFileSync = fs.readFileSync.bind(fs)

const oldStartConnect = `  async function startConnect(target) {
    const chats = await client.getChats()
    const list = chats.filter(c=>c.isGroup).sort((a,b)=>(a.name||'').localeCompare(b.name||'','he'))
    if (!list.length) return client.sendMessage(target,'❌ לא נמצאו קבוצות WhatsApp.')
    state={mode:'connect_select',groups:list.map(g=>({id:g.id._serialized,name:g.name||'קבוצה'}))}
    await client.sendMessage(target,['🔗 *חיבור קבוצה*','',...state.groups.map((g,i)=>\`${i+1}. ${g.name}\`),'','0. חזרה'].join('\\n'))
  }`

const newStartConnect = `  async function startConnect(target) {
    state={mode:'main'}
    await client.sendMessage(target,[
      '🔗 *חיבור קבוצה — ללא סריקת WhatsApp*',
      '',
      '1. היכנס לקבוצה שברצונך לחבר.',
      '2. שלח שם בדיוק: *גיזבר חבר קבוצה*',
      '',
      'אם תרצה לשמור שם ברור בממשק המנהל:',
      '*גיזבר חבר קבוצה: שם הקבוצה*',
      '',
      'רק הודעה שנשלחת מהחשבון שלך יכולה לחבר קבוצה.',
      '0. חזרה'
    ].join('\\n'))
  }`

const indexListenerMarker = "client.on('message_create', async msg => {\n  try {"
const safeGroupConnectListener = `function parseSafeGroupConnectCommand(text) {
  const command = normalizedCommand(text)
  const match = command.match(/^(?:גזבר|גיזבר|הגיזבר)\\s+חבר\\s+קבוצה(?:\\s*:\\s*(.+))?$/u)
  if (!match) return null
  const requestedName = match[1] ? match[1].trim().slice(0, 80) : null
  return { requestedName }
}

client.prependListener('message_create', msg => {
  const groupId = groupIdForMessage(msg)
  if (!groupId || !msg?.fromMe) return

  const command = parseSafeGroupConnectCommand(msg.body || '')
  if (!command) return

  let group = config.connectedGroups.find(item => item.id === groupId) || null
  const existed = Boolean(group)
  if (!group) {
    group = {
      id: groupId,
      name: command.requestedName || 'קבוצה חדשה'
    }
    config.connectedGroups.push(group)
  } else if (command.requestedName) {
    group.name = command.requestedName
  }

  saveConfig(config)
  msg.__gizbarGroupConnectHandled = true

  const response = existed
    ? (command.requestedName
        ? '✅ הקבוצה כבר הייתה מחוברת. השם בממשק עודכן ל-*' + group.name + '*.'
        : 'ℹ️ הקבוצה כבר מחוברת להגיזבר.')
    : '✅ הקבוצה *' + group.name + '* חוברה להגיזבר.'

  void client.sendMessage(groupId, response).catch(err => {
    console.error('❌ שגיאה באישור חיבור קבוצה:', err?.message || err)
  })
})

`

fs.readFileSync = function safeGroupConnectReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  const filename = String(path)
  if (![RUNNER_PATH, INDEX_PATH].includes(filename)) return value

  const wasBuffer = Buffer.isBuffer(value)
  let source = wasBuffer ? value.toString('utf8') : String(value)

  if (filename === RUNNER_PATH) {
    if (!source.includes(oldStartConnect)) {
      throw new Error('Safe group-connect patch failed: startConnect marker not found')
    }
    source = source.replace(oldStartConnect, newStartConnect)
    console.log('✅ SAFE_GROUP_CONNECT_NO_CHAT_SCAN_ACTIVE')
  }

  if (filename === INDEX_PATH) {
    if (!source.includes(indexListenerMarker)) {
      throw new Error('Safe group-connect patch failed: index listener marker not found')
    }
    source = source.replace(indexListenerMarker, safeGroupConnectListener + indexListenerMarker)
    console.log('✅ SAFE_GROUP_SELF_ACTIVATION_ACTIVE')
  }

  return wasBuffer ? Buffer.from(source, 'utf8') : source
}

process.on('uncaughtExceptionMonitor', err => {
  console.error('💥 UNCAUGHT_EXCEPTION:', err?.stack || err)
})

process.on('warning', warning => {
  console.error('⚠️ NODE_WARNING:', warning?.stack || warning)
})

require(BOOT_PATH)
