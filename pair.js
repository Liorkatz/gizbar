const { Client, LocalAuth } = require('whatsapp-web.js')
const fs = require('fs')

const PHONE = '972502135064'
const AUTH_SESSION_DIR = '/app/.wwebjs_auth/session'

for (const name of ['SingletonSocket', 'SingletonCookie', 'SingletonLock']) {
  try {
    fs.rmSync(`${AUTH_SESSION_DIR}/${name}`, { force: true })
  } catch {}
}

process.title = 'gizbar:pairing'

const client = new Client({
  authStrategy: new LocalAuth({ dataPath: '/app/.wwebjs_auth' }),
  pairWithPhoneNumber: {
    phoneNumber: PHONE,
    showNotification: true,
    intervalMs: 180000
  },
  puppeteer: {
    headless: true,
    executablePath: '/usr/bin/chromium',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage']
  }
})

client.on('code', code => {
  console.log(`PAIRING_CODE=${code}`)
})

client.on('authenticated', () => {
  console.log('PAIRING_AUTHENTICATED')
})

client.on('ready', () => {
  process.title = 'gizbar:pair-ready'
  console.log('PAIRING_READY')
})

client.on('auth_failure', msg => {
  console.error('PAIRING_AUTH_FAILURE', msg)
})

client.on('disconnected', reason => {
  console.error('PAIRING_DISCONNECTED', reason)
})

client.initialize().catch(err => {
  console.error('PAIRING_INIT_ERROR', err)
  setTimeout(() => process.exit(1), 250)
})
