const fs = require('fs')
const Module = require('module')

const RUNNER_PATH = '/app/live/runner.js'

function installGroupReturns(ctx) {
  const {
    client, getLedger, saveLedger, getConfig,
    addHistory, debtKindText, saveObligation
  } = ctx

  const FULL_KIND_WORDS = new Set(['מלאה', 'מלאות', 'מלא', 'מלאים', 'מליאה', 'מליאות'])
  const REDUCED_KIND_WORDS = new Set([
    'מצומצמת', 'מצומצמות', 'מצומצת', 'מצומצות',
    'מצמצמת', 'מצמצמות', 'מצומצם', 'מצומצמים'
  ])
  const KIND_PATTERN = [...FULL_KIND_WORDS, ...REDUCED_KIND_WORDS]
    .sort((a, b) => b.length - a.length)
    .join('|')

  const norm = text => (text || '')
    .replace(/\u00a0/gu, ' ')
    .trim()
    .replace(/\s+/gu, ' ')
    .replace(/[!?.,;:]+$/u, '')
    .trim()

  const normalizeReturn = text => norm(text)
    .replace(/(^|\s)החזירה(?=\s|$)/gu, '$1החזיר')
    .replace(/(^|\s)החזיר+(?=\s|$)/gu, '$1החזיר')
    .replace(/(^|\s)החזרתי+(?=\s|$)/gu, '$1החזרתי')

  const kind = value => {
    if (FULL_KIND_WORDS.has(value)) return 'מלאה'
    if (REDUCED_KIND_WORDS.has(value)) return 'מצומצמת'
    return null
  }

  const isGroupId = value => typeof value === 'string' && value.endsWith('@g.us')
  const groupIdFor = msg => [msg?.from, msg?.to, msg?.id?.remote].find(isGroupId) || null
  const connected = gid => (getConfig().connectedGroups || []).some(g => g.id === gid)
  const senderIdFor = msg => msg?.fromMe ? (client.info?.wid?._serialized || null) : (msg?.author || null)
  const extractId = value => typeof value === 'string' ? value : (value?._serialized || value?.id?._serialized || null)
  const contactId = c => c?.id?._serialized || null
  const contactName = c => c?.pushname || c?.name || c?.shortName || c?.number || contactId(c) || 'משתמש'

  async function sameUser(a, b) {
    if (!a || !b) return false
    if (a === b) return true
    try {
      const [ca, cb] = await Promise.all([client.getContactById(a), client.getContactById(b)])
      if (ca?.number && cb?.number && ca.number === cb.number) return true
      return Boolean(ca?.id?.user && cb?.id?.user && ca.id.user === cb.id.user)
    } catch {
      return false
    }
  }

  async function mentions(msg) {
    const ids = (Array.isArray(msg?.mentionedIds) ? msg.mentionedIds : [])
      .map(extractId)
      .filter(Boolean)
    if (ids.length) {
      const out = []
      for (const id of ids.slice(0, 2)) {
        try { out.push(await client.getContactById(id)) } catch {}
      }
      if (out.length) return out
    }
    try {
      const out = await msg.getMentions()
      return Array.isArray(out) ? out.slice(0, 2) : []
    } catch {
      return []
    }
  }

  async function senderContact(senderId) {
    try { return await client.getContactById(senderId) } catch {}
    if (!senderId) return null
    return {
      id: { _serialized: senderId },
      pushname: client.info?.pushname || client.info?.me?.pushname || 'אני'
    }
  }

  function parseReturn(text) {
    const cleaned = normalizeReturn(text)
    const tail = cleaned.match(new RegExp(`\\s(?:(\\d+)\\s*)?(${KIND_PATTERN})$`, 'u'))

    if (/^(?:אני\s+)?החזרתי\s+(?:ל\s*)?@/u.test(cleaned)) {
      if (!tail) return null
      const quantity = tail[1] ? Number(tail[1]) : 1
      return { form: 'i_returned', quantity, kind: kind(tail[2]) }
    }

    if (/\sהחזיר\s+לי(?:\s|$)/u.test(cleaned)) {
      if (!tail) return null
      const quantity = tail[1] ? Number(tail[1]) : 1
      return { form: 'returned_to_me', quantity, kind: kind(tail[2]) }
    }

    const full = cleaned.match(new RegExp(`\\sהחזיר\\s+(?:(\\d+)\\s*)?(${KIND_PATTERN})\\s+(?:ל\\s*)?@`, 'u'))
    if (full) {
      const quantity = full[1] ? Number(full[1]) : 1
      return { form: 'full', quantity, kind: kind(full[2]) }
    }

    return null
  }

  async function matchingDebts(details) {
    const candidates = getLedger().obligations
      .filter(x => x.groupId === details.groupId && x.status === 'active' && x.quantity > 0 && x.kind === details.kind)
      .sort((a, b) => a.id - b.id)
    const matches = []
    for (const item of candidates) {
      if (!await sameUser(item.debtorId, details.debtorId)) continue
      if (!await sameUser(item.creditorId, details.creditorId)) continue
      matches.push(item)
    }
    return matches
  }

  async function applyReturnFlexible(details, actorId) {
    const quantity = Number.isInteger(details.quantity) && details.quantity > 0 ? details.quantity : 1
    const matches = await matchingDebts(details)
    const available = matches.reduce((sum, x) => sum + x.quantity, 0)
    if (available < quantity) return { ok: false, available }

    let left = quantity
    let first = null
    for (const item of matches) {
      if (left <= 0) break
      const take = Math.min(left, item.quantity)
      if (!first) first = item
      item.quantity -= take
      left -= take
      if (item.quantity <= 0) {
        item.quantity = 0
        item.status = 'returned'
        item.closedAt = new Date().toISOString()
      }
      addHistory('returned', {
        obligationId: item.id,
        groupId: details.groupId,
        actorId,
        quantity: take,
        kind: details.kind
      })
    }
    saveLedger()
    return { ok: true, first, remaining: available - quantity }
  }

  function returnText(details, result) {
    const q = details.quantity || 1
    const what = `${q} ${debtKindText(details.kind, q)}`
    const tail = result.remaining > 0
      ? ` נשארו ${result.remaining} ${debtKindText(details.kind, result.remaining)}.`
      : ' החוב מהסוג הזה נסגר.'
    return `✅ נרשמה החזרה: ${details.debtorName} החזיר ל${details.creditorName} ${what}.${tail}`
  }

  function approvalPrompt(name, details) {
    const q = details.quantity || 1
    return [
      `⏳ ממתין לאישור של ${name} להחזרה של ${q} ${debtKindText(details.kind, q)}.`,
      '*1. מאשר*',
      '*2. דוחה*',
      'אפשר גם לעשות Reply להודעה הזו ולכתוב *מאשר* או *דוחה*.'
    ].join('\n')
  }

  async function createReturnPending(details) {
    const ledger = getLedger()
    const pending = {
      id: ledger.nextId,
      status: 'pending',
      createdAt: new Date().toISOString(),
      action: 'return',
      ...details
    }
    ledger.nextId += 1
    ledger.pending.push(pending)
    addHistory('approval_requested', {
      pendingId: pending.id,
      groupId: pending.groupId,
      actorId: pending.requestedBy,
      action: 'return'
    })
    saveLedger()
    const sent = await client.sendMessage(details.groupId, approvalPrompt(details.debtorName, details))
    if (sent?.id?._serialized) {
      pending.approvalMessageId = sent.id._serialized
      saveLedger()
    }
    return pending
  }

  async function handleReturn(msg, gid, senderId, parsed) {
    if (!parsed.kind || !Number.isInteger(parsed.quantity) || parsed.quantity <= 0) return true
    const tagged = await mentions(msg)
    let debtor = null
    let creditor = null
    const sender = await senderContact(senderId)

    if (parsed.form === 'i_returned') {
      if (!sender || tagged.length < 1) {
        await client.sendMessage(gid, '❌ צריך לתייג את מי שקיבל את ההחזר.')
        return true
      }
      debtor = sender
      creditor = tagged[0]
    } else if (parsed.form === 'returned_to_me') {
      if (!sender || tagged.length < 1) {
        await client.sendMessage(gid, '❌ צריך לתייג את מי שהחזיר.')
        return true
      }
      debtor = tagged[0]
      creditor = sender
    } else {
      if (tagged.length < 2) {
        await client.sendMessage(gid, '❌ צריך לתייג את מי שהחזיר ואת מי שקיבל.')
        return true
      }
      ;[debtor, creditor] = tagged
    }

    const details = {
      groupId: gid,
      debtorId: contactId(debtor),
      debtorName: contactName(debtor),
      creditorId: contactId(creditor),
      creditorName: contactName(creditor),
      quantity: parsed.quantity,
      kind: parsed.kind,
      requestedBy: senderId
    }

    if (!details.debtorId || !details.creditorId || await sameUser(details.debtorId, details.creditorId)) {
      await client.sendMessage(gid, '❌ המחזיר והמקבל צריכים להיות שני אנשים שונים.')
      return true
    }

    const matches = await matchingDebts(details)
    const available = matches.reduce((sum, x) => sum + x.quantity, 0)
    if (!available) {
      await client.sendMessage(gid, `❌ לא נמצא חוב ${details.kind} מתאים.`)
      return true
    }
    if (available < details.quantity) {
      await client.sendMessage(gid, `❌ קיימות רק ${available} ${debtKindText(details.kind, available)} להחזרה.`)
      return true
    }

    if (await sameUser(senderId, details.debtorId)) {
      const result = await applyReturnFlexible(details, senderId)
      await client.sendMessage(gid, returnText(details, result))
      return true
    }

    await createReturnPending(details)
    return true
  }

  function decision(text) {
    const c = norm(text)
    if (c === '1' || c === 'מאשר' || c === 'מאשרת') return { action: 'approve', id: null }
    if (c === '2' || c === 'דוחה') return { action: 'reject', id: null }
    const m = c.match(/^(מאשר|מאשרת|דוחה)\s+(\d+)$/u)
    if (!m) return null
    return { action: m[1] === 'דוחה' ? 'reject' : 'approve', id: Number(m[2]) }
  }

  async function quotedId(msg) {
    if (!msg?.hasQuotedMsg || typeof msg.getQuotedMessage !== 'function') return null
    try {
      const quoted = await msg.getQuotedMessage()
      return quoted?.id?._serialized || null
    } catch {
      return null
    }
  }

  async function pendingForSender(gid, senderId) {
    const out = []
    for (const p of getLedger().pending) {
      if (p.groupId !== gid || p.status !== 'pending') continue
      if (await sameUser(senderId, p.debtorId)) out.push(p)
    }
    return out
  }

  async function handleApproval(msg, gid, senderId, dec) {
    let pending = null
    if (dec.id) {
      pending = getLedger().pending.find(p => p.id === dec.id && p.groupId === gid && p.status === 'pending') || null
      if (!pending) return true
    } else {
      const candidates = await pendingForSender(gid, senderId)
      if (!candidates.length) return true
      const qid = await quotedId(msg)
      if (qid) {
        pending = candidates.find(p => p.approvalMessageId === qid) || null
        if (!pending) {
          await client.sendMessage(gid, '❌ ה-Reply לא מצביע על בקשת אישור פעילה שלך.')
          return true
        }
      } else if (candidates.length === 1) {
        pending = candidates[0]
      } else {
        await client.sendMessage(gid, 'יש לך כמה אישורים ממתינים. בצע Reply להודעת האישור הרצויה וכתוב *מאשר* או *דוחה*.')
        return true
      }
    }

    if (!await sameUser(senderId, pending.debtorId)) {
      await client.sendMessage(gid, '❌ רק האדם שמופיע כחייב יכול לאשר או לדחות.')
      return true
    }

    if (dec.action === 'reject') {
      pending.status = 'rejected'
      pending.resolvedAt = new Date().toISOString()
      pending.resolvedBy = senderId
      addHistory('rejected', { pendingId: pending.id, groupId: gid, actorId: senderId })
      saveLedger()
      await client.sendMessage(gid, '❌ הבקשה נדחתה.')
      return true
    }

    if (pending.action === 'create') {
      pending.status = 'approved'
      pending.resolvedAt = new Date().toISOString()
      pending.resolvedBy = senderId
      const obligation = saveObligation({
        groupId: gid,
        debtorId: pending.debtorId,
        debtorName: pending.debtorName,
        creditorId: pending.creditorId,
        creditorName: pending.creditorName,
        quantity: pending.quantity,
        kind: pending.kind,
        createdBy: pending.requestedBy
      })
      addHistory('approved', { pendingId: pending.id, obligationId: obligation.id, groupId: gid, actorId: senderId })
      saveLedger()
      await client.sendMessage(gid, `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)} (#${obligation.id})`)
      return true
    }

    if (pending.action === 'return') {
      const result = await applyReturnFlexible(pending, senderId)
      if (!result.ok) {
        await client.sendMessage(gid, result.available
          ? `❌ לא ניתן לאשר: נשארו רק ${result.available} ${debtKindText(pending.kind, result.available)} בחוב.`
          : '❌ לא ניתן לאשר: החוב כבר לא קיים.')
        return true
      }
      pending.status = 'approved'
      pending.resolvedAt = new Date().toISOString()
      pending.resolvedBy = senderId
      addHistory('approved', { pendingId: pending.id, obligationId: result.first?.id || null, groupId: gid, actorId: senderId })
      saveLedger()
      await client.sendMessage(gid, returnText(pending, result))
      return true
    }

    return true
  }

  function helpText() {
    return [
      '💼 *הגיזבר*',
      '• פתיחת חוב: *@שי חייב לי מלאה* / *אני חייב @שי 2 מלאות*',
      '• החזרה שלי: *החזרתי @שי מלאה* / *החזרתי ל @שי 2 מלאות*',
      '• החזיר לי: *@שי החזיר לי מלאה*',
      '• החזרה מפורשת: *@שי החזיר 2 מלאות ל@ליאור*',
      '• אישור: *1* / *מאשר* — דחייה: *2* / *דוחה*',
      '• אפשר לאשר מאוחר יותר ב-Reply להודעת האישור.',
      '• הצגת חובות: *גזבר חובות*'
    ].join('\n')
  }

  client.prependListener('message_create', msg => {
    const gid = groupIdFor(msg)
    if (!gid || !connected(gid)) return
    const senderId = senderIdFor(msg)
    const text = norm(msg.body)
    if (!senderId || !text) return

    if (['גזבר', 'גיזבר', 'עזרה'].includes(text)) {
      msg.__gizbarGroupReturnHandled = true
      void client.sendMessage(gid, helpText()).catch(err => console.error('❌ שגיאת עזרת קבוצה:', err))
      return
    }

    const dec = decision(text)
    if (dec) {
      msg.__gizbarGroupReturnHandled = true
      void handleApproval(msg, gid, senderId, dec).catch(err => console.error('❌ שגיאת אישור:', err))
      return
    }

    const parsed = parseReturn(text)
    if (!parsed) return
    msg.__gizbarGroupReturnHandled = true
    void handleReturn(msg, gid, senderId, parsed).catch(err => {
      console.error('❌ שגיאת החזרה:', err)
      void client.sendMessage(gid, '❌ הייתה שגיאה ברישום ההחזרה.').catch(() => {})
    })
  })
}

global.__GIZBAR_INSTALL_GROUP_RETURNS__ = installGroupReturns

let source = fs.readFileSync(RUNNER_PATH, 'utf8')
const installNeedle = "  saveObligation,\n  applyReturn\n})\n\n`"
if (!source.includes(installNeedle)) throw new Error('Cannot install group returns: admin context hook not found')
source = source.replace(installNeedle, "  saveObligation,\n  applyReturn\n})\nglobal.__GIZBAR_INSTALL_GROUP_RETURNS__({\n  client,\n  getLedger: () => ledger,\n  saveLedger,\n  getConfig: () => config,\n  addHistory,\n  debtKindText,\n  saveObligation\n})\n\n`")
source = source.replace(
  'if (msg?.__gizbarAdminHandled) return',
  'if (msg?.__gizbarAdminHandled || msg?.__gizbarGroupReturnHandled) return'
)

const mod = new Module(RUNNER_PATH, module)
mod.filename = RUNNER_PATH
mod.paths = Module._nodeModulePaths('/app/live')
mod._compile(source, RUNNER_PATH)
