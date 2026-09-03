const { Client, LocalAuth } = require('whatsapp-web.js')
const qrcode = require('qrcode-terminal')
const fs = require('fs')

const DATA_DIR = '/app/data'
const CONFIG_FILE = `${DATA_DIR}/config.json`
const AUTH_SESSION_DIR = '/app/.wwebjs_auth/session'
const DIAG_MARKER = 'GIZBAR-GROUP-HELP-V1-2026-09-03'

function normalizeCommit(value) {
  const commit = typeof value === 'string' ? value.trim() : ''
  return /^[0-9a-f]{40}$/i.test(commit) ? commit.toLowerCase() : null
}

function readCommitFile(filePath) {
  try {
    const firstToken = fs.readFileSync(filePath, 'utf8').trim().split(/\s+/, 1)[0]
    return normalizeCommit(firstToken)
  } catch {
    return null
  }
}

function readPackedRef(gitDir, wantedRef) {
  try {
    const packedRefs = fs.readFileSync(`${gitDir}/packed-refs`, 'utf8')
    for (const line of packedRefs.split('\n')) {
      const trimmed = line.trim()
      if (!trimmed || trimmed.startsWith('#') || trimmed.startsWith('^')) continue
      const [sha, packedRef] = trimmed.split(/\s+/, 2)
      if (packedRef === wantedRef) return normalizeCommit(sha)
    }
  } catch {
    // No packed refs file is also a valid Git layout.
  }

  return null
}

function readCommitFromGitDir(gitDir) {
  // deploy-gizbar fetches origin/main and then checks out files without moving HEAD.
  // Therefore the remote-tracking ref/FETCH_HEAD represents the deployed revision,
  // while HEAD can legitimately remain on an older commit.
  const originMainRef = 'refs/remotes/origin/main'
  const originMainCommit = readCommitFile(`${gitDir}/${originMainRef}`) || readPackedRef(gitDir, originMainRef)
  if (originMainCommit) return originMainCommit

  const fetchedCommit = readCommitFile(`${gitDir}/FETCH_HEAD`)
  if (fetchedCommit) return fetchedCommit

  try {
    const head = fs.readFileSync(`${gitDir}/HEAD`, 'utf8').trim()
    const directCommit = normalizeCommit(head)
    if (directCommit) return directCommit

    if (!head.startsWith('ref: ')) return null

    const ref = head.slice(5).trim()
    return readCommitFile(`${gitDir}/${ref}`) || readPackedRef(gitDir, ref)
  } catch {
    return null
  }
}

function resolveGitCommit() {
  for (const value of [
    process.env.GIZBAR_COMMIT_SHA,
    process.env.GITHUB_SHA
  ]) {
    const commit = normalizeCommit(value)
    if (commit) return commit
  }

  const gitDirs = [...new Set([
    '/app/live/.git',
    '/app/.git',
    `${process.cwd()}/.git`
  ])]

  for (const gitDir of gitDirs) {
    const commit = readCommitFromGitDir(gitDir)
    if (commit) return commit
  }

  return null
}

const GIT_COMMIT = resolveGitCommit()
const COMMIT_SHORT = GIT_COMMIT ? GIT_COMMIT.slice(0, 7) : 'unknown'
const STARTUP_NOTICE_TEXT = [
  '✅ הגיזבר עודכן והשרת עלה מחדש.',
  `🔖 Commit: ${COMMIT_SHORT}`
].join('\n')

process.title = 'gizbar:starting'

fs.mkdirSync(DATA_DIR, { recursive: true })

if (!GIT_COMMIT) {
  console.error('⚠️ לא ניתן לזהות את commit ההפעלה; הודעת העדכון לא תישלח.')
}

function loadConfig() {
  try {
    const parsed = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'))
    return {
      connectedGroups: Array.isArray(parsed.connectedGroups) ? parsed.connectedGroups : [],
      adminSelfId: typeof parsed.adminSelfId === 'string' ? parsed.adminSelfId : null,
      lastStartupNotice: parsed.lastStartupNotice && typeof parsed.lastStartupNotice === 'object'
        ? parsed.lastStartupNotice
        : null
    }
  } catch {
    return { connectedGroups: [], adminSelfId: null, lastStartupNotice: null }
  }
}

function saveConfig(config) {
  const tmp = `${CONFIG_FILE}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(config, null, 2), { mode: 0o600 })
  fs.renameSync(tmp, CONFIG_FILE)
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

function clearStaleChromiumLocks() {
  const lockNames = ['SingletonSocket', 'SingletonCookie', 'SingletonLock']
  let removed = 0

  for (const name of lockNames) {
    const filePath = `${AUTH_SESSION_DIR}/${name}`
    try {
      const existed = fs.existsSync(filePath)
      fs.rmSync(filePath, { force: true })
      if (existed && !fs.existsSync(filePath)) removed += 1
    } catch (err) {
      console.error(`⚠️ לא ניתן לנקות ${filePath}:`, err?.message || err)
    }
  }

  if (removed > 0) {
    console.log('🧹 נוקו קבצי Chromium Singleton לפני ההפעלה.')
  }
}

let config = loadConfig()
let pendingGroupSelection = null
let startupNoticeSent = false
let startupNoticeInFlight = false
let shuttingDown = false

function rememberSelfId(selfId) {
  if (!selfId || config.adminSelfId === selfId) return
  config.adminSelfId = selfId
  saveConfig(config)
  console.log('💾 נשמר יעד Message Yourself לעדכוני מערכת.')
}

clearStaleChromiumLocks()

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

function waitForStartupEcho(target, timeoutMs = 12000) {
  let timer = null
  let handler = null

  const promise = new Promise(resolve => {
    const finish = msg => {
      if (timer) clearTimeout(timer)
      if (handler) client.removeListener('message_create', handler)
      resolve(msg)
    }

    handler = msg => {
      if (!msg?.fromMe) return
      if ((msg.body || '').trim() !== STARTUP_NOTICE_TEXT) return

      finish(msg)
    }

    client.on('message_create', handler)
    timer = setTimeout(() => finish(null), timeoutMs)
  })

  return {
    promise,
    cancel() {
      if (timer) clearTimeout(timer)
      if (handler) client.removeListener('message_create', handler)
      timer = null
      handler = null
    }
  }
}

async function sendStartupNotice() {
  if (startupNoticeSent || startupNoticeInFlight) return
  startupNoticeInFlight = true

  try {
    if (!GIT_COMMIT) {
      process.title = 'gizbar:commit-missing'
      console.error('❌ אין commit תקין להודעת העדכון; השליחה בוטלה.')
      return
    }

    const pnId = client.info?.wid?._serialized || null
    const targets = [...new Set([config.adminSelfId, pnId].filter(Boolean))]

    if (!targets.length) {
      process.title = 'gizbar:no-target'
      console.error('❌ אין יעד Message Yourself שמור להודעת עדכון.')
      return
    }

    const message = STARTUP_NOTICE_TEXT
    const retryDelays = [3000, 7000, 15000]

    for (const delay of retryDelays) {
      await sleep(delay)

      for (const target of targets) {
        const echoWaiter = waitForStartupEcho(target)

        try {
          const sent = await client.sendMessage(target, message)
          const echoed = await echoWaiter.promise
          const messageId = echoed?.id?._serialized || sent?.id?._serialized || null
          const verified = Boolean(echoed?.fromMe)

          startupNoticeSent = true
          config.lastStartupNotice = {
            sentAt: new Date().toISOString(),
            target,
            messageId,
            verified,
            commit: GIT_COMMIT,
            commitShort: COMMIT_SHORT
          }
          saveConfig(config)

          const targetType = target.endsWith('@lid') ? 'Message Yourself LID' : 'PN fallback'
          if (verified) {
            process.title = `gizbar:notified:${COMMIT_SHORT}`
            console.log(`✅ STARTUP_NOTICE_VERIFIED דרך ${targetType}; commit=${COMMIT_SHORT}; id=${messageId}`)
          } else {
            process.title = `gizbar:sent:${COMMIT_SHORT}`
            console.log(`📨 הודעת startup נשלחה דרך ${targetType}, אך echo לא התקבל; commit=${COMMIT_SHORT}; id=${messageId || 'unknown'}`)
          }
          return
        } catch (err) {
          echoWaiter.cancel()
          console.error(`❌ ניסיון startup נכשל עבור ${target}:`, err?.message || err)
        }
      }
    }

    process.title = 'gizbar:notify-failed'
    console.error('❌ כל ניסיונות שליחת הודעת startup נכשלו.')
  } finally {
    startupNoticeInFlight = false
  }
}

client.on('ready', () => {
  process.title = 'gizbar:ready'
  console.log(`\n✅ הגיזבר מחובר ומוכן [${DIAG_MARKER}] commit=${COMMIT_SHORT}`)
  console.log('ממשק המנהל פעיל רק בצ׳אט Message Yourself.')
  void sendStartupNotice()
})

client.on('auth_failure', msg => {
  console.error('❌ כשל באימות:', msg)
})

client.on('disconnected', reason => {
  console.error('❌ WhatsApp נותק:', reason)
})

async function gracefulShutdown(signal) {
  if (shuttingDown) return
  shuttingDown = true
  process.title = 'gizbar:stopping'
  console.log(`🛑 התקבל ${signal}. סוגר WhatsApp/Chromium בצורה מסודרת...`)

  const forceExit = setTimeout(() => {
    console.error('⚠️ סגירה מסודרת ארכה יותר מדי; יוצא בכוח.')
    process.exit(0)
  }, 8000)
  forceExit.unref()

  try {
    await client.destroy()
  } catch (err) {
    console.error('⚠️ שגיאה בסגירת WhatsApp/Chromium:', err?.message || err)
  }

  process.exit(0)
}

process.once('SIGTERM', () => {
  void gracefulShutdown('SIGTERM')
})

process.once('SIGINT', () => {
  void gracefulShutdown('SIGINT')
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

function groupHelpText() {
  return [
    '💼 *הגיזבר*',
    'פקודות זמינות:',
    '• *גזבר* / *גיזבר* – הצגת העזרה',
    '• *עזרה* – הצגת העזרה'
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

function isGroupChatId(value) {
  return typeof value === 'string' && value.endsWith('@g.us')
}

function normalizedCommand(text) {
  return (text || '').trim().replace(/[!?.,;:]+$/u, '').trim()
}

function isGroupHelpCommand(text) {
  return ['גזבר', 'גיזבר', 'עזרה'].includes(normalizedCommand(text))
}

function diagnosticLog(eventName, msg, receivedAt = Date.now()) {
  const text = normalizedCommand(msg?.body || '')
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

    const rawText = (msg.body || '').trim()
    if (!rawText) return

    if (!msg.fromMe && isGroupChatId(msg.from) && isGroupHelpCommand(rawText)) {
      const connected = config.connectedGroups.some(item => item.id === msg.from)
      if (!connected) return

      await client.sendMessage(msg.from, groupHelpText())
      console.log('✅ GROUP_HELP_SENT', {
        marker: DIAG_MARKER,
        groupId: msg.from,
        author: msg.author,
        command: normalizedCommand(rawText),
        responseMs: Date.now() - eventStartedAt
      })
      return
    }

    const selfId = getSelfTargetId(msg)
    if (!selfId) return
    rememberSelfId(selfId)

    if (normalizedCommand(rawText) === 'גיזבר' || normalizedCommand(rawText) === 'גזבר') {
      pendingGroupSelection = null
      await sendToSelf(selfId, mainMenu(), eventStartedAt)
      return
    }

    if (pendingGroupSelection && /^\d+$/.test(rawText)) {
      await connectSelectedGroup(selfId, rawText)
      return
    }

    const text = menuChoice(normalizedCommand(rawText))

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
  setTimeout(() => process.exit(1), 250)
})