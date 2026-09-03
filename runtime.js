const fs = require('fs')

const RUNNER_PATH = '/app/live/runner.js'
const GROUP_RETURNS_PATH = '/app/live/group_returns.js'
const originalReadFileSync = fs.readFileSync.bind(fs)

fs.readFileSync = function patchedReadFileSync(path, ...args) {
  const value = originalReadFileSync(path, ...args)
  if (String(path) !== RUNNER_PATH) return value

  let source = Buffer.isBuffer(value) ? value.toString('utf8') : String(value)

  const marker = "  let sortMode = 'group'\n"
  if (!source.includes(marker)) {
    throw new Error('Admin panel guard: state marker not found')
  }

  // All messages emitted by the private admin panel go through adminSend().
  // Their bodies are registered before WhatsApp emits message_create, so the
  // panel can ignore its own output while still accepting messages the admin
  // sends from Message Yourself (which are also fromMe=true).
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
  return source
}

require(GROUP_RETURNS_PATH)
