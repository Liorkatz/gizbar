const fs = require('fs')
const path = require('path')
const puppeteer = require('puppeteer')
const { Client } = require('whatsapp-web.js')

const DEBUG_DIR = '/app/debug'
const CONTROL_DIR = path.join(DEBUG_DIR, 'deploy-control')
const CONFIG_FILE = '/app/data/config.json'
const DEPLOY_MARKER = '/app/live/.deployed_commit'
const REQUEST_FILE = path.join(CONTROL_DIR, 'pre_update_request.json')
const PRE_ACK_FILE = path.join(CONTROL_DIR, 'pre_update_ack.json')
const TIMING_FILE = path.join(CONTROL_DIR, 'deploy_timing.json')
const SERVICE_ACK_FILE = path.join(CONTROL_DIR, 'update_service_ack.json')
const READY_ACK_FILE = path.join(CONTROL_DIR, 'update_ready_ack.json')
const COMPLETE_ACK_FILE = path.join(CONTROL_DIR, 'update_complete_ack.json')

let gizbarClient = null
let lastRequestToken = null
let readySeen = false
let completionScheduledFor = null
let restartScheduled = false

const originalPuppeteerLaunch = puppeteer.launch.bind(puppeteer)
puppeteer.launch = async function timedPuppeteerLaunch(...args) {
  const launchAt = Date.now()
  console.log(`⏱️ STARTUP_PHASE chromium_launch_start=${launchAt}`)
  const browser = await originalPuppeteerLaunch(...args)
  console.log(`⏱️ STARTUP_PHASE chromium_launch_ms=${Date.now() - launchAt}`)
  try {
    const pages = await browser.pages()
    for (const page of pages) {
      if (page.__gizbarGotoTimed) continue
      page.__gizbarGotoTimed = true
      const originalGoto = page.goto.bind(page)
      page.goto = async (...gotoArgs) => {
        const gotoAt = Date.now()
        console.log(`⏱️ STARTUP_PHASE page_goto_start=${gotoAt}`)
        try {
          return await originalGoto(...gotoArgs)
        } finally {
          console.log(`⏱️ STARTUP_PHASE page_goto_ms=${Date.now() - gotoAt}`)
        }
      }
    }
  } catch (err) {
    console.error('⚠️ STARTUP_PHASE instrumentation failed:', err?.message || err)
  }
  return browser
}

function normalizeCommit(value) {
  const text = typeof value === 'string' ? value.trim() : ''
  return /^[0-9a-f]{40}$/i.test(text) ? text.toLowerCase() : null
}

function readText(file) {
  try {
    return fs.readFileSync(file, 'utf8').trim()
  } catch {
    return ''
  }
}

function readBootCommit() {
  for (const file of [
    '/app/live/.git/refs/remotes/origin/main',
    '/app/live/.git/FETCH_HEAD'
  ]) {
    const value = normalizeCommit(readText(file).split(/\s+/, 1)[0])
    if (value) return value
  }
  return null
}

const BOOT_COMMIT = readBootCommit()

try {
  fs.mkdirSync(CONTROL_DIR, { recursive: true, mode: 0o777 })
  fs.chmodSync(CONTROL_DIR, 0o777)
} catch (err) {
  console.error('⚠️ DEPLOY_CONTROL_DIR_FAILED:', err?.message || err)
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return null
  }
}

function writeJson(file, value) {
  const tmp = `${file}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), { mode: 0o666 })
  fs.chmodSync(tmp, 0o666)
  fs.renameSync(tmp, file)
  try { fs.chmodSync(file, 0o666) } catch {}
}

function adminTarget() {
  const config = readJson(CONFIG_FILE) || {}
  return config.adminSelfId || gizbarClient?.info?.wid?._serialized || null
}

function shortCommit(value) {
  return typeof value === 'string' && value.length >= 7 ? value.slice(0, 7) : 'unknown'
}

function waitForMessageAck(messageIdRef, minAck = 2, timeoutMs = 12000) {
  return new Promise(resolve => {
    let timer = null
    const finish = result => {
      if (timer) clearTimeout(timer)
      gizbarClient?.removeListener('message_ack', onAck)
      resolve(result)
    }
    const onAck = (msg, ack) => {
      const currentId = messageIdRef()
      if (!currentId) return
      if (msg?.id?._serialized !== currentId) return
      if (Number(ack) >= minAck) finish({ ack: Number(ack) })
    }
    gizbarClient?.on('message_ack', onAck)
    timer = setTimeout(() => finish(null), timeoutMs)
  })
}

async function sendAndConfirm(target, text, minAck = 2, timeoutMs = 12000) {
  let sentId = null
  const waiter = waitForMessageAck(() => sentId, minAck, timeoutMs)
  const sent = await gizbarClient.sendMessage(target, text)
  sentId = sent?.id?._serialized || null

  if (Number(sent?.ack) >= minAck) {
    return { sent, ack: Number(sent.ack) }
  }

  const confirmed = await waiter
  return { sent, ack: confirmed?.ack ?? null }
}

async function waitForToken(file, token, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const value = readJson(file)
    if (value?.token === token) return value
    await new Promise(resolve => setTimeout(resolve, 250))
  }
  return null
}

async function sendPreUpdateNotice(request) {
  if (!gizbarClient || !readySeen || !request?.token || request.token === lastRequestToken) return

  const previous = readJson(PRE_ACK_FILE)
  if (previous?.token === request.token) {
    lastRequestToken = request.token
    return
  }

  const target = adminTarget()
  if (!target) return

  lastRequestToken = request.token
  const sentAtMs = Date.now()

  try {
    const text = [
      '1/3 📤 קוד חדש נשלח ל-GH',
      `Ver: ${shortCommit(request.commit)}`
    ].join('\n')
    const sent = await gizbarClient.sendMessage(target, text)

    // Do not retry this stage on missing WhatsApp ACKs.  A self-chat can
    // report ACKs late or out of order, which previously caused a resend loop.
    // Give the current WhatsApp session time to flush the message before
    // allowing the deploy helper to restart the container.
    await new Promise(resolve => setTimeout(resolve, 1800))

    writeJson(PRE_ACK_FILE, {
      token: request.token,
      commit: request.commit || null,
      sentAtMs,
      sentAt: new Date(sentAtMs).toISOString(),
      target,
      messageId: sent?.id?._serialized || null
    })
    console.log(`✅ PRE_UPDATE_NOTICE_SENT_ONCE token=${request.token} commit=${shortCommit(request.commit)}`)
  } catch (err) {
    console.error('❌ PRE_UPDATE_NOTICE_FAILED:', err?.message || err)
  }
}

async function announceServiceUp(timing) {
  if (!gizbarClient || !timing?.token) return
  const previous = readJson(SERVICE_ACK_FILE)
  if (previous?.token === timing.token) return

  const target = adminTarget()
  if (!target) return

  try {
    const sent = await gizbarClient.sendMessage(target, '2/3 🔄 השירות עלה מחדש')
    await new Promise(resolve => setTimeout(resolve, 1200))
    writeJson(SERVICE_ACK_FILE, {
      token: timing.token,
      commit: timing.commit || null,
      sentAtMs: Date.now(),
      messageId: sent?.id?._serialized || null
    })
    console.log(`✅ UPDATE_SERVICE_NOTICE_SENT_ONCE token=${timing.token}`)
  } catch (err) {
    console.error('❌ UPDATE_SERVICE_NOTICE_FAILED:', err?.message || err)
  }
}

async function announceCompleted(timing, readyAtMs) {
  if (!gizbarClient || !timing?.token || completionScheduledFor === timing.token) return
  const previous = readJson(COMPLETE_ACK_FILE)
  if (previous?.token === timing.token) return

  completionScheduledFor = timing.token
  const target = adminTarget()
  if (!target) {
    completionScheduledFor = null
    return
  }

  const startedAtMs = Number(timing.startedAtMs) || readyAtMs
  const elapsedMs = Math.max(0, readyAtMs - startedAtMs)
  const elapsedSec = (elapsedMs / 1000).toFixed(1)

  setTimeout(async () => {
    const text = [
      '3/3 ✅ הגיזבר פעיל',
      `Ver: ${shortCommit(timing.commit)}`
    ].join('\n')

    try {
      const sent = await gizbarClient.sendMessage(target, text)
      writeJson(COMPLETE_ACK_FILE, {
        token: timing.token,
        commit: timing.commit || null,
        readyAtMs,
        startedAtMs,
        elapsedMs,
        sentAtMs: Date.now(),
        messageId: sent?.id?._serialized || null
      })
      console.log(`✅ UPDATE_DURATION_SENT token=${timing.token} elapsed_ms=${elapsedMs}`)
    } catch (err) {
      completionScheduledFor = null
      console.error('❌ UPDATE_DURATION_NOTICE_FAILED:', err?.message || err)
    }
  }, 3500)
}

function watchDeployMarker() {
  if (!BOOT_COMMIT || restartScheduled) return
  const deployed = normalizeCommit(readText(DEPLOY_MARKER))
  if (!deployed || deployed === BOOT_COMMIT) return

  restartScheduled = true
  console.log(`🔁 DEPLOY_MARKER_CHANGED boot=${shortCommit(BOOT_COMMIT)} deployed=${shortCommit(deployed)}; restarting gracefully`)
  setTimeout(() => {
    try {
      process.kill(process.pid, 'SIGTERM')
    } catch {
      process.exit(0)
    }
  }, 500)
}

const originalInitialize = Client.prototype.initialize
Client.prototype.initialize = async function patchedInitialize(...args) {
  gizbarClient = this
  const initializeAt = Date.now()
  console.log(`⏱️ STARTUP_PHASE initialize_start=${initializeAt}`)

  if (this.options?.puppeteer?.args) {
    this.options.puppeteer.args = this.options.puppeteer.args.filter(arg => arg !== '--disable-dev-shm-usage')
    console.log('✅ CHROMIUM_SHM_MODE_ACTIVE')
  }

  this.once('authenticated', () => {
    console.log(`⏱️ STARTUP_PHASE authenticated_ms=${Date.now() - initializeAt}`)
    const timing = readJson(TIMING_FILE)
    if (timing?.token) {
      setTimeout(() => void announceServiceUp(timing), 1500)
    }
  })

  this.once('ready', () => {
    readySeen = true
    const readyAtMs = Date.now()
    console.log(`⏱️ STARTUP_PHASE ready_ms=${readyAtMs - initializeAt}`)
    const timing = readJson(TIMING_FILE)
    if (timing?.token) {
      writeJson(READY_ACK_FILE, {
        token: timing.token,
        commit: timing.commit || null,
        startedAtMs: timing.startedAtMs || null,
        readyAtMs,
        elapsedMs: timing.startedAtMs ? Math.max(0, readyAtMs - Number(timing.startedAtMs)) : null
      })
      console.log(`✅ UPDATE_READY_ACK token=${timing.token} elapsed_ms=${timing.startedAtMs ? Math.max(0, readyAtMs - Number(timing.startedAtMs)) : 'unknown'}`)
      void (async () => {
        const serviceAck = await waitForToken(SERVICE_ACK_FILE, timing.token, 20000)
        if (!serviceAck) {
          console.error(`❌ UPDATE_SEQUENCE_FAILED token=${timing.token}: 2/3 delivery was not confirmed`)
          return
        }
        await new Promise(resolve => setTimeout(resolve, 1000))
        void announceCompleted(timing, readyAtMs)
      })()
    }
  })

  return originalInitialize.apply(this, args)
}

setInterval(() => {
  const request = readJson(REQUEST_FILE)
  if (request?.token) void sendPreUpdateNotice(request)
}, 250).unref()

setInterval(watchDeployMarker, 500).unref()

console.log(`✅ DEPLOY_NOTICE_BRIDGE_ACTIVE boot=${shortCommit(BOOT_COMMIT)}`)
require('./group_list_safe_boot.js')
