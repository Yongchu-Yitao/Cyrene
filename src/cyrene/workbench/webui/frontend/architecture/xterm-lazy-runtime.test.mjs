import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import test from "node:test"
import { fileURLToPath, pathToFileURL } from "node:url"

import { loadXtermModules, resolveXtermExport } from "../terminal/xterm-runtime.mjs"

var THIS_DIR = path.dirname(fileURLToPath(import.meta.url))
var CHUNKS_DIR = path.resolve(THIS_DIR, "../../static/app/compiled/chunks")

test("resolveXtermExport handles ESM named, CJS namespace default, and default constructors", () => {
  function FakeCtor() {}
  assert.equal(resolveXtermExport({ Terminal: FakeCtor }, "Terminal"), FakeCtor)
  assert.equal(resolveXtermExport({ default: { FitAddon: FakeCtor } }, "FitAddon"), FakeCtor)
  assert.equal(resolveXtermExport({ default: FakeCtor }, "SearchAddon"), FakeCtor)
  assert.equal(resolveXtermExport({ default: {} }, "Terminal"), undefined)
  assert.equal(resolveXtermExport(null, "Terminal"), undefined)
})

test("compiled xterm chunks and loadXtermModules resolve all 5 constructors", async () => {
  var hadSelf = Object.prototype.hasOwnProperty.call(globalThis, "self")
  var prevSelf = globalThis.self
  globalThis.self = globalThis
  try {
    var files = fs.readdirSync(CHUNKS_DIR)
    var specs = [
      ["xterm-", "Terminal"],
      ["addon-fit-", "FitAddon"],
      ["addon-search-", "SearchAddon"],
      ["addon-unicode11-", "Unicode11Addon"],
      ["addon-web-links-", "WebLinksAddon"],
    ]
    for (var i = 0; i < specs.length; i += 1) {
      var prefix = specs[i][0]
      var exportName = specs[i][1]
      var chunkFile = files.find(function (f) { return f.startsWith(prefix) && f.endsWith(".js") })
      assert.ok(chunkFile, "Expected compiled chunk starting with " + prefix)
      var mod = await import(pathToFileURL(path.join(CHUNKS_DIR, chunkFile)).href)
      assert.equal(typeof resolveXtermExport(mod, exportName), "function", chunkFile + " -> " + exportName)
    }

    var loaded = await loadXtermModules()
    assert.equal(typeof loaded.Terminal, "function")
    assert.equal(typeof loaded.FitAddon, "function")
    assert.equal(typeof loaded.SearchAddon, "function")
    assert.equal(typeof loaded.Unicode11Addon, "function")
    assert.equal(typeof loaded.WebLinksAddon, "function")
  } finally {
    if (hadSelf) globalThis.self = prevSelf
    else delete globalThis.self
  }
})
