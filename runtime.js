const fs = require('fs')

const RUNNER_PATH = '/app/live/runner.js'
const GROUP_HELP_PATH = '/app/live/group_help.js'
const originalReadFileSync = fs.readFileSync.bind(fs)

fs.readFileSync = function patchedReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  if (String(path) !== RUNNER_PATH) return value

  let source = Buffer.isBuffer(value) ? value.toString('utf8') : String(value)

  const marker = "  let sortMode = 'group'\n"
  if (!source.includes(marker)) {
    throw new Error('Admin panel guard: state marker not found')
  }

  // If there is only one connected group, go straight to it instead of
  // asking the admin to choose a group every time.
  const chooseGroupNeedle = `  async function chooseGroup(target, action, label, allowAll=true) {
    const gs = groups()
    if (!gs.length) return client.sendMessage(target,'❌ אין קבוצות מחוברות.')
    state = {mode:'select_group',action,allowAll}`
  const chooseGroupReplacement = `  async function chooseGroup(target, action, label, allowAll=true) {
    const gs = groups()
    if (!gs.length) return client.sendMessage(target,'❌ אין קבוצות מחוברות.')
    if (gs.length === 1) return runAction(target, action, gs[0].id)
    state = {mode:'select_group',action,allowAll}`
  if (!source.includes(chooseGroupNeedle)) {
    throw new Error('Single-group shortcut: chooseGroup marker not found')
  }
  source = source.replace(chooseGroupNeedle, chooseGroupReplacement)

  // Human-facing labels: keep internal numeric IDs, but do not expose the
  // technical # / P# notation in the private admin panel.
  source = source
    .replace("return `#${x.id} ${g}${x.debtorName} → ${x.creditorName}: ${kindText(x)}`", "return `חוב ${x.id} ${g}${x.debtorName} → ${x.creditorName}: ${kindText(x)}${x.reason ? ` — סיבה: ${x.reason}` : ''}`")
    .replace("return `P#${x.id} ${g}${d}`", "return `בקשה ${x.id} ${g}${d}`")
    .replace("'פעולות: *הקפץ P#* | *אשר P#* | *דחה P#*\\n0. חזרה'", "'פעולות: *הקפץ 3* | *אשר 3* | *דחה 3*\\n0. חזרה'")
    .replace("const ref=x.obligationId?` חוב #${x.obligationId}`:x.pendingId?` בקשה P#${x.pendingId}`:''", "const ref=x.obligationId?` חוב ${x.obligationId}`:x.pendingId?` בקשה ${x.pendingId}`:''")
    .replace("`מיון: *${sortMode}*\\nפקודות: *מחק #* | *הקפץ #* | *מיון*\\n0. חזרה`", "`מיון: *${({group:'לפי קבוצה',debtor:'לפי חייב',creditor:'לפי זכאי',kind:'לפי סוג',newest:'החדשים קודם',oldest:'הישנים קודם'})[sortMode] || sortMode}*\\nפקודות: *מחק 3* | *הקפץ חוב 3* | *מיון*\\n0. חזרה`")
    .replace("'פקודה: *חדש #*\\n0. חזרה'", "'פקודה: *חדש 3*\\n0. חזרה'")
    .replace("`✅ המיון שונה ל-*${sortMode}*.`", "`✅ המיון שונה ל-*${({group:'לפי קבוצה',debtor:'לפי חייב',creditor:'לפי זכאי',kind:'לפי סוג',newest:'החדשים קודם',oldest:'הישנים קודם'})[sortMode] || sortMode}*.`")
    .replace("'• *מחק #* — מחיקת חוב בשקט.'", "'• *מחק 3* — מחיקת חוב לפי המספר שלו.'")
    .replace("'• *חדש #* — חידוש חוב שנסגר/נמחק.'", "'• *חדש 3* — חידוש חוב לפי המספר שלו.'")
    .replace("'• *הקפץ #* — תזכורת לחוב בקבוצה.'", "'• *הקפץ חוב 3* — תזכורת לחוב לפי המספר שלו.'")
    .replace("'• *הקפץ P#* — בקשת אישור מחדש.'", "'• *הקפץ 3* — הקפצת בקשה מתוך מסך האישורים.'")
    .replace("'• *אשר P#* / *דחה P#* — טיפול מנהל.'", "'• *אשר 3* / *דחה 3* — טיפול בבקשה לפי המספר שלה.'")

  // In the pending-approvals screen, the short command "הקפץ 3" means
  // pending request 3. Elsewhere, use "הקפץ חוב 3" for a debt, which avoids
  // ambiguity while keeping the pending screen concise.
  source = source
    .replace("const b=text.match(/^הקפץ\\s+P#?(\\d+)$/u);", "const b=state.mode==='pending' ? text.match(/^הקפץ\\s+(?:בקשה\\s+|P#?)?(\\d+)$/u) : text.match(/^הקפץ\\s+(?:בקשה\\s+|P#?)(\\d+)$/u);")
    .replace("const bd=commandId(text,'הקפץ');", "const debtBump=text.match(/^הקפץ\\s+(?:חוב\\s+)?#?(\\d+)$/u); const bd=debtBump?Number(debtBump[1]):null;")
    .replace("const ap=text.match(/^אשר\\s+P#?(\\d+)$/u);", "const ap=text.match(/^אשר\\s+(?:בקשה\\s+|P#?)?(\\d+)$/u);")
    .replace("const rp=text.match(/^דחה\\s+P#?(\\d+)$/u);", "const rp=text.match(/^דחה\\s+(?:בקשה\\s+|P#?)?(\\d+)$/u);")

  // Remove internal debt IDs from group reminders created from the admin
  // panel. The ID remains visible only in the private management panel.
  source = source.replace("await client.sendMessage(x.groupId,['🔔 *תזכורת לחוב פתוח*',`${x.debtorName} חייב ל${x.creditorName} ${kindText(x)}.`,`#${x.id}`].join('\\n'))", "await client.sendMessage(x.groupId,['🔔 *תזכורת לחוב פתוח*',`${x.debtorName} חייב ל${x.creditorName} ${kindText(x)}${x.reason ? ` — סיבה: ${x.reason}` : ''}.`].join('\\n'))")

  // Every private-panel output is registered before WhatsApp emits
  // message_create. This prevents the panel from interpreting its own
  // responses as the admin's next menu choice.
  source = source.split('client.sendMessage(').join('adminSend(')

  const helper = `
  const adminOutboundBodies = new Map()

  function markAdminOutboundBody(text) {
    if (typeof text !== 'string' || !text) return
    const expiry = Date.now() + 20000
    const queue = adminOutboundBodies.get(text) || []
    queue.push(expiry)
    adminOutboundBodies.set(text, queue)
    const timer = setTimeout(() => {
      const current = adminOutboundBodies.get(text) || []
      const index = current.indexOf(expiry)
      if (index >= 0) current.splice(index, 1)
      if (current.length) adminOutboundBodies.set(text, current)
      else adminOutboundBodies.delete(text)
    }, 21000)
    timer.unref?.()
  }

  function consumeAdminOutboundBody(text) {
    if (typeof text !== 'string' || !text) return false
    const now = Date.now()
    const queue = (adminOutboundBodies.get(text) || []).filter(expiry => expiry > now)
    if (!queue.length) {
      adminOutboundBodies.delete(text)
      return false
    }
    queue.shift()
    if (queue.length) adminOutboundBodies.set(text, queue)
    else adminOutboundBodies.delete(text)
    return true
  }

  async function adminSend(target, text, ...options) {
    markAdminOutboundBody(text)
    try {
      return await client.sendMessage(target, text, ...options)
    } catch (err) {
      consumeAdminOutboundBody(text)
      throw err
    }
  }
`

  source = source.replace(marker, marker + helper)

  const listenerMarker = "    const target=selfTarget(msg)\n    if (!target) return\n"
  if (!source.includes(listenerMarker)) {
    throw new Error('Admin panel guard: listener marker not found')
  }
  source = source.replace(
    listenerMarker,
    listenerMarker + "    if (consumeAdminOutboundBody(msg.body)) return\n"
  )

  console.log('✅ ADMIN_PANEL_SELF_MESSAGE_GUARD_ACTIVE')
  console.log('✅ ADMIN_PANEL_SINGLE_GROUP_SHORTCUT_ACTIVE')
  console.log('✅ ADMIN_PANEL_HUMAN_IDS_ACTIVE')
  console.log('✅ ADMIN_PANEL_PENDING_SHORT_BUMP_ACTIVE')
  console.log('✅ ADMIN_PANEL_REASON_DISPLAY_ACTIVE')
  return source
}

require(GROUP_HELP_PATH)
