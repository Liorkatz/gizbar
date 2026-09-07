const fs = require('fs')

const RUNTIME_PATH = '/app/live/runtime.js'
const INDEX_PATH = '/app/live/index.js'
const RUNNER_PATH = '/app/live/runner.js'
const GROUP_RETURNS_PATH = '/app/live/group_returns.js'
const originalReadFileSync = fs.readFileSync.bind(fs)

function replaceRequired(source, needle, replacement, label) {
  if (!source.includes(needle)) throw new Error(`V5 patch failed: ${label}`)
  return source.replace(needle, replacement)
}

function patchIndex(source) {
  source = source.replace("GIZBAR-LEDGER-V4-2026-09-03", "GIZBAR-LEDGER-V5-2026-09-03")

  source = replaceRequired(
    source,
    "  const tail = cleaned.match(new RegExp(`\\\\s(?:(\\\\d+)\\\\s*)?(${DEBT_KIND_PATTERN})$`, 'u'))",
    "  const tail = cleaned.match(new RegExp(`\\\\s(?:(\\\\d+)\\\\s*)?(${DEBT_KIND_PATTERN})(?:\\\\s+(.+))?$`, 'u'))",
    'create free-text reason parser'
  )
  source = replaceRequired(
    source,
    "    kind,\n    form: iOwe ? 'i_owe' : owesMe ? 'owes_me' : 'full'",
    "    kind,\n    reason: tail[3] ? tail[3].trim().slice(0, 160) : null,\n    form: iOwe ? 'i_owe' : owesMe ? 'owes_me' : 'full'",
    'create reason result'
  )

  source = replaceRequired(
    source,
    "function saveObligation({ groupId, debtorId, debtorName, creditorId, creditorName, quantity, kind, createdBy }) {",
    "function saveObligation({ groupId, debtorId, debtorName, creditorId, creditorName, quantity, kind, reason, createdBy }) {",
    'save obligation reason signature'
  )
  source = replaceRequired(
    source,
    "    quantity,\n    kind,\n    status: 'active',",
    "    quantity,\n    kind,\n    reason: reason || null,\n    status: 'active',",
    'save obligation reason property'
  )
  source = replaceRequired(
    source,
    "    quantity: parsed.quantity,\n    kind: parsed.kind,\n    requestedBy: senderId",
    "    quantity: parsed.quantity,\n    kind: parsed.kind,\n    reason: parsed.reason || null,\n    requestedBy: senderId",
    'create details reason'
  )
  source = source.replace(
    "      kind: pending.kind,\n      createdBy: pending.requestedBy",
    "      kind: pending.kind,\n      reason: pending.reason || null,\n      createdBy: pending.requestedBy"
  )

  source = replaceRequired(
    source,
    "    `#${item.id} ${item.debtorName} → ${item.creditorName}: ${item.quantity} ${debtKindText(item.kind, item.quantity)}`",
    "    `${item.debtorName} → ${item.creditorName}: ${item.quantity} ${debtKindText(item.kind, item.quantity)}${item.reason ? ` — סיבה: ${item.reason}` : ''}`",
    'group debt summary reason'
  )
  source = replaceRequired(
    source,
    "      `✅ נרשם: ${details.debtorName} חייב ל${details.creditorName} ${details.quantity} ${debtKindText(details.kind, details.quantity)} (#${obligation.id})`",
    "      `✅ נרשם: ${details.debtorName} חייב ל${details.creditorName} ${details.quantity} ${debtKindText(details.kind, details.quantity)}${details.reason ? ` — סיבה: ${details.reason}` : ''}`",
    'group create confirmation reason'
  )
  source = replaceRequired(
    source,
    "      `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)} (#${obligation.id})`",
    "      `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)}${pending.reason ? ` — סיבה: ${pending.reason}` : ''}`",
    'group approved create reason'
  )

  source = replaceRequired(
    source,
    "    '*2. דוחה*',\n    'אפשר גם לעשות Reply להודעה הזו ולכתוב *מאשר* או *דוחה*.'\n",
    "    '*2. דוחה*'\n",
    'compact create approval prompt'
  )

  source = source.replace(
    "    '• פתיחת חוב: *@שי חייב לי מלאה* / *אני חייב @שי 2 מלאות*',\n    '• אפשר גם: *אני חייב ל @שי 2 מלאות*',",
    "    '• פתיחת חוב: *אני חייב ל @שי 2 מלאות ארוחת צהריים*',\n    '• אפשר להוסיף סיבה חופשית בסוף המשפט, בלי לכתוב „סיבה” או „הערה”.',"
  )

  source = source.replace("'• הצגת חובות: *גזבר חובות*'", "'• הצגת חובות: *גיזבר חובות*'")
  source = source.replace("['גזבר', 'גיזבר', 'עזרה']", "['גזבר', 'גיזבר', 'הגיזבר', 'עזרה']")
  source = source.replace("if (command === 'גיזבר' || command === 'גזבר')", "if (command === 'גיזבר' || command === 'גזבר' || command === 'הגיזבר')")
  source = source.replace("/^(?:גזבר|גיזבר)\\s+מחק\\s+(\\d+)$/u", "/^(?:גזבר|גיזבר|הגיזבר)\\s+מחק\\s+(\\d+)$/u")

  source = replaceRequired(
    source,
    "  void sendStartupNotice()",
    "  process.title = `gizbar:notified:${COMMIT_SHORT}`",
    'single private deploy notification'
  )

  console.log('✅ V5_INDEX_FEATURES_ACTIVE')
  return source
}

function patchRunner(source) {
  source = source.replace(
    "['גזבר','גיזבר','ניהול הגיזבר','תפריט']",
    "['גזבר','גיזבר','הגיזבר','ניהול הגיזבר','תפריט']"
  )
  source = source.replace(
    "['גזבר','גיזבר','ניהול הגיזבר','תפריט','חובות','אישורים','היסטוריה','ניהול','ניהול חובות','סגורים','מצב','תמונת מצב']",
    "['גזבר','גיזבר','הגיזבר','ניהול הגיזבר','תפריט','חובות','אישורים','היסטוריה','ניהול','ניהול חובות','סגורים','מצב','תמונת מצב']"
  )
  source = source.replace(
    "        : `${x.debtorName} → ${x.creditorName}: ${x.quantity} ${debtKindText(x.kind,x.quantity)}`",
    "        : `${x.debtorName} → ${x.creditorName}: ${x.quantity} ${debtKindText(x.kind,x.quantity)}${x.reason ? ` — סיבה: ${x.reason}` : ''}`"
  )
  source = source.replace(
    "const o=saveObligation({groupId:p.groupId,debtorId:p.debtorId,debtorName:p.debtorName,creditorId:p.creditorId,creditorName:p.creditorName,quantity:p.quantity,kind:p.kind,createdBy:p.requestedBy})",
    "const o=saveObligation({groupId:p.groupId,debtorId:p.debtorId,debtorName:p.debtorName,creditorId:p.creditorId,creditorName:p.creditorName,quantity:p.quantity,kind:p.kind,reason:p.reason||null,createdBy:p.requestedBy})"
  )
  source = source.replace(
    ": `${x.debtorName} חייב ל${x.creditorName} ${x.quantity} ${debtKindText(x.kind,x.quantity)}.`",
    ": `${x.debtorName} חייב ל${x.creditorName} ${x.quantity} ${debtKindText(x.kind,x.quantity)}${x.reason ? ` — סיבה: ${x.reason}` : ''}.`"
  )

  console.log('✅ V5_ADMIN_ALIAS_AND_REASON_ACTIVE')
  return source
}

function patchGroupReturns(source) {
  source = source.replace("['גזבר', 'גיזבר', 'עזרה']", "['גזבר', 'גיזבר', 'הגיזבר', 'עזרה']")

  source = replaceRequired(
    source,
    "const sent = await client.sendMessage(details.groupId, approvalPrompt(details.debtorName, details))",
    "const sent = await client.sendMessage(details.groupId, approvalPrompt(details.creditorName, details))",
    'return prompt recipient'
  )

  source = replaceRequired(
    source,
    "      '*2. דוחה*',\n      'אפשר גם לעשות Reply להודעה הזו ולכתוב *מאשר* או *דוחה*.'\n",
    "      '*2. דוחה*'\n",
    'compact return approval prompt'
  )

  source = replaceRequired(
    source,
    "    const tail = result.remaining > 0\n      ? ` נשארו ${result.remaining} ${debtKindText(details.kind, result.remaining)}.`\n      : ' החוב מהסוג הזה נסגר.'\n    return `✅ נרשמה החזרה: ${details.debtorName} החזיר ל${details.creditorName} ${what}.${tail}`",
    "    const summary = result.remaining > 0\n      ? `💼 *יתרה מול ${details.creditorName}:* ${result.remaining} ${debtKindText(details.kind, result.remaining)}`\n      : `💼 *אין יותר חובות ${debtKindText(details.kind, 2)} מול ${details.creditorName}.*`\n    return `✅ הוחזרה ${what} ל${details.creditorName}\\n${summary}`",
    'return balance summary'
  )

  source = replaceRequired(
    source,
    "    if (await sameUser(senderId, details.debtorId)) {\n      const result = await applyReturnFlexible(details, senderId)\n      await client.sendMessage(gid, returnText(details, result))\n      return true\n    }\n\n    await createReturnPending(details)",
    "    if (await sameUser(senderId, details.creditorId)) {\n      const result = await applyReturnFlexible(details, senderId)\n      await client.sendMessage(gid, returnText(details, result))\n      return true\n    }\n\n    await createReturnPending(details)",
    'creditor confirms return'
  )

  source = replaceRequired(
    source,
    "      if (await sameUser(senderId, p.debtorId)) out.push(p)",
    "      const approverId = p.action === 'return' ? p.creditorId : p.debtorId\n      if (await sameUser(senderId, approverId)) out.push(p)",
    'pending approver selection'
  )

  source = replaceRequired(
    source,
    "    if (!await sameUser(senderId, pending.debtorId)) {\n      await client.sendMessage(gid, '❌ רק האדם שמופיע כחייב יכול לאשר או לדחות.')\n      return true\n    }",
    "    const approverId = pending.action === 'return' ? pending.creditorId : pending.debtorId\n    if (!await sameUser(senderId, approverId)) {\n      await client.sendMessage(gid, pending.action === 'return'\n        ? '❌ רק מי שקיבל את ההחזר יכול לאשר או לדחות.'\n        : '❌ רק האדם שמופיע כחייב יכול לאשר או לדחות.')\n      return true\n    }",
    'approval authorization'
  )

  source = source.replace(
    "        kind: pending.kind,\n        createdBy: pending.requestedBy",
    "        kind: pending.kind,\n        reason: pending.reason || null,\n        createdBy: pending.requestedBy"
  )
  source = source.replace(
    "await client.sendMessage(gid, `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)} (#${obligation.id})`)",
    "await client.sendMessage(gid, `✅ אושר ונרשם: ${pending.debtorName} חייב ל${pending.creditorName} ${pending.quantity} ${debtKindText(pending.kind, pending.quantity)}${pending.reason ? ` — סיבה: ${pending.reason}` : ''}`)"
  )

  console.log('✅ V5_RETURN_CREDITOR_APPROVAL_ACTIVE')
  return source
}

fs.readFileSync = function v5ReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  const filename = String(path)
  if (![INDEX_PATH, RUNNER_PATH, GROUP_RETURNS_PATH].includes(filename)) return value

  const wasBuffer = Buffer.isBuffer(value)
  let source = wasBuffer ? value.toString('utf8') : String(value)

  if (filename === INDEX_PATH) source = patchIndex(source)
  if (filename === RUNNER_PATH) source = patchRunner(source)
  if (filename === GROUP_RETURNS_PATH) source = patchGroupReturns(source)

  return wasBuffer ? Buffer.from(source, 'utf8') : source
}

console.log('✅ GIZBAR_V5_FEATURE_LAYER_ACTIVE')
require(RUNTIME_PATH)
