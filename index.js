const { Client, LocalAuth } = require('whatsapp-web.js')
const qrcode = require('qrcode-terminal')
const fs = require('fs')
const crypto = require('crypto')

const DATA_DIR = '/app/data'
const CONFIG_FILE = `${DATA_DIR}/config.json`
const DIAG_MARKER = 'GIZBAR-NOTIFY-RETRY-2026-09-03'

fs.mkdirSync(DATA_DIR, { recursive: true })

function loadConfig() {
  try {
    const parsed = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'))
    return {
      connectedGroups: Array.isArray(parsed.connectedGroups) ? parsed.connectedGroups : [],
      adminSelfId: typeof parsed.adminSelfId === 'string' ? parsed.adminSelfId : null
    }
  } catch {
    return { connectedGroups: [], adminSelfId: null }
  }
}

function saveConfig(config) {
  const tmp = `${CONFIG_FILE}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(config, null, 2), { mode: 0o600 })
  fs.renameSync(tmp, CONFIG_FILE)
}

function currentCodeHash() {
  try {
    return crypto.createHash('sha256').update(fs.readFileSync(__filename)).digest('hex')
  } catch {
    return null
  }
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

let config = loadConfig()
let pendingGroupSelection = null
let restartScheduled = false
let startupNoticeSent = false
let codeHash = currentCodeHash()

function rememberSelfId(selfId) {
  if (!selfId || config.adminSelfId === selfId) return
  config.adminSelfId = selfId
  saveConfig(config)
  console.log('💾 נשמר יעד Message Yourself לעדכוני מערכת.')
}

// Restart only when the actual file contents changed, not merely its mtime.
fs.watchFile(__filename, { interval: 3000 }, () => {
  if (restartScheduled) return

  const nextHash = currentCodeHash()
  if (!nextHash || nextHash === codeHash) return

  codeHash = nextHash
  restartScheduled = true
  console.log('🔄 זוהה עדכון קוד אמיתי. מפעיל מחדש את הגיזבר...')
  setTimeout(() => process.exit(0), 1000)
})

const client = new Client({
  authStrategy: new LocalAuth({ dataPath: '/app/.wwebjs_auth' }),
  puppeteer: {
    headless: true,
    executablePath: '/usr/bin/chromium',
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage'
    ]
  }
})

client.on('qr', qr => {
  console.log('\n===== QR חדש =====\n')
  qrcode.generate(qr, { small: true })
})

client.on('authenticated', () => {
  console.log('\n🔐 WhatsApp אישר את ההתחברות')
})

async function sendStartupNotice() {
  if (startupNoticeSent) return

  const pnId = client.info?.wid?._serialized || null
  const targets = [...new Set([pnId, config.adminSelfId].filter(Boolean))]

  if (!targets.length) {
    console.log('ℹ️ אין עדיין יעד שמור להודעת startup.')
    return
  }

  const message = '✅ הגיזבר עודכן והשרת עלה מחדש.'
  const delays = [5000, 10000, 20000]

  for (const delay of delays) {
    await sleep(delay)

    for (const target of targets) {
      try {
        await client.sendMessage(target, message)
        startupNoticeSent = true
        console.log(`📨 נשלחה הודעת עדכון למנהל דרך ${target.endsWith('@lid') ? 'LID' : 'PN'}.`)
        return
      } catch (err) {
        console.error(`❌ ניסיון startup נכשל עבור ${target}:`, err?.message || err)
      }
    }
  }

  console.error('❌ כל ניסיונות שליחת הודעת startup נכשלו.')
}

client.on('ready', () => {
  console.log(`\n✅ הגיזבר מחובר ומוכן [${DIAG_MARKER}]`)
  console.log('ממשק המנהל פעיל רק בצ׳אט Message Yourself.')
  void sendStartupNotice()
})

client.on('auth_failure', msg => {
  console.error('❌ כשל באימות:', msg)
})

client.on('disconnected', reason => {
  console.error('❌ WhatsApp נותק:', reason)
})

function mainMenu() {
  return [
    '💼 *הגיזבר*',
    '',
    '1. 🔗 חיבור קבוצה',
    '2. 👥 קבוצות מחוברות',
    '3. 📊 מצב חובות',
    '4. ⏳ אישורים ממתינים',
    '5. 📜 היסטוריה',
    '6. ⚙️ הגדרות',
    '7. ❓ עזרה',
    '',
    'שלח את מספר האפשרות הרצויה.',
    'כתוב *גיזבר* בכל שלב כדי לחזור לתפריט הראשי.'
  ].join('\n')
}

function menuChoice(text) {
  const choices = {
    '1': 'חיבור קבוצה',
    '2': 'קבוצות מחוברות',
    '3': 'מצב חובות',
    '4': 'אישורים ממתינים',
    '5': 'היסטוריה',
    '6': 'הגדרות',
    '7': 'עזרה'
  }

  return choices[text] || text
}

function getSelfTargetId(msg) {
  if (!msg?.fromMe) return null

  const me = client.info?.wid?._serialized
  if (!me || msg.from !== me) return null

  const to = msg.to
  const remote = msg.id?.remote
  const author = msg.author

  if (to === me && remote === me) return me

  if (
    typeof to === 'string' &&
    to.endsWith('@lid') &&
    remote === to &&
    author === to
  ) {
    return to
  }

  return null
}

function diagnosticLog(eventName, msg, receivedAt = Date.now()) {
  const text = (msg?.body || '').trim()
  if (!['גיזבר', 'גזבר', 'עזרה'].includes(text)) return

  const messageTimeMs = Number.isFinite(msg?.timestamp) ? msg.timestamp * 1000 : null

  console.log('🧪 GIZBAR_DIAG', {
    event: eventName,
    marker: DIAG_MARKER,
    fromMe: msg.fromMe,
    from: msg.from,
    to: msg.to,
    author: msg.author,
    remote: msg.id?.remote,
    selfTarget: getSelfTargetId(msg),
    messageTimestamp: msg.timestamp,
    receivedAt,
    receiveDelayMs: messageTimeMs ? receivedAt - messageTimeMs : null
  })
}

async function sendToSelf(selfId, text, eventStartedAt = null) {
  const sendStartedAt = Date.now()
  await client.sendMessage(selfId, text)
  const sendFinishedAt = Date.now()

  if (eventStartedAt) {
    console.log('⏱️ GIZBAR_LATENCY', {
      marker: DIAG_MARKER,
      eventToSendStartMs: sendStartedAt - eventStartedAt,
      sendMessageMs: sendFinishedAt - sendStartedAt,
      totalHandlerMs: sendFinishedAt - eventStartedAt
    })
  }
}

async function showGroups(selfId) {
  const chats = await client.getChats()
  const groups = chats
    .filter(item => item.isGroup)
    .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'he'))

  if (!groups.length) {
    pendingGroupSelection = null
    await sendToSelf(selfId, 'לא נמצאו קבוצות WhatsApp.')
    return
  }

  pendingGroupSelection = groups.map(group => ({
    id: group.id._serialized,
    name: group.name || 'קבוצה ללא שם'
  }))

  const lines = pendingGroupSelection.map((group, index) => `${index + 1}. ${group.name}`)

  await sendToSelf(
    selfId,
    ['🔗 *חיבור קבוצה*', '', ...lines, '', 'שלח את מספר הקבוצה שברצונך לחבר.'].join('\n')
  )
}

async function connectSelectedGroup(selfId, value) {
  if (!pendingGroupSelection) return false

  const number = Number(value)
  if (!Number.isInteger(number) || number < 1 || number > pendingGroupSelection.length) {
    await sendToSelf(selfId, '❌ מספר קבוצה לא תקין. שלח מספר מהרשימה או כתוב *גיזבר* לביטול.')
    return true
  }

  const group = pendingGroupSelection[number - 1]
  pendingGroupSelection = null

  const exists = config.connectedGroups.some(item => item.id === group.id)

  if (!exists) {
    config.connectedGroups.push(group)
    saveConfig(config)
    await sendToSelf(selfId, `✅ הקבוצה *${group.name}* חוברה להגיזבר.`)
  } else {
    await sendToSelf(selfId, `ℹ️ הקבוצה *${group.name}* כבר מחוברת.`)
  }

  return true
}

async function showConnectedGroups(selfId) {
  if (!config.connectedGroups.length) {
    await sendToSelf(selfId, 'אין כרגע קבוצות מחוברות.')
    return
  }

  const lines = config.connectedGroups.map((group, index) => `${index + 1}. ${group.name}`)
  await sendToSelf(selfId, ['👥 *קבוצות מחוברות*', '', ...lines].join('\n'))
}

client.on('message', msg => {
  diagnosticLog('message', msg)
})

client.on('message_create', async msg => {
  const eventStartedAt = Date.now()

  try {
    diagnosticLog('message_create', msg, eventStartedAt)

    const selfId = getSelfTargetId(msg)
    if (!selfId) return
    rememberSelfId(selfId)

    const rawText = (msg.body || '').trim()
    if (!rawText) return

    if (rawText === 'גיזבר' || rawText === 'גזבר') {
      pendingGroupSelection = null
      await sendToSelf(selfId, mainMenu(), eventStartedAt)
      return
    }

    if (pendingGroupSelection && /^\d+$/.test(rawText)) {
      await connectSelectedGroup(selfId, rawText)
      return
    }

    const text = menuChoice(rawText)

    if (text === 'עזרה') {
      pendingGroupSelection = null
      await sendToSelf(selfId, mainMenu(), eventStartedAt)
      return
    }

    if (text === 'חיבור קבוצה') {
      await showGroups(selfId)
      return
    }

    if (text === 'קבוצות מחוברות') {
      await showConnectedGroups(selfId)
      return
    }

    if (['מצב חובות', 'אישורים ממתינים', 'היסטוריה', 'הגדרות'].includes(text)) {
      await sendToSelf(selfId, '🚧 הפונקציה הזו תתווסף בשלב הבא.')
    }
  } catch (err) {
    console.error('❌ שגיאה בטיפול בהודעה:', err)
  }
})

client.initialize().catch(err => {
  console.error('❌ שגיאת הפעלה:', err)
  process.exitCode = 1
})
