import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { transformSync } from 'esbuild'
import { harness } from '../features/chat/hook-harness.test.mjs'
import { partitionRailItems } from '../features/chat/rail-projection.mjs'

const root = new URL('../', import.meta.url)
const read = file => fs.readFileSync(new URL(file, root), 'utf8')

// Preserve imports in the transformed module. A missing import must not be
// masked by injecting its symbol as a VM global.
function load(file, dependencies, globals = {}, expose = '') {
  const context = { module: { exports: {} }, require: () => dependencies, ...globals }
  vm.runInNewContext(transformSync(read(file) + expose, { loader: 'jsx', format: 'cjs' }).code, context)
  return context.module.exports
}

test('anchored popover portal guards the browser overlay and restores on dismissal', () => {
  let obscured = 0
  const cleanups = [], docListeners = new Map(), winListeners = new Map()
  let closedCount = 0
  const React = {
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useRef: v => ({ current: v }),
    useEffect: effect => { const cleanup = effect(); if (cleanup) cleanups.push(cleanup) },
    createElement: (type, props, ...children) => ({ type, props, children }),
  }
  const ReactDOM = { createPortal: (node) => node }
  const mod = load('shared/overlay/anchored-popover.jsx', {
    wbSetBrowserOverlayObscured: delta => { obscured += delta },
    isReducedMotion: () => true,
  }, {
    React,
    ReactDOM,
    window: {
      innerWidth: 1200,
      innerHeight: 800,
      addEventListener: (name, fn) => winListeners.set(name, fn),
      removeEventListener: name => winListeners.delete(name),
    },
    document: {
      body: {},
      addEventListener: (name, fn) => docListeners.set(name, fn),
      removeEventListener: name => docListeners.delete(name),
    },
  })
  const render = (menu) => {
    cleanups.splice(0).forEach(cleanup => cleanup())
    return mod.AnchoredPopoverPortal({
      menu,
      onClose: () => { closedCount += 1 },
      dialogClassName: 'workbench-notif-popover',
      ariaLabel: 'Notifications',
    })
  }
  for (const dismiss of ['escape', 'scrim', 'unmount']) {
    closedCount = 0
    assert.equal(render(null), null)
    assert.equal(obscured, 0)
    const opened = render({ left: 100, top: 56, width: 384, originX: 192, portalTheme: {}, closing: false })
    assert.equal(opened.children[1].props.className, 'workbench-notif-popover')
    assert.equal(obscured, 1)
    if (dismiss === 'escape') {
      docListeners.get('keydown')({ key: 'Escape' })
      assert.equal(closedCount, 1)
      render(null)
    } else if (dismiss === 'scrim') {
      opened.children[0].props.onPointerDown()
      assert.equal(closedCount, 1)
      render(null)
    } else {
      cleanups.splice(0).forEach(cleanup => cleanup())
    }
    assert.equal(obscured, 0)
    assert.equal(docListeners.size, 0)
    assert.equal(winListeners.size, 0)
  }
})

test('edit project modal holds a browser overlay until dismissal', () => {
  const adjustments = [], cleanups = []
  const React = {
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect: effect => { const cleanup = effect(); if (cleanup) cleanups.push(cleanup) },
    createElement: () => null,
  }
  const mod = load('features/shell/support.jsx', {
    workbenchServices: { i18n: () => ({ use: () => ({ t: key => key }) }) },
    wbSetBrowserOverlayObscured: delta => adjustments.push(delta),
  }, { React })
  mod.WorkbenchEditProjectModal({ project: {} })
  assert.deepEqual(adjustments, [1])
  cleanups.forEach(cleanup => cleanup())
  assert.deepEqual(adjustments, [1, -1])
})

test('every browser overlay caller imports its coordinator', () => {
  for (const file of fs.readdirSync(root, { recursive: true }).filter(file => file.endsWith('.jsx'))) {
    const source = read(file)
    if (!/\bwbSetBrowserOverlayObscured\(/.test(source) || file === 'shared/browser/overlays.jsx') continue
    assert.match(source, /import\s*\{[^}]*\bwbSetBrowserOverlayObscured\b[^}]*\}\s*from\s*["'][^"']*browser\/overlays\.jsx["']/, file)
  }
})

test('chat error fallback calls the shared API formatter', () => {
  const error = new Error('unclassified failure')
  const mod = load('features/chat/errors.jsx', {
    wbcT: (_key, fallback) => fallback,
    workbenchServices: { api: () => ({ errorText: actual => { assert.equal(actual, error); return 'formatted failure' } }) },
  })
  assert.equal(mod.wbcErrorText(error), 'formatted failure')
})

test('group drop commits persistent chat order and announces the moved group', () => {
  const saved = new Map(), announcements = []
  const h = harness('./rail-ordering.jsx', {
    partitionRailItems,
    WBC_CHAT_ORDER_PREFIX: 'order:',
    wbcOrderChatsByPinned: chats => chats,
    wbcLoadChatOrder: (_project, order) => order,
    wbcNormalizeChatOrder: (_defaults, order) => order,
    wbcBuildChatRailItems: () => [],
    wbcT: (key, _fallback, params) => ({ key, ...params }),
    localStorage: { setItem: (key, value) => saved.set(key, value) },
  })
  h.run(mod => mod.useWbcRailOrdering({ chats: [{ id: 'a' }, { id: 'b' }, { id: 'c' }], groups: [],
    pinnedChatIds: [], projectId: 'p', query: '', setAnnouncement: value => announcements.push(value) }))
  h.value.commitGroupOrder(['c', 'a', 'b'], { title: 'Group' })
  h.flush()
  assert.deepEqual(JSON.parse(saved.get('order:p')), ['c', 'a', 'b'])
  assert.equal(h.value.order.join(','), 'c,a,b')
  assert.equal(announcements[0].key, 'workbenchChat.groupMoved')
  assert.equal(announcements[0].title, 'Group')
  h.value.commitGroupOrder(['a', 'b', 'c'], undefined)
  assert.deepEqual(JSON.parse(saved.get('order:p')), ['a', 'b', 'c'])
  h.unmount()
})

test('chat surfaces bind dependencies in their owning scope', () => {
  assert.match(read('features/chat/page.jsx'), /import \{ wbcSaveDraftAgentBinding \} from "\.\/capabilities\.jsx"/)
  assert.match(read('features/chat/rail.jsx'), /var commitGroupOrder = ordering\.commitGroupOrder/)
  const sideChatPane = read('features/side-chat/side-chat-pane.jsx')
  assert.match(sideChatPane, /import \{ WbcMain\b[^}]*\} from "\.\.\/chat\/conversation\.jsx"/)
  assert.match(sideChatPane, /<WbcMain\b/)
  assert.match(sideChatPane, /\bWorkbenchChatRuntimes\b/)
})
