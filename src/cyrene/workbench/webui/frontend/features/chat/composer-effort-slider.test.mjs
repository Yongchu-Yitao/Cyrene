import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { transformSync } from 'esbuild'

const sliderSource = readFileSync(new URL('./composer-effort-slider.jsx', import.meta.url), 'utf8')
  .replace(/import\s+[\s\S]*?from\s+"[^"\n]+"\n/g, '')
  .replace(/export\s+\{[^}]+\}\s*$/, '')

const modelStateSource = readFileSync(new URL('./composer-model-state.jsx', import.meta.url), 'utf8')
  .replace(/import\s+[\s\S]*?from\s+"[^"\n]+"\n/g, '')
  .replace(/export\s+\{[\s\S]*\}\s*$/, '')

function createSliderHarness(initialProps) {
  let stateValue
  let stateInitialized = false
  const refs = []
  let refCursor = 0
  const windowListeners = new Map()
  let currentProps = { ...initialProps }

  const createElement = (type, props, ...children) => ({
    type,
    props: props || {},
    children: children.flat(),
  })

  const sandbox = {
    React: {
      createElement,
      useState(init) {
        if (!stateInitialized) {
          stateValue = typeof init === 'function' ? init() : init
          stateInitialized = true
        }
        return [stateValue, next => {
          stateValue = typeof next === 'function' ? next(stateValue) : next
        }]
      },
      useRef(init) {
        const idx = refCursor++
        if (!refs[idx]) refs[idx] = { current: init }
        return refs[idx]
      },
      useEffect(fn) {
        if (!windowListeners.size) fn()
      },
    },
    window: {
      addEventListener(type, fn) {
        if (!windowListeners.has(type)) windowListeners.set(type, new Set())
        windowListeners.get(type).add(fn)
      },
      removeEventListener(type, fn) {
        windowListeners.get(type)?.delete(fn)
      },
    },
    WBC_ICONS: { check: 'check', chevronRight: 'chevron' },
    wbcT: (_key, fallback) => fallback || _key,
    Disclosure: props => createElement('Disclosure', props, props.children),
  }

  vm.createContext(sandbox)
  vm.runInContext(transformSync(sliderSource, { loader: 'jsx' }).code, sandbox)

  function render(overrides) {
    if (overrides) currentProps = { ...currentProps, ...overrides }
    refCursor = 0
    return sandbox.WbcReasoningEffortSlider(currentProps)
  }

  function renderBoostOnly(overrides) {
    if (overrides) currentProps = { ...currentProps, ...overrides }
    return sandbox.WbcBoostOnlyControl(currentProps)
  }

  return { render, renderBoostOnly, sandbox }
}

function findNode(node, predicate) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) {
    for (const child of node) {
      const hit = findNode(child, predicate)
      if (hit) return hit
    }
    return null
  }
  if (predicate(node)) return node
  if (typeof node.type === 'function') {
    const rendered = node.type(Object.assign({}, node.props, { children: node.children }))
    return findNode(rendered, predicate)
  }
  return findNode(node.children, predicate)
}

test('WbcReasoningEffortSlider tracks continuous pointer drag without shifting Boost disclosure mid-drag', () => {
  const boostCalls = []
  const effortCalls = []
  const h = createSliderHarness({
    efforts: ['low', 'high', 'max'],
    value: 'low',
    boostEnabled: true,
    boostActive: false,
    boostAllowExternal: false,
    onBoostChange: v => boostCalls.push(v),
    onChange: v => effortCalls.push(v),
    onBoostExternalChange: () => {},
  })

  let tree = h.render()
  let input = findNode(tree, n => n.type === 'input')
  let disclosure = findNode(tree, n => n.type === 'Disclosure')
  assert.equal(disclosure.props.open, false)
  assert.equal(disclosure.props.className, 'wbc-boost-ext-disclosure')

  const fakeEl = {
    getBoundingClientRect: () => ({ left: 0, width: 226 }),
    focus() {},
    setPointerCapture() {},
    releasePointerCapture() {},
  }

  // Pointer press near 'low' and drag smoothly toward 'boost' (x = 213 => ratio = 1.0)
  input.props.onPointerDown({ button: 0, clientX: 13, pointerId: 1, currentTarget: fakeEl, preventDefault() {} })
  input.props.onPointerMove({ clientX: 213, currentTarget: fakeEl })

  tree = h.render()
  assert.match(tree.props.className, /\bis-dragging\b/)
  assert.match(tree.props.className, /\bis-boost\b/)
  // Mid-drag: external assistant toggle disclosure stays closed so the bottom-anchored menu never jumps
  disclosure = findNode(tree, n => n.type === 'Disclosure')
  assert.equal(disclosure.props.open, false)
  assert.equal(boostCalls.length, 0)

  // Release commits 'boost' and clears dragging state
  input.props.onPointerUp()
  assert.deepEqual(boostCalls, [true])

  tree = h.render({ boostActive: true })
  assert.doesNotMatch(tree.props.className, /\bis-dragging\b/)
  disclosure = findNode(tree, n => n.type === 'Disclosure')
  assert.equal(disclosure.props.open, true)
})

test('WbcReasoningEffortSlider pointercancel aborts drag without committing and WbcBoostOnlyControl uses Disclosure', () => {
  const effortCalls = []
  const h = createSliderHarness({
    efforts: ['low', 'high', 'max'],
    value: 'low',
    boostEnabled: true,
    boostActive: false,
    boostAllowExternal: false,
    onBoostChange: () => {},
    onChange: v => effortCalls.push(v),
    onBoostExternalChange: () => {},
  })

  let tree = h.render()
  const input = findNode(tree, n => n.type === 'input')
  const fakeEl = {
    getBoundingClientRect: () => ({ left: 0, width: 226 }),
    focus() {},
    setPointerCapture() {},
    releasePointerCapture() {},
  }

  input.props.onPointerDown({ button: 0, clientX: 13, pointerId: 2, currentTarget: fakeEl, preventDefault() {} })
  input.props.onPointerMove({ clientX: 113, currentTarget: fakeEl })
  input.props.onPointerCancel()
  assert.deepEqual(effortCalls, [])

  // Keyboard change commits when no pointer drag is active
  input.props.onChange({ target: { value: '2' } })
  assert.deepEqual(effortCalls, ['max'])

  const boostOnlyClosed = h.renderBoostOnly({ boostActive: false })
  assert.equal(findNode(boostOnlyClosed, n => n.type === 'Disclosure').props.open, false)
  const boostOnlyOpen = h.renderBoostOnly({ boostActive: true })
  assert.equal(findNode(boostOnlyOpen, n => n.type === 'Disclosure').props.open, true)
})

test('wbcPersistBoostChoice and wbcPersistEffortChoice drop stale responses and clear Boost in external agent mode', async () => {
  const sandbox = {
    workbenchServices: {},
    WorkbenchChatModel: {},
    useWbcEffect() {},
    useWbcState: init => [typeof init === 'function' ? init() : init, () => {}],
    wbcReasoningEffortForModel: () => '',
  }
  vm.createContext(sandbox)
  vm.runInContext(transformSync(modelStateSource, { loader: 'jsx' }).code, sandbox)

  const resolvers = []
  const prefsCalls = []
  const agentCalls = []
  const model = {
    updateChatPreferences(chatId, patch) {
      prefsCalls.push({ chatId, patch })
      return new Promise(resolve => resolvers.push(resolve))
    },
    updateAgentConfigValues(chatId, values) {
      agentCalls.push({ chatId, values })
      return Promise.resolve({ agentConfigValues: values })
    },
  }

  // Rapidly toggle Boost ON then OFF; first response arrives AFTER second response
  const chat = { id: 'c1', boostActive: false, reasoningEffort: 'high' }
  let boostState = false
  sandbox.wbcPersistBoostChoice(model, 'c1', chat, true, false, v => { boostState = v })
  sandbox.wbcPersistBoostChoice(model, 'c1', chat, false, true, v => { boostState = v })
  assert.equal(boostState, false)
  assert.equal(chat.boostActive, false)

  // Resolve second request first, then stale first request
  resolvers[1]({ boostActive: false })
  await Promise.resolve()
  resolvers[0]({ boostActive: true })
  await Promise.resolve()
  assert.equal(chat.boostActive, false)

  // External agent mode exiting Boost must clear boostActive too
  const extChat = { id: 'c2', boostActive: true }
  let extBoost = true
  let extConfig = { thought: 'high' }
  sandbox.wbcPersistEffortChoice({
    model,
    chatId: 'c2',
    chat: extChat,
    agentManagedModels: true,
    agentReasoningConfig: { id: 'thought' },
    agentConfigValues: extConfig,
    setAgentConfigValues: v => { extConfig = v },
    setReasoningEffort: () => {},
    effectiveBoostActive: true,
    setBoostActive: v => { extBoost = v },
  }, 'max')
  assert.equal(extBoost, false)
  assert.equal(extChat.boostActive, false)
  assert.equal(extConfig.thought, 'max')
  assert.deepEqual(JSON.parse(JSON.stringify(prefsCalls.at(-1))), { chatId: 'c2', patch: { boostActive: false } })
  assert.deepEqual(JSON.parse(JSON.stringify(agentCalls.at(-1))), { chatId: 'c2', values: { thought: 'max' } })
})

test('WbcReasoningEffortSlider renders subtask-only hint only for personal assistant and switches copy in Boost', () => {
  const projectSlider = createSliderHarness({
    efforts: ['low', 'high', 'max'],
    value: 'max',
    boostEnabled: true,
    boostActive: false,
    assistantSubtaskOnly: false,
  })
  assert.equal(findNode(projectSlider.render(), n => n.props && n.props.className === 'wbc-model-block-hint'), null)

  const assistantSlider = createSliderHarness({
    efforts: ['low', 'high', 'max'],
    value: 'max',
    boostEnabled: true,
    boostActive: false,
    chat: { id: 'assistant_global', kind: 'personal-assistant' },
  })
  const normalHint = findNode(assistantSlider.render(), n => n.props && n.props.className === 'wbc-model-block-hint')
  assert.ok(normalHint)
  assert.match(String(normalHint.children[0]), /Assistant uses lowest/i)

  const boostHint = findNode(assistantSlider.render({ boostActive: true }), n => n.props && n.props.className === 'wbc-model-block-hint')
  assert.ok(boostHint)
  assert.match(String(boostHint.children[0]), /Boost uses highest/i)
})
