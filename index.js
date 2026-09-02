const { Client, LocalAuth } = require('whatsapp-web.js')
const qrcode = require('qrcode-terminal')
const fs = require('fs')

const DATA_DIR = '/app/data'
const CONFIG_FILE = `${DATA_DIR}/config.json`
const DIAG_MARKER = 'GIZBAR-DIAG-2026-09-03-0105'

fs.mkdirSync(DATA_DIR, { recursive: true })

function loadConfig() {
  try {
    const parsed = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'))
    return {
      connectedGroups: Array.isArray(parsed.connectedGroups) ? parsed.connectedGroups : []
    }
  } catch {
    return { connectedGroups: [] }
  }
}

function saveConfig(config) {
  const tmp = `${CONFIG_FILE}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(config, null, 2), { mode: 0o600 })
  fs.renameSync(tmp, CONFIG_FILE)
}

let config = loadConfig()
let pendingGroupSelection = null
let restartScheduled = false

fs.watchFile(__filename, { interval: 3000 }, (current, previous) => {
  if (restartScheduled || current.mtimeMs === previous.mtimeMs) return
  restartScheduled = true
  console.log('🔄 זוהה עדכון קוד. מפעיל מחדש את הגיזבר...')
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

client.on('ready', () => {
  console.log(`\n✅ הגיזבר מחובר ומוכן [${DIAG_MARKER}]`)
  console.log('ממשק המנהל פעיל רק בצ׳אט Message Yourself.')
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
    '🔗 חיבור קבוצה',
    '👥 קבוצות מחוברות',
    '📊 מצב חובות',
    '⏳ אישורים ממתינים',
    '📜 היסטוריה',
    '⚙️ הגדרות',
    '❓ עזרה',
    '',
    'כתוב *גיזבר* בכל שלב כדי לחזור לתפריט הראשי.'
  ].join('\n')
}

async function diagnosticLog(eventName, msg) {
  const text = (msg?.body || '').trim()
  if (!['גיזבר', 'גזבר'].includes(text)) return

  try {
    const chat = await msg.getChat().catch(() => null)
    console.log('🧪 GIZBAR_DIAG', {
      event: eventName,
      marker: DIAG_MARKER,
      fromMe: msg.fromMe,
      from: msg.from,
      to: msg.to,
      author: msg.author,
      remote: msg.id?.remote,
      chatId: chat?.id?._serialized,
      chatName: chat?.name,
      isGroup: chat?.isGroup
    })
  } catch (err) {
    console.log('🧪 GIZBAR_DIAG_ERROR', eventName, err?.message || err)
  }
}

async function getSelfChat(msg) {
  if (!msg.fromMe) return null

  const chat = await msg.getChat()
  if (chat.isGroup) return null

  try {
    const contact = await chat.getContact()
    if (contact?.isMe === true) return chat
  } catch (err) {
    console.warn('⚠️ לא ניתן היה לזהות את איש הקשר של Message Yourself:', err?.message || err)
  }

  const me = client.info?.wid?._serialized
  const chatId = chat.id?._serialized

  if (me && (chatId === me || msg.to === me)) return chat

  return null
}

async function sendToSelf(chat, text) {
  await client.sendMessage(chat.id._serialized, text)
}

async function showGroups(chat) {
  const chats = await client.getChats()
  const groups = chats
    .filter(item => item.isGroup)
    .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'he'))

  if (!groups.length) {
    pendingGroupSelection = null
    await sendToSelf(chat, 'לא נמצאו קבוצות WhatsApp.')
    return
  }

  pendingGroupSelection = groups.map(group => ({
    id: group.id._serialized,
    name: group.name || 'קבוצה ללא שם'
  }))

  const lines = pendingGroupSelection.map((group, index) => `${index + 1}. ${group.name}`)

  await sendToSelf(
    chat,
    ['🔗 *חיבור קבוצה*', '', ...lines, '', 'שלח את מספר הקבוצה שברצונך לחבר.'].join('\n')
  )
}

async function connectSelectedGroup(chat, value) {
  if (!pendingGroupSelection) return false

  const number = Number(value)
  if (!Number.isInteger(number) || number < 1 || number > pendingGroupSelection.length) {
    await sendToSelf(chat, '❌ מספר קבוצה לא תקין. שלח מספר מהרשימה או כתוב *גיזבר* לביטול.')
    return true
  }

  const group = pendingGroupSelection[number - 1]
  pendingGroupSelection = null

  const exists = config.connectedGroups.some(item => item.id === group.id)

  if (!exists) {
    config.connectedGroups.push(group)
    saveConfig(config)
    await sendToSelf(chat, `✅ הקבוצה *${group.name}* חוברה להגיזבר.`)
  } else {
    await sendToSelf(chat, `ℹ️ הקבוצה *${group.name}* כבר מחוברת.`)
  }

  return true
}

async function showConnectedGroups(chat) {
  if (!config.connectedGroups.length) {
    await sendToSelf(chat, 'אין כרגע קבוצות מחוברות.')
    return
  }

  const lines = config.connectedGroups.map((group, index) => `${index + 1}. ${group.name}`)
  await sendToSelf(chat, ['👥 *קבוצות מחוברות*', '', ...lines].join('\n'))
}

client.on('message', async msg => {
  await diagnosticLog('message', msg)
})

client.on('message_create', async msg => {
  try {
    await diagnosticLog('message_create', msg)

    const chat = await getSelfChat(msg)
    if (!chat) return

    const text = (msg.body || '').trim()
    if (!text) return

    if (text === 'גיזבר' || text === 'גזבר' || text === 'עזרה') {
      pendingGroupSelection = null
      await sendToSelf(chat, mainMenu())
      return
    }

    if (pendingGroupSelection && /^\d+$/.test(text)) {
      await connectSelectedGroup(chat, text)
      return
    }

    if (text === 'חיבור קבוצה') {
      await showGroups(chat)
      return
    }

    if (text === 'קבוצות מחוברות') {
      await showConnectedGroups(chat)
      return
    }

    if (['מצב חובות', 'אישורים ממתינים', 'היסטוריה', 'הגדרות'].includes(text)) {
      await sendToSelf(chat, '🚧 הפונקציה הזו תתווסף בשלב הבא.')
    }
  } catch (err) {
    console.error('❌ שגיאה בטיפול בהודעה:', err)
  }
})

client.initialize().catch(err => {
  console.error('❌ שגיאת הפעלה:', err)
  process.exitCode = 1
})
