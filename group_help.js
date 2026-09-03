const fs = require('fs')
const Module = require('module')

const SOURCE_PATH = '/app/live/group_returns.js'

let source = fs.readFileSync(SOURCE_PATH, 'utf8')

const oldHelp = `  function helpText() {
    return [
      '💼 *הגיזבר*',
      '• פתיחת חוב: *@שי חייב לי מלאה* / *אני חייב @שי 2 מלאות*',
      '• החזרה שלי: *החזרתי @שי מלאה* / *החזרתי ל @שי 2 מלאות*',
      '• החזיר לי: *@שי החזיר לי מלאה*',
      '• החזרה מפורשת: *@שי החזיר 2 מלאות ל@ליאור*',
      '• אישור: *1* / *מאשר* — דחייה: *2* / *דוחה*',
      '• אפשר לאשר מאוחר יותר ב-Reply להודעת האישור.',
      '• הצגת חובות: *גזבר חובות*'
    ].join('\\n')
  }`

const newHelp = `  function helpText() {
    return [
      '💼 *הגיזבר*',
      '• פתיחת חוב: *@שי חייב לי מלאה*',
      '• החזרה שלי: *החזרתי ל @שי 2 מלאות*',
      '',
      '• אפשר לאשר מאוחר יותר ב-Reply להודעת האישור.',
      '',
      '• הצגת חובות: *גיזבר חובות*'
    ].join('\\n')
  }`

if (!source.includes(oldHelp)) throw new Error('Cannot replace group help text')
source = source.replace(oldHelp, newHelp)

const mod = new Module(SOURCE_PATH, module)
mod.filename = SOURCE_PATH
mod.paths = Module._nodeModulePaths('/app/live')
mod._compile(source, SOURCE_PATH)
