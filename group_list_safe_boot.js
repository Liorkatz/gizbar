const fs = require('fs')
const Module = require('module')

const RUNNER_PATH = '/app/live/runner.js'
const INDEX_PATH = '/app/live/index.js'
const BOOT_PATH = '/app/live/features_v5_boot.js'
const originalReadFileSync = fs.readFileSync.bind(fs)
const originalJsLoader = Module._extensions['.js']

const oldStartConnect = [
  "  async function startConnect(target) {",
  "    const chats = await client.getChats()",
  "    const list = chats.filter(c=>c.isGroup).sort((a,b)=>(a.name||'').localeCompare(b.name||'','he'))",
  "    if (!list.length) return client.sendMessage(target,'❌ לא נמצאו קבוצות WhatsApp.')",
  "    state={mode:'connect_select',groups:list.map(g=>({id:g.id._serialized,name:g.name||'קבוצה'}))}",
  "    await client.sendMessage(target,['🔗 *חיבור קבוצה*','',...state.groups.map((g,i)=>`${i+1}. ${g.name}`),'','0. חזרה'].join('\\n'))",
  "  }"
].join('\n')

const newStartConnect = [
  "  async function startConnect(target) {",
  "    state={mode:'main'}",
  "    await client.sendMessage(target,[",
  "      '🔗 *חיבור קבוצה — ללא סריקת WhatsApp*',",
  "      '',",
  "      '1. היכנס לקבוצה שברצונך לחבר.',",
  "      '2. שלח שם בדיוק: *גיזבר חבר קבוצה*',",
  "      '',",
  "      'אם תרצה לשמור שם ברור בממשק המנהל:',",
  "      '*גיזבר חבר קבוצה: שם הקבוצה*',",
  "      '',",
  "      'רק הודעה שנשלחת מהחשבון שלך יכולה לחבר קבוצה.',",
  "      '0. חזרה'",
  "    ].join('\\n'))",
  "  }"
].join('\n')

const oldSelfTarget = [
  "  function selfTarget(msg) {",
  "    if (!msg?.fromMe) return null",
  "    const me = client.info?.wid?._serialized",
  "    if (!me) return null",
  "    const { from, to } = msg",
  "    const remote = msg.id?.remote",
  "    if (from === me && to === me && remote === me) return me",
  "    if (from === me && typeof to === 'string' && to.endsWith('@lid') && remote === to) return to",
  "    if (typeof from === 'string' && from.endsWith('@lid') && to === from && remote === from) return from",
  "    return null",
  "  }"
].join('\n')

const newSelfTarget = [
  "  function selfTarget(msg) {",
  "    if (!msg?.fromMe) return null",
  "",
  "    const cfg = getConfig() || {}",
  "    const me = client.info?.wid?._serialized || null",
  "    const { from, to } = msg",
  "    const remote = msg.id?.remote || null",
  "    const knownTargets = [...new Set([",
  "      cfg.adminSelfId,",
  "      cfg.lastStartupNotice?.target,",
  "      me",
  "    ].filter(Boolean))]",
  "",
  "    for (const target of knownTargets) {",
  "      if (remote === target && to === target) return target",
  "      if (from === target && to === target && (!remote || remote === target)) return target",
  "    }",
  "",
  "    if (typeof from === 'string' && from.endsWith('@lid') && to === from && remote === from) return from",
  "    return null",
  "  }"
].join('\n')

const indexListenerMarker = "client.on('message_create', async msg => {\n  try {"
const startupEchoMarker = [
  "          const messageId = echoed?.id?._serialized || sent?.id?._serialized || null",
  "          const verified = Boolean(echoed?.fromMe)"
].join('\n')
const startupEchoReplacement = [
  "          const messageId = echoed?.id?._serialized || sent?.id?._serialized || null",
  "          const verified = Boolean(echoed?.fromMe)",
  "          const echoedSelfId = echoed?.id?.remote || null",
  "          if (verified && echoedSelfId && !isGroupChatId(echoedSelfId)) {",
  "            rememberSelfId(echoedSelfId)",
  "          }"
].join('\n')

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

function patchRunnerSource(source) {
  if (!source.includes(oldStartConnect)) {
    throw new Error('Safe group-connect patch failed: startConnect marker not found')
  }
  if (!source.includes(oldSelfTarget)) {
    throw new Error('Safe self-chat patch failed: selfTarget marker not found')
  }

  source = source.replace(oldStartConnect, newStartConnect)
  source = source.replace(oldSelfTarget, newSelfTarget)
  console.log('✅ SAFE_GROUP_CONNECT_NO_CHAT_SCAN_ACTIVE')
  console.log('✅ SAFE_SELF_CHAT_ROUTING_ACTIVE')
  return source
}

Module._extensions['.js'] = function gizbarSafeJsLoader(mod, filename) {
  if (filename === RUNNER_PATH) {
    const source = originalReadFileSync(filename, 'utf8')
    mod._compile(patchRunnerSource(source), filename)
    return
  }
  return originalJsLoader(mod, filename)
}

fs.readFileSync = function safeGroupConnectReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  const filename = String(path)
  if (filename !== INDEX_PATH) return value

  const wasBuffer = Buffer.isBuffer(value)
  let source = wasBuffer ? value.toString('utf8') : String(value)

  if (!source.includes(indexListenerMarker)) {
    throw new Error('Safe group-connect patch failed: index listener marker not found')
  }
  if (!source.includes(startupEchoMarker)) {
    throw new Error('Safe self-chat patch failed: startup echo marker not found')
  }

  source = source.replace(startupEchoMarker, startupEchoReplacement)
  source = source.replace(indexListenerMarker, safeGroupConnectListener + indexListenerMarker)
  console.log('✅ SAFE_GROUP_SELF_ACTIVATION_ACTIVE')
  console.log('✅ SAFE_STARTUP_SELF_ID_CAPTURE_ACTIVE')

  return wasBuffer ? Buffer.from(source, 'utf8') : source
}

process.on('uncaughtExceptionMonitor', err => {
  console.error('💥 UNCAUGHT_EXCEPTION:', err?.stack || err)
})

process.on('warning', warning => {
  console.error('⚠️ NODE_WARNING:', warning?.stack || warning)
})

require(BOOT_PATH)
