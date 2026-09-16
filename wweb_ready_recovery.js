const { Client } = require('whatsapp-web.js')

const originalInitialize = Client.prototype.initialize

Client.prototype.initialize = async function gizbarReadyRecoveryInitialize(...args) {
  const client = this
  let ready = false
  let stopped = false

  client.once('ready', () => { ready = true })
  client.on('loading_screen', (percent, message) => {
    console.log(`⏳ WW_LOADING percent=${percent} message=${message || ''}`)
  })
  client.on('change_state', state => {
    console.log(`🔄 WW_STATE state=${state}`)
  })
  client.on('auth_failure', msg => {
    console.error(`❌ WW_AUTH_FAILURE ${msg || ''}`)
  })
  client.on('disconnected', reason => {
    console.error(`❌ WW_DISCONNECTED ${reason || ''}`)
  })

  const recovery = async () => {
    for (let attempt = 1; attempt <= 8 && !ready && !stopped; attempt += 1) {
      await new Promise(resolve => setTimeout(resolve, attempt === 1 ? 12000 : 6000))
      if (ready || stopped) break

      const page = client.pupPage
      if (!page || page.isClosed()) {
        console.log(`⚠️ WW_RECOVERY attempt=${attempt} page=unavailable`)
        continue
      }

      try {
        const diag = await page.evaluate(() => {
          const text = (document.body?.innerText || '').replace(/\s+/g, ' ').slice(0, 240)
          let setPushnameModule = 'unknown'
          try {
            setPushnameModule = window.require && window.require('WAWebSetPushnameConnAction') ? 'present' : 'missing'
          } catch {
            setPushnameModule = 'missing'
          }
          return {
            title: document.title,
            href: location.href,
            bodyChars: document.body?.innerText?.length || 0,
            text,
            setPushnameModule
          }
        })
        console.log(`🔎 WW_DIAG attempt=${attempt} module=${diag.setPushnameModule} bodyChars=${diag.bodyChars} title=${JSON.stringify(diag.title)} text=${JSON.stringify(diag.text)}`)

        if (diag.setPushnameModule === 'missing') {
          const clicked = await page.evaluate(() => {
            const selectors = [
              '[data-testid="menu-bar-profile"]',
              'button[aria-label*="profile" i]',
              '[title*="profile" i]',
              '[data-icon="default-user"]'
            ]
            for (const selector of selectors) {
              const el = document.querySelector(selector)
              if (!el) continue
              const target = el.closest('button,[role="button"]') || el
              try {
                target.click()
                return selector
              } catch {}
            }
            return null
          })
          console.log(`🛠️ WW_RECOVERY_PROFILE attempt=${attempt} clicked=${clicked || 'none'}`)
          if (clicked) {
            await new Promise(resolve => setTimeout(resolve, 1500))
            try { await page.keyboard.press('Escape') } catch {}
          }
        }
      } catch (err) {
        console.error(`⚠️ WW_RECOVERY_ERROR attempt=${attempt} ${err?.message || err}`)
      }
    }
  }

  void recovery()
  try {
    return await originalInitialize.apply(client, args)
  } finally {
    stopped = true
  }
}

console.log('✅ WW_READY_RECOVERY_ACTIVE')
