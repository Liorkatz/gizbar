const fs = require('fs')
const Module = require('module')

const SOURCE_PATH = '/app/live/features_v5.js'
let source = fs.readFileSync(SOURCE_PATH, 'utf8')

const oldLine = '  return source.replace(needle, replacement)'
const newLine = '  return source.replace(needle, () => replacement)'
if (!source.includes(oldLine)) throw new Error('V5 boot fix: replace helper not found')
source = source.replace(oldLine, newLine)

console.log('✅ V5_LITERAL_REPLACEMENT_FIX_ACTIVE')
const mod = new Module(SOURCE_PATH, module)
mod.filename = SOURCE_PATH
mod.paths = Module._nodeModulePaths('/app/live')
mod._compile(source, SOURCE_PATH)
