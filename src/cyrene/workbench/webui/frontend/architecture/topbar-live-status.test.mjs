import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { transformSync } from 'esbuild'

const source = fs.readFileSync(new URL('../shared/runtime/live-status.jsx', import.meta.url), 'utf8')
const context = { module: { exports: {} }, setTimeout, clearTimeout, Date, Map, Set, Promise }
vm.runInNewContext(transformSync(source, { loader: 'jsx', format: 'cjs' }).code, context)
const { createLiveStatusRegistry, wbClassifySensorTool } = context.module.exports

test('wbClassifySensorTool maps real Cyrene screen, mic, location, and camera tools', () => {
  assert.equal(wbClassifySensorTool('app_use', { arguments: { app: 'Chrome' } })?.kind, 'screen')
  assert.equal(wbClassifySensorTool('AppUISnapshot', {})?.kind, 'screen')
  assert.equal(wbClassifySensorTool('InspectRemoteDesktop', {})?.kind, 'screen')
  assert.equal(wbClassifySensorTool('CyreneUISnapshot', {})?.kind, 'screen')
  assert.equal(wbClassifySensorTool('browser_screenshot', {})?.kind, 'screen')
  assert.equal(wbClassifySensorTool('pin_location', { arguments: { city: 'Guangzhou' } })?.kind, 'location')
  assert.equal(wbClassifySensorTool('get_current_location', {})?.kind, 'location')
  assert.equal(wbClassifySensorTool('record_audio', {})?.kind, 'mic')
  assert.equal(wbClassifySensorTool('take_photo', {})?.kind, 'camera')
  assert.equal(wbClassifySensorTool('read_file', {}), null)
})

test('live status registry handles acquire, concurrent stacking, stop callbacks, and custom kinds', () => {
  const registry = createLiveStatusRegistry()
  const events = []
  const unsub = registry.subscribe(snap => events.push(snap.activeKinds.slice()))

  let stoppedScreen = false
  let stoppedMic = false
  registry.acquire({ id: 's1', kind: 'screen', source: 'App-Use', sessionId: 'chat-1', onStop: () => { stoppedScreen = true } })
  registry.acquire({ id: 'm1', kind: 'mic', source: 'Voice', onStop: () => { stoppedMic = true } })

  assert.equal(registry.snapshot().activeKinds.length, 2)
  assert.ok(registry.snapshot().activeKinds.includes('screen'))
  assert.ok(registry.snapshot().activeKinds.includes('mic'))

  registry.registerKind('bluetooth', { color: '#0ea5e9', broadcastFallback: 'Using Bluetooth' })
  const endBt = registry.acquire({ id: 'b1', kind: 'bluetooth', source: 'BT' })
  assert.equal(registry.getKindMeta('bluetooth').color, '#0ea5e9')
  assert.ok(registry.snapshot().activeKinds.includes('bluetooth'))
  endBt(true)
  assert.ok(!registry.snapshot().activeKinds.includes('bluetooth'))

  registry.stopKind('screen')
  assert.equal(stoppedScreen, true)
  assert.deepEqual(Array.from(registry.snapshot().activeKinds), ['mic'])

  registry.stopAll()
  assert.equal(stoppedMic, true)
  assert.deepEqual(Array.from(registry.snapshot().activeKinds), [])
  assert.ok(events.length >= 4)
  unsub()
})

test('live status registry respects minimum dwell time and session cleanup', async () => {
  const registry = createLiveStatusRegistry()
  const end = registry.acquire({ id: 'loc-1', kind: 'location', sessionId: 'chat-9', minDwellMs: 45 })
  end(false)
  assert.deepEqual(Array.from(registry.snapshot().activeKinds), ['location'])
  await new Promise(resolve => setTimeout(resolve, 75))
  assert.deepEqual(Array.from(registry.snapshot().activeKinds), [])

  registry.acquire({ id: 's-9', kind: 'screen', sessionId: 'chat-9', minDwellMs: 0 })
  registry.releaseBySession('chat-9')
  assert.deepEqual(Array.from(registry.snapshot().activeKinds), [])
})
