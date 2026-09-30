const { Client, LocalAuth } = require('whatsapp-web.js')
const qrcode = require('qrcode-terminal')
const fs = require('fs')

const DATA_DIR = '/app/data'
const CONFIG_FILE = `${DATA_DIR}/config.json`
const LEDGER_FILE = `${DATA_DIR}/ledger.json`
const AUTH_SESSION_DIR = '/app/.wwebjs_auth/session'
const DIAG_MARKER = 'GIZBAR-LEDGER-V4-2026-09-03'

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
  } catch {}
  return null
}

function readCommitFromGitDir(gitDir) {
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
  for (const value of [process.env.GIZBAR_COMMIT_SHA, process.env.GITHUB_SHA]) {
    const commit = normalizeCommit(value)
    if (commit) return commit
  }

  for (const gitDir of [...new Set(['/app/live/.git', '/app/.git', `${process.cwd()}/.git`])]) {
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

function saveConfig(value) {
  const tmp = `${CONFIG_FILE}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), { mode: 0o600 })
  fs.renameSync(tmp, CONFIG_FILE)
}

function loadLedger() {
  try {
    const parsed = JSON.parse(fs.readFileSync(LEDGER_FILE, 'utf8'))
    return {
      nextId: Number.isInteger(parsed.nextId) && parsed.nextId > 0 ? parsed.nextId : 1,
      obligations: Array.isArray(parsed.obligations) ? parsed.obligations : [],
      pending: Array.isArray(parsed.pending) ? parsed.pending : [],
      history: Array.isArray(parsed.history) ? parsed.history : []
    }
  } catch {
    return { nextId: 1, obligations: [], pending: [], history: [] }
  }
}

function saveLedger() {
  const tmp = `${LEDGER_FILE}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(ledger, null, 2), { mode: 0o600 })
  fs.renameSync(tmp, LEDGER_FILE)
}

function nextLedgerId() {
  const id = ledger.nextId
  ledger.nextId += 1
  return id
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

function clearStaleChromiumLocks() {
  for (const name of ['SingletonSocket', 'SingletonCookie', 'SingletonLock']) {
    try {
      fs.rmSync(`${AUTH_SESSION_DIR}/${name}`, { force: true })
    } catch (err) {
      console.error(`⚠️ לא ניתן לנקות ${name}:`, err?.message || err)
    }
  }
}

let config = loadConfig()
let ledger = loadLedger()
let pendingGroupSelection = null
let startupNoticeSent = false
let startupNoticeInFlight = false
let shuttingDown = false

function rememberSelfId(selfId) {
  if (!selfId || config.adminSelfId === selfId) return
  config.adminSelfId = selfId
  saveConfig(config)
}

clearStaleChromiumLocks()

const client = new Client({
  authStrategy: new LocalAuth({ dataPath: '/app/.wwebjs_auth' }),
  puppeteer: {
    headless: true,
    executablePath: '/usr/bin/chromium',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage']
  }
})

client.on('qr', qr => {
  console.log('\n===== QR חדש =====\n')
  qrcode.generate(qr, { small: true })
})

client.on('authenticated', () => {
  console.log('\n🔐 WhatsApp אישר את ההתחברות')
})

function waitForStartupEcho(timeoutMs = 12000) {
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
    }
  }
}

async function sendStartupNotice() {
  if (startupNoticeSent || startupNoticeInFlight) return
  startupNoticeInFlight = true

  try {
    if (!GIT_COMMIT) {
      process.title = 'gizbar:commit-missing'
      return
    }

    const pnId = client.info?.wid?._serialized || null
    const targets = [...new Set([config.adminSelfId, pnId].filter(Boolean))]
    if (!targets.length) {
      process.title = 'gizbar:no-target'
      return
    }

    for (const delay of [3000, 7000, 15000]) {
      await sleep(delay)
      for (const target of targets) {
        const waiter = waitForStartupEcho()
        try {
          const sent = await client.sendMessage(target, STARTUP_NOTICE_TEXT)
          const echoed = await waiter.promise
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

          process.title = verified ? `gizbar:notified:${COMMIT_SHORT}` : `gizbar:sent:${COMMIT_SHORT}`
          console.log(`${verified ? '✅ STARTUP_NOTICE_VERIFIED' : '📨 STARTUP_NOTICE_SENT'} commit=${COMMIT_SHORT}`)
          return
        } catch (err) {
          waiter.cancel()
          console.error('❌ ניסיון startup נכשל:', err?.message || err)
        }
      }
    }

    process.title = 'gizbar:notify-failed'
  } finally {
    startupNoticeInFlight = false
  }
}

client.on('ready', () => {
  process.title = 'gizbar:ready'
  console.log(`\n✅ הגיזבר מחובר ומוכן [${DIAG_MARKER}] commit=${COMMIT_SHORT}`)
  void sendStartupNotice()
})

client.on('auth_failure', msg => console.error('❌ כשל באימות:', msg))
client.on('disconnected', reason => console.error('❌ WhatsApp נותק:', reason))

async function gracefulShutdown(signal) {
  if (shuttingDown) return
  shuttingDown = true
  process.title = 'gizbar:stopping'
  console.log(`🛑 התקבל ${signal}. סוגר בצורה מסודרת...`)

  const forceExit = setTimeout(() => process.exit(0), 8000)
  forceExit.unref()

  try {
    await client.destroy()
  } catch {}
  process.exit(0)
}

process.once('SIGTERM', () => void gracefulShutdown('SIGTERM'))
process.once('SIGINT', () => void gracefulShutdown('SIGINT'))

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
    'שלח את מספר האפשרות הרצויה.'
  ].join('\n')
}

function groupHelpText() {
  return [
    '💼 *הגיזבר*',
    '• פתיחת חוב: *@שי חייב לי מלאה* / *אני חייב @שי 2 מלאות*',
    '• אפשר גם: *אני חייב ל @שי 2 מלאות*',
    '• הבוט סלחני לטעויות כתיב נפוצות ולרווחים מיותרים.',
    '• אישור: *1* / *מאשר* — דחייה: *2* / *דוחה*',
    '• אפשר לאשר מאוחר יותר ב-Reply להודעת האישור.',
    '• החזרה: *@שי החזיר מלאה ל@ליאור*',
    '• הצגת חובות: *גזבר חובות*'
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

async function getSelfTargetId(msg) {
  if (!msg?.fromMe) return null

  const me = client.info?.wid?._serialized
  if (!me) return null

  try {
    const chat = await msg.getChat()
    if (!chat || chat.isGroup) return null
    const contact = await chat.getContact()
    if (!contact?.isMe) return null
    return chat.id?._serialized || msg.id?.remote || me
  } catch {
    const remote = msg.id?.remote
    return msg.from === me && msg.to === me && remote === me ? me : null
  }
}

function isGroupChatId(value) {
  return typeof value === 'string' && value.endsWith('@g.us')
}

function groupIdForMessage(msg) {
  for (const value of [msg?.from, msg?.to, msg?.id?.remote]) {
    if (isGroupChatId(value)) return value
  }
  return null
}

function senderIdForGroupMessage(msg) {
  if (msg?.fromMe) return client.info?.wid?._serialized || null
  return msg?.author || null
}

function normalizedCommand(text) {
  return (text || '')
    .replace(/\u00a0/gu, ' ')
    .trim()
    .replace(/\s+/gu, ' ')
    .replace(/[!?.,;:]+$/u, '')
    .trim()
}

function isConnectedGroup(groupId) {
  return config.connectedGroups.some(item => item.id === groupId)
}

function extractId(value) {
  if (!value) return null
  if (typeof value === 'string') return value
  return value._serialized || value.id?._serialized || null
}

async function getMentionContacts(msg) {
  const rawIds = Array.isArray(msg?.mentionedIds) ? msg.mentionedIds : []
  const ids = rawIds.map(extractId).filter(Boolean)

  if (ids.length) {
    return Promise.all(ids.slice(0, 2).map(id => client.getContactById(id)))
  }

  try {
    const contacts = await msg.getMentions()
    return Array.isArray(contacts) ? contacts.slice(0, 2) : []
  } catch {
    return []
  }
}

function contactId(contact) {
  return contact?.id?._serialized || null
}

function contactName(contact) {
  return contact?.pushname || contact?.name || contact?.shortName || contact?.number || contactId(contact) || 'משתמש'
}

async function sameUser(idA, idB) {
  if (!idA || !idB) return false
  if (idA === idB) return true

  try {
    const [a, b] = await Promise.all([client.getContactById(idA), client.getContactById(idB)])
    if (a?.number && b?.number && a.number === b.number) return true
    return Boolean(a?.id?.user && b?.id?.user && a.id.user === b.id.user)
  } catch {
    return false
  }
}

const FULL_KIND_WORDS = new Set(['מלאה', 'מלאות', 'מלא', 'מלאים', 'מליאה', 'מליאות'])
const REDUCED_KIND_WORDS = new Set([
  'מצומצמת', 'מצומצמות', 'מצומצת', 'מצומצות',
  'מצמצמת', 'מצמצמות', 'מצומצם', 'מצומצמים'
])
const DEBT_KIND_PATTERN = [
  ...FULL_KIND_WORDS,
  ...REDUCED_KIND_WORDS
].sort((a, b) => b.length - a.length).join('|')

function normalizeDebtKind(value) {
  if (FULL_KIND_WORDS.has(value)) return 'מלאה'
  if (REDUCED_KIND_WORDS.has(value)) return 'מצומצמת'
  return null
}

function normalizeDebtSyntax(text) {
  return normalizedCommand(text)
    .replace(/(^|\s)חי+ב+(?=\s|$)/gu, '$1חייב')
    .replace(/(^|\s)חייבת(?=\s|$)/gu, '$1חייב')
    .replace(/(^|\s)לי+(?=\s|$)/gu, '$1לי')
}

function normalizeReturnSyntax(text) {
  return normalizeDebtSyntax(text)
    .replace(/(^|\s)החזירה(?=\s|$)/gu, '$1החזיר')
    .replace(/(^|\s)החזיר+(?=\s|$)/gu, '$1החזיר')
}

function debtKindText(kind, quantity) {
  if (quantity === 1) return kind
  return kind === 'מלאה' ? 'מלאות' : 'מצומצמות'
}

function parseCreateCommand(text) {
  const cleaned = normalizeDebtSyntax(text)
  const full = /\sחייב\s+(?:ל\s*)?@/u.test(cleaned)
  const owesMe = /\sחייב\s+לי(?:\s|$)/u.test(cleaned)
  const iOwe = /^אני\s+חייב\s+(?:ל\s*)?@/u.test(cleaned)
  if (!full && !owesMe && !iOwe) return null

  const tail = cleaned.match(new RegExp(`\\s(?:(\\d+)\\s*)?(${DEBT_KIND_PATTERN})$`, 'u'))
  if (!tail) return null

  const quantity = tail[1] ? Number(tail[1]) : 1
  const kind = normalizeDebtKind(tail[2])
  if (!Number.isInteger(quantity) || quantity <= 0 || !kind) return null

  return {
    quantity,
    kind,
    form: iOwe ? 'i_owe' : owesMe ? 'owes_me' : 'full'
  }
}

function parseReturnCommand(text) {
  const cleaned = normalizeReturnSyntax(text)
  const match = cleaned.match(new RegExp(`\\sהחזיר\\s+(${DEBT_KIND_PATTERN})\\s+(?:ל\\s*)?@`, 'u'))
  if (!match) return null

  const kind = normalizeDebtKind(match[1])
  return kind ? { kind } : null
}

function activeObligations(groupId) {
  return ledger.obligations.filter(item => item.groupId === groupId && item.status === 'active' && item.quantity > 0)
}

function addHistory(event, details) {
  ledger.history.push({
    id: nextLedgerId(),
    event,
    at: new Date().toISOString(),
    ...details
  })
}

function saveObligation({ groupId, debtorId, debtorName, creditorId, creditorName, quantity, kind, createdBy }) {
  const obligation = {
    id: nextLedgerId(),
    groupId,
    debtorId,
    debtorName,
    creditorId,
    creditorName,
    quantity,
    kind,
    status: 'active',
    createdBy,
    createdAt: new Date().toISOString()
  }
  ledger.obligations.push(obligation)
  addHistory('created', { obligationId: obligation.id, groupId, actorId: createdBy })
  saveLedger()
  return obligation
}

function createPending(action) {
  const pending = {
    id: nextLedgerId(),
    status: 'pending',
    createdAt: new Date().toISOString(),
    ...action
  }
  ledger.pending.push(pending)
  addHistory('approval_requested', {
    pendingId: pending.id,
    groupId: pending.groupId,
    actorId: pending.requestedBy,
    action: pending.action
  })
  saveLedger()
  return pending
}

async function sendApprovalPrompt(groupId, pending, text) {
  const sent = await client.sendMessage(groupId, text)
  const messageId = sent?.id?._serialized || null
  if (messageId) {
    pending.approvalMessageId = messageId
    saveLedger()
  }
  return sent
}

async function quotedMessageId(msg) {
  if (!msg?.hasQuotedMsg || typeof msg.getQuotedMessage !== 'function') return null
  try {
    const quoted = await msg.getQuotedMessage()
    return quoted?.id?._serialized || null
  } catch {
    return null
  }
}

async function pendingForDebtor(groupId, senderId) {
  const matches = []
  for (const item of ledger.pending) {
    if (item.groupId !== groupId || item.status !== 'pending') continue
    if (await sameUser(senderId, item.debtorId)) matches.push(item)
  }
  return matches
}

function approvalDecision(text) {
  const command = normalizedCommand(text)
  if (command === '1' || command === 'מאשר' || command === 'מאשרת') {
    return { action: 'approve', pendingId: null }
  }
  if (command === '2' || command === 'דוחה') {
    return { action: 'reject', pendingId: null }
  }

  const legacy = command.match(/^(מאשר|מאשרת|דוחה)\s+(\d+)$/u)
  if (!legacy) return null
  return {
    action: legacy[1] === 'דוחה' ? 'reject' : 'approve',
    pendingId: Number(legacy[2])
  }
}

function approvalPromptText(name, action) {
  const prefix = action === 'return'
    ? `⏳ ממתין לאישור של ${name} להחזרה.`
    : `⏳ ממתין לאישור של ${name}.`
  return [
    prefix,
    '*1. מאשר*',
    '*2. דוחה*',
    'אפשר גם לעשות Reply להודעה הזו ולכתוב *מאשר* או *דוחה*.'
  ].join('\n')
}

function debtSummary(groupId) {
  const debts = activeObligations(groupId)
  if (!debts.length) return '✅ אין כרגע חובות פתוחים בקבוצה.'

  const lines = debts.map(item =>
    `#${item.id} ${item.debtorName} → ${item.creditorName}: ${item.quantity} ${debtKindText(item.kind, item.quantity)}`
  )
  return ['📊 *חובות הקבוצה*', ...lines].join('\n')
}

async function handleCreate(groupId, senderId, msg, parsed) {
  const contacts = await getMentionContacts(msg)
  let debtor = null
  let creditor = null

  if (parsed.form === 'full') {
    if (contacts.length < 2) {
      await client.sendMessage(groupId, '❌ צריך לתייג את החייב ואת הזכאי.')
      return true
    }
    ;[debtor, creditor] = contacts
  } else {
    if (contacts.length < 1) return true

    let sender = null
    try {
      sender = await client.getContactById(senderId)
    } catch {}
    if (!sender) return true

    if (parsed.form === 'owes_me') {
      debtor = contacts[0]
      creditor = sender
    } else if (parsed.form === 'i_owe') {
      debtor = sender
      creditor = contacts[0]
    }
  }

  const debtorId = contactId(debtor)
  const creditorId = contactId(creditor)
  if (!debtorId || !creditorId || await sameUser(debtorId, creditorId)) {
    await client.sendMessage(groupId, '❌ החייב והזכאי צריכים להיות שני אנשים שונים.')
    return true
  }

  const details = {
    groupId,
    debtorId,
    debtorName: contactName(debtor),
    creditorId,
    creditorName: contactName(creditor),
    quantity: parsed.quantity,
    kind: parsed.kind,
    requestedBy: senderId
  }

  if (await sameUser(senderId, debtorId)) {
    const obligation = saveObligation({ ...details, createdBy: senderId })
    await client.sendMessage(
      groupId,
      `✅ נרשם: ${details.debtorName} חייב ל${details.creditorName} ${details.quantity} ${debtKindText(details.kind, details.quantity)} (#${obligation.id})`
    )
    return true
  }

  const pending = createPending({ action: 'create', ...details })
  await sendApprovalPrompt(groupId, pending, approvalPromptText(details.debtorName, 'create'))
  return true
}

function applyReturn(details, actorId) {
  const matches = activeObligations(details.groupId)
    .filter(item =>
      item.debtorId === details.debtorId &&
      item.creditorId === details.creditorId &&
      item.kind === details.kind
    )
    .sort((a, b) => a.id - b.id)

  if (!matches.length) return null

  const obligation = matches[0]
  obligation.quantity -= 1
  if (obligation.quantity <= 0) {
    obligation.quantity = 0
    obligation.status = 'returned'
    obligation.closedAt = new Date().toISOString()
  }

  addHistory('returned', {
    obligationId: obligation.id,
    groupId: details.groupId,
    actorId,
    quantity: 1,
    kind: details.kind
  })
  saveLedger()
  return obligation
}

async function handleReturn(groupId, senderId, msg, parsed) {
  const contacts = await getMentionContacts(msg)
  if (contacts.length < 2) {
    return true
  }

  const [debtor, creditor] = contacts
  const details = {
    groupId,
    debtorId: contactId(debtor),
    debtorName: contactName(debtor),
    creditorId: contactId(creditor),
    creditorName: contactName(creditor),
    kind: parsed.kind,
    requestedBy: senderId
  }

  if (await sameUser(senderId, details.debtorId)) {
    const obligation = applyReturn(details, senderId)
    await client.sendMessage(
      groupId,
      obligation
        ? `✅ נרשמה החזרה: ${details.debtorName} החזיר ${details.kind} ל${details.creditorName}.`
        : `❌ לא נמצא חוב ${details.kind} מתאים.`
    )
    return true
  }

  const exists = activeObligations(groupId).some(item =>
    item.debtorId === details.debtorId &&
    item.creditorId === details.creditorId &&
    item.kind === details.kind
  )
  if (!exists) {
    await client.sendMessage(groupId, `❌ לא נמצא חוב ${details.kind} מתאים.`)
    return true
  }

  const pending = createPending({ action: 'return', ...details })
  await sendApprovalPrompt(groupId, pending, approvalPromptText(details.debtorName, 'return'))
  return true
}

async function handleApproval(groupId, senderId, msg, text) {
  const decision = approvalDecision(text)
  if (!decision) return false

  let pending = null

  if (decision.pendingId) {
    pending = ledger.pending.find(item =>
      item.id === decision.pendingId && item.groupId === groupId && item.status === 'pending'
    ) || null
    if (!pending) return false
  } else {
    const candidates = await pendingForDebtor(groupId, senderId)
    if (!candidates.length) return false

    const quotedId = await quotedMessageId(msg)
    if (quotedId) {
      pending = candidates.find(item => item.approvalMessageId === quotedId) || null
      if (!pending) {
        await client.sendMessage(groupId, '❌ ה-Reply לא מצביע על בקשת אישור פעילה שלך.')
        return true
      }
    } else if (candidates.length === 1) {
      pending = candidates[0]
    } else {
      await client.sendMessage(
        groupId,
        'יש לך כמה אישורים ממתינים. בצע Reply להודעת האישור הרצויה וכתוב *מאשר* או *דוחה*.'
      )
      return true
    }
  }

  if (!await sameUser(senderId, pending.debtorId)) {
    await client.sendMessage(groupId, '❌ רק האדם שמופיע כחייב יכול לאשר או לדחות.')
    return true
  }

  const pendingId = pending.id

  if (decision.action === 'reject') {
    pending.status = 'rejected'
    pending.resolvedAt = new Date().toISOString()
    pending.resolvedBy = senderId
    addHistory('rejected', { pendingId, groupId, actorId: senderId })
    saveLedger()
    await client.sendMessage(groupId, '❌ הבקשה נדחתה.')
    return true
  }

  pending.status = 'approved'
  pending.resolvedAt = new Date().toISOString()
  pending.resolvedBy = senderId

  if (pending.action === 'create') {
    const obligation = saveObligation({
      groupId,
      debtorId: pending.debtorId,
      debtorName: pending.debtorName,
      creditorId: pending.creditorId,
      creditorName: pending.creditorName,
      quantity: pending.quantity,
      kind: pending.kind,
      createdBy: pending.requestedBy
    })
    addHistory('approved', { pendingId, obligationId: obligation.id, groupId, actorId: senderId })
    saveLedger()
    await client.sendMessage(
      groupId,
      `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)} (#${obligation.id})`
    )
    return true
  }

  if (pending.action === 'return') {
    const obligation = applyReturn(pending, senderId)
    addHistory('approved', { pendingId, groupId, actorId: senderId })
    saveLedger()
    await client.sendMessage(
      groupId,
      obligation
        ? `✅ ההחזרה אושרה: ${pending.debtorName} החזיר ${pending.kind} ל${pending.creditorName}.`
        : '❌ החוב כבר לא קיים.'
    )
    return true
  }

  return true
}

async function handleDelete(groupId, senderId, text) {
  const match = normalizedCommand(text).match(/^(?:גזבר|גיזבר)\s+מחק\s+(\d+)$/u)
  if (!match) return false

  const id = Number(match[1])
  const obligation = ledger.obligations.find(item =>
    item.id === id && item.groupId === groupId && item.status === 'active' && item.quantity > 0
  )

  if (!obligation) {
    await client.sendMessage(groupId, '❌ לא נמצא חוב פתוח במספר הזה.')
    return true
  }

  if (!await sameUser(senderId, obligation.debtorId)) {
    await client.sendMessage(groupId, '❌ רק מי שחייב יכול למחוק את החוב שלו.')
    return true
  }

  obligation.status = 'deleted'
  obligation.deletedAt = new Date().toISOString()
  obligation.deletedBy = senderId
  addHistory('deleted', { obligationId: id, groupId, actorId: senderId })
  saveLedger()
  await client.sendMessage(groupId, `🗑️ חוב #${id} נמחק.`)
  return true
}

async function showGroups(selfId) {
  const chats = await client.getChats()
  const groups = chats.filter(item => item.isGroup).sort((a, b) => (a.name || '').localeCompare(b.name || '', 'he'))

  if (!groups.length) {
    pendingGroupSelection = null
    await client.sendMessage(selfId, 'לא נמצאו קבוצות WhatsApp.')
    return
  }

  pendingGroupSelection = groups.map(group => ({ id: group.id._serialized, name: group.name || 'קבוצה ללא שם' }))
  const lines = pendingGroupSelection.map((group, index) => `${index + 1}. ${group.name}`)
  await client.sendMessage(selfId, ['🔗 *חיבור קבוצה*', '', ...lines, '', 'שלח את מספר הקבוצה שברצונך לחבר.'].join('\n'))
}

async function connectSelectedGroup(selfId, value) {
  if (!pendingGroupSelection) return false
  const number = Number(value)
  if (!Number.isInteger(number) || number < 1 || number > pendingGroupSelection.length) {
    await client.sendMessage(selfId, '❌ מספר קבוצה לא תקין.')
    return true
  }

  const group = pendingGroupSelection[number - 1]
  pendingGroupSelection = null

  if (!config.connectedGroups.some(item => item.id === group.id)) {
    config.connectedGroups.push(group)
    saveConfig(config)
    await client.sendMessage(selfId, `✅ הקבוצה *${group.name}* חוברה להגיזבר.`)
  } else {
    await client.sendMessage(selfId, `ℹ️ הקבוצה *${group.name}* כבר מחוברת.`)
  }
  return true
}

async function showConnectedGroups(selfId) {
  if (!config.connectedGroups.length) {
    await client.sendMessage(selfId, 'אין כרגע קבוצות מחוברות.')
    return
  }
  const lines = config.connectedGroups.map((group, index) => `${index + 1}. ${group.name}`)
  await client.sendMessage(selfId, ['👥 *קבוצות מחוברות*', '', ...lines].join('\n'))
}

async function handleGroupMessage(msg) {
  const groupId = groupIdForMessage(msg)
  if (!groupId || !isConnectedGroup(groupId)) return false

  const senderId = senderIdForGroupMessage(msg)
  const rawText = (msg.body || '').trim()
  if (!senderId || !rawText) return true

  const command = normalizedCommand(rawText)

  if (['גזבר', 'גיזבר', 'עזרה'].includes(command)) {
    await client.sendMessage(groupId, groupHelpText())
    return true
  }

  if (command === 'גזבר חובות' || command === 'גיזבר חובות' || command === 'חובות') {
    await client.sendMessage(groupId, debtSummary(groupId))
    return true
  }

  if (await handleApproval(groupId, senderId, msg, rawText)) return true
  if (await handleDelete(groupId, senderId, rawText)) return true

  const create = parseCreateCommand(rawText)
  if (create) return handleCreate(groupId, senderId, msg, create)

  const returned = parseReturnCommand(rawText)
  if (returned) return handleReturn(groupId, senderId, msg, returned)

  return true
}

client.on('message_create', async msg => {
  try {
    if (await handleGroupMessage(msg)) return

    const selfId = await getSelfTargetId(msg)
    if (!selfId) return
    rememberSelfId(selfId)

    const rawText = (msg.body || '').trim()
    if (!rawText) return

    const command = normalizedCommand(rawText)
    if (command === 'גיזבר' || command === 'גזבר') {
      pendingGroupSelection = null
      await client.sendMessage(selfId, mainMenu())
      return
    }

    if (pendingGroupSelection && /^\d+$/.test(rawText)) {
      await connectSelectedGroup(selfId, rawText)
      return
    }

    const text = menuChoice(command)
    if (text === 'עזרה') {
      pendingGroupSelection = null
      await client.sendMessage(selfId, mainMenu())
    } else if (text === 'חיבור קבוצה') {
      await showGroups(selfId)
    } else if (text === 'קבוצות מחוברות') {
      await showConnectedGroups(selfId)
    } else if (['מצב חובות', 'אישורים ממתינים', 'היסטוריה', 'הגדרות'].includes(text)) {
      await client.sendMessage(selfId, '🚧 הפונקציה הזו תתווסף בשלב הבא.')
    }
  } catch (err) {
    console.error('❌ שגיאה בטיפול בהודעה:', err)
  }
})

client.initialize().catch(err => {
  console.error('❌ שגיאת הפעלה:', err)
  setTimeout(() => process.exit(1), 250)
})
