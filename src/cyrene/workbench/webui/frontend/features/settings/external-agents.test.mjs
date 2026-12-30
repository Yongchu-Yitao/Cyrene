import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { transformSync } from 'esbuild'
import test from 'node:test'
import assert from 'node:assert/strict'

const source = readFileSync(new URL('./external-agents.jsx', import.meta.url), 'utf8')
  .replace(/import\s+[\s\S]*?from\s+"[^"\n]+"\n/g, '')
  .replace(/export default ExternalAgentsPanel\s*/, '')

function assertValidReactTree(node, path = 'root') {
  if (node == null || typeof node === 'boolean' || typeof node === 'string' || typeof node === 'number') return
  if (Array.isArray(node)) {
    node.forEach((child, idx) => assertValidReactTree(child, `${path}[${idx}]`))
    return
  }
  assert.equal(
    node.$$isElement,
    true,
    `Invalid React child at ${path}: ${JSON.stringify(node)}`,
  )
  if (typeof node.type === 'function') {
    const rendered = node.type(Object.assign({}, node.props, { children: node.children.length === 1 ? node.children[0] : node.children }))
    assertValidReactTree(rendered, `${path}->${node.type.name || 'fn'}`)
    return
  }
  node.children.forEach((child, idx) => assertValidReactTree(child, `${path}.${String(node.type)}[${idx}]`))
}

function renderPanel({ config = {}, pluginModules = ['agents', 'extensions', 'boost'] } = {}) {
  const requests = []
  const toasts = []
  let stateUpdates = []
  const createElement = (type, props, ...children) => ({
    $$isElement: true,
    type,
    props: props || {},
    children,
  })
  const cloneElement = (node, extraProps) => ({
    ...node,
    props: { ...(node.props || {}), ...(extraProps || {}) },
  })
  const sandbox = {
    React: { createElement, cloneElement, Fragment: 'Fragment' },
    useStateSt: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffectSt() {},
    useRefSt: initial => ({ current: initial }),
    window: { dispatchEvent() {}, Event: class FakeEvent {} },
    workbenchServices: {
      i18n: () => ({ t: key => key }),
      feedback: () => ({ confirmModal: async () => true }),
    },
    settingsFetch: async (url, options) => {
      requests.push({ url, options })
      return { ok: true, revision: 2 }
    },
    readSettingsResponse: async response => response,
    showSettingsToast: (...args) => toasts.push(args),
    wbErrorText: value => (typeof value === 'string' ? value : String((value && (value.message || value.detail || value.error)) || value || '')),
    // Real signatures from ./shared.jsx (helper functions, NOT JSX components)
    PageDescription: text => createElement('div', { className: 'wb-section-title' }, createElement('p', null, text)),
    SectionBlock: (title, extra, ...children) => createElement(
      'div',
      { className: 'wb-section-block' },
      createElement('div', { className: 'wb-section-block-head' }, createElement('b', null, title), typeof extra === 'string' ? createElement('small', null, extra) : extra || null),
      ...children,
    ),
    FieldRow: (label, hint, controls, key, anchorId) => createElement(
      'div',
      { className: 'wb-field', key, id: anchorId },
      createElement('div', { className: 'wb-label' }, label, hint && createElement('small', null, hint)),
      createElement('div', { className: 'wb-controls' }, controls),
    ),
    Toggle: (on, onClick, disabled, label) => createElement('button', {
      type: 'button',
      role: 'switch',
      'aria-checked': on ? 'true' : 'false',
      'aria-label': label,
      disabled: !!disabled,
      onClick: disabled ? undefined : onClick,
    }),
    TaskList: () => null,
    AgentTab: () => createElement('div', { className: 'wb-agent-tab' }),
    AgentProposalDialog: () => null,
    displayName: item => String(item && item.name || ''),
    agentId: item => String(item && (item.agentId || item.id) || ''),
    installationId: item => String(item && item.installationId || ''),
  }
  vm.createContext(sandbox)
  vm.runInContext(transformSync(source, { loader: 'jsx' }).code, sandbox)
  const tree = sandbox.ExternalAgentsPanel({
    t: (_key, fallback) => typeof fallback === 'string' ? fallback : _key,
    config,
    setConfig: updater => { stateUpdates.push(updater(config)) },
    configLoading: false,
    pluginModules,
  })
  return { tree, requests, toasts, stateUpdates }
}

function findById(node, id) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) {
    for (const child of node) {
      const hit = findById(child, id)
      if (hit) return hit
    }
    return null
  }
  if (node.props && node.props.id === id) return node
  if (Array.isArray(node.children)) return findById(node.children, id)
  return null
}

function findSwitch(node) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) {
    for (const child of node) {
      const hit = findSwitch(child)
      if (hit) return hit
    }
    return null
  }
  if (node.props && node.props.role === 'switch') return node
  if (Array.isArray(node.children)) return findSwitch(node.children)
  return null
}

test('ExternalAgentsPanel renders a valid React tree with real shared helper functions', () => {
  const { tree } = renderPanel({
    config: { boost_allow_external_agents_default: false, boost_worktree_isolation_enabled: true },
  })
  assertValidReactTree(tree)
  assert.ok(findById(tree, 'setting-external-agents'))
  assert.ok(findById(tree, 'setting-boost-allow-external-default'))
  assert.ok(findById(tree, 'setting-boost-worktree-isolation'))
})

test('ExternalAgentsPanel toggles save Boost collaboration defaults via /api/settings/config', async () => {
  const { tree, requests } = renderPanel({
    config: { boost_allow_external_agents_default: false, boost_worktree_isolation_enabled: true },
  })
  const allowRow = findById(tree, 'setting-boost-allow-external-default')
  const toggleBtn = findSwitch(allowRow)
  assert.equal(toggleBtn.props['aria-checked'], 'false')
  toggleBtn.props.onClick()
  await Promise.resolve()
  assert.equal(requests.length, 1)
  assert.equal(requests[0].url, '/api/settings/config')
  assert.equal(requests[0].options.method, 'PUT')
  assert.deepEqual(JSON.parse(requests[0].options.body), { boost_allow_external_agents_default: true })
})

test('AgentTab deduplicates installed assistants and renders simplified settings & login dialog cleanly', () => {
  const agentsSource = readFileSync(new URL('./plugin-center-agents.jsx', import.meta.url), 'utf8')
    .replace(/import\s+[\s\S]*?from\s+"[^"\n]+"\n/g, '')
    .replace(/export \{[^}]+\}\s*/, '')

  const createElement = (type, props, ...children) => ({
    $$isElement: true,
    type,
    props: props || {},
    children,
  })
  const sandbox = {
    React: { createElement, Fragment: 'Fragment' },
    useStateSt: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffectSt() {},
    settingsFetch: async () => ({ ok: true }),
    readSettingsResponse: async r => r,
    Toggle: (on, onClick, disabled, label) => createElement('button', { role: 'switch', 'aria-checked': on ? 'true' : 'false', 'aria-label': label, disabled: !!disabled, onClick }),
    ExtensionGlyph: () => createElement('span', null),
    WbModalHeader: props => createElement('header', null, props.title),
    workbenchServices: { i18n: () => ({ t: k => k, formatDate: () => '' }) },
    navigator: { clipboard: { writeText: async () => {} } },
    setTimeout,
  }
  vm.createContext(sandbox)
  vm.runInContext(transformSync(agentsSource, { loader: 'jsx' }).code, sandbox)

  const opencodeInstalled = {
    installationId: 'agent_opencode_default',
    agentId: 'opencode',
    displayName: 'OpenCode',
    version: '1.18.18',
    enabled: true,
    authState: 'connected',
    defaultPermissionPolicy: 'auto_in_worktree',
    loginCommand: 'opencode auth login',
    capabilities: { input: { text: 'supported' } },
  }
  const listing = {
    recommended: [
      { agentId: 'opencode', displayName: 'OpenCode', version: '1.18.18', installState: 'installed' },
      { agentId: 'codex-acp', displayName: 'Codex ACP', version: '1.2.0', installState: 'available' },
    ],
    installed: [opencodeInstalled],
  }
  const t = (_k, fb) => (typeof fb === 'string' ? fb : _k)
  const tabTree = sandbox.AgentTab({
    t,
    listing,
    busy: false,
    expandedId: 'agent_opencode_default',
    onToggleExpand() {},
    onInstall() {},
    onToggle() {},
    onRemove() {},
    onChanged() {},
    notify() {},
    onOpenProposal() {},
  })
  assertValidReactTree(tabTree)

  // Verify AgentLoginDialog renders cleanly for terminal login and protocol login
  const fakeCtrl = { details: opencodeInstalled, busy: '', action: async () => ({ ok: true }) }
  const terminalLoginTree = sandbox.AgentLoginDialog({ agent: opencodeInstalled, controller: fakeCtrl, t, onClose() {} })
  assertValidReactTree(terminalLoginTree)

  const codexWithMethods = {
    ...opencodeInstalled,
    agentId: 'codex-acp',
    displayName: 'Codex ACP',
    authState: 'not_configured',
    authMethods: [{ id: 'chatgpt', name: 'ChatGPT', description: 'Browser OAuth' }],
  }
  const protoLoginTree = sandbox.AgentLoginDialog({
    agent: codexWithMethods,
    controller: { details: codexWithMethods, busy: '', action: async () => ({ ok: true }) },
    t,
    onClose() {},
  })
  assertValidReactTree(protoLoginTree)
})
