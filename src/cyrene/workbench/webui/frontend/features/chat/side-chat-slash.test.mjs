import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { transformSync } from 'esbuild'

import { acceptsAssistantScope } from './assistant-scope.mjs'

const root = new URL('./', import.meta.url)
function loadSubmission() {
  const source = fs.readFileSync(new URL('composer-submission.jsx', root), 'utf8')
  const sideChatApi = {
    getSideChatClientCommand: () => ({
      id: 'side',
      label: 'Side chat',
      desc: 'Open a new side chat',
      execution: 'client',
      client_action: 'open_side_chat',
      source: 'plugin_client',
    }),
  }
  const deps = {
    './composer-settings.jsx': { wbcNormalizeContextActivations: value => value || {} },
    '../side-chat/side-chat-api.jsx': sideChatApi,
  }
  const context = {
    module: { exports: {} },
    require: id => deps[id] || {},
  }
  vm.runInNewContext(transformSync(source, { loader: 'jsx', format: 'cjs' }).code, context)
  return context.module.exports
}

const {
  wbcApplyClientSlashChoice,
  wbcBuildClientCommands,
  wbcFilterComposerSlashCommands,
  wbcMatchClientSlashCommand,
  wbcTryClientCommand,
} = loadSubmission()

const sideCmd = {
  id: 'side',
  label: 'Side chat',
  desc: 'Open a new side chat',
  execution: 'client',
  client_action: 'open_side_chat',
  source: 'plugin_client',
}
const compactCmd = { id: 'compact', label: 'Compact', desc: 'Compact chat', group: 'workflow', source: 'builtin' }

test('wbcBuildClientCommands respects excludeClientCommands and falls back when catalog empty', () => {
  assert.deepEqual(wbcBuildClientCommands([compactCmd], false, []), [])
  const fallback = wbcBuildClientCommands([compactCmd], true, [])
  assert.equal(fallback.length, 1)
  assert.equal(fallback[0].id, 'side')
  assert.equal(fallback[0].execution, 'client')
  assert.equal(fallback[0].client_action, 'open_side_chat')

  assert.deepEqual(wbcBuildClientCommands([compactCmd, sideCmd], true, ['side']), [])
  const deduped = wbcBuildClientCommands([compactCmd, sideCmd], true, [])
  assert.equal(deduped.length, 1)
  assert.equal(deduped[0].label, 'Side chat')
})

test('wbcFilterComposerSlashCommands keeps /side available while running and hides turn commands', () => {
  const pool = [compactCmd, sideCmd]
  const idle = wbcFilterComposerSlashCommands({
    draft: '/',
    running: false,
    slashPool: pool,
    clientCommands: [sideCmd],
    slashDismissedDraft: '',
  })
  assert.deepEqual(idle.slashItems.map(item => item.id), ['compact', 'side'])
  assert.equal(idle.slashDraftOpen, true)

  const running = wbcFilterComposerSlashCommands({
    draft: '/si',
    running: true,
    slashPool: pool,
    clientCommands: [sideCmd],
    slashDismissedDraft: '',
  })
  assert.deepEqual(running.slashItems.map(item => item.id), ['side'])
  assert.equal(running.slashDraftOpen, true)

  const nonClientWhileRunning = wbcFilterComposerSlashCommands({
    draft: '/comp',
    running: true,
    slashPool: pool,
    clientCommands: [sideCmd],
    slashDismissedDraft: '',
  })
  assert.deepEqual(nonClientWhileRunning.slashItems, [])
  assert.equal(nonClientWhileRunning.slashDraftOpen, false)

  const dismissed = wbcFilterComposerSlashCommands({
    draft: '/side',
    running: true,
    slashPool: pool,
    clientCommands: [sideCmd],
    slashDismissedDraft: '/side',
  })
  assert.equal(dismissed.slashDraftOpen, false)
})

test('wbcMatchClientSlashCommand and wbcTryClientCommand parse /side with and without question', () => {
  assert.equal(wbcMatchClientSlashCommand('/compact', '', [sideCmd]), null)
  const bare = wbcMatchClientSlashCommand('/side', '', [sideCmd])
  assert.equal(bare.command.id, 'side')
  assert.equal(bare.message, '')

  const withArgs = wbcMatchClientSlashCommand('/side explain this step', '', [sideCmd])
  assert.equal(withArgs.command.id, 'side')
  assert.equal(withArgs.message, 'explain this step')

  const selected = wbcMatchClientSlashCommand('follow up', 'side', [sideCmd])
  assert.equal(selected.command.id, 'side')
  assert.equal(selected.message, 'follow up')

  let cleared = false
  let called = null
  const handled = wbcTryClientCommand(
    '/side hello world',
    '',
    [sideCmd],
    [{ id: 'att1' }],
    (cmd, payload) => { called = { cmd, payload } },
    () => { cleared = true },
  )
  assert.equal(handled, true)
  assert.equal(cleared, true)
  assert.equal(called.cmd.id, 'side')
  assert.equal(called.payload.message, 'hello world')
  assert.deepEqual(called.payload.attachments, [{ id: 'att1' }])
})

test('wbcApplyClientSlashChoice inserts draft on tab and invokes immediately on enter', () => {
  let draft = '/si'
  let toolsOpen = true
  let dismissed = '/si'
  let focused = 0
  let cleared = 0
  let invoked = null
  const handlers = {
    onClientCommand: (cmd, payload) => { invoked = { cmd, payload } },
    setToolsOpen: value => { toolsOpen = value },
    setSlashDismissedDraft: value => { dismissed = value },
    draftRef: { current: draft },
    setDraft: value => { draft = value },
    taRef: { current: { focus: () => { focused += 1 } } },
    clearAll: () => { cleared += 1; draft = '' },
  }

  assert.equal(wbcApplyClientSlashChoice(compactCmd, 'enter', [], handlers), false)

  assert.equal(wbcApplyClientSlashChoice(sideCmd, 'tab', [{ id: 'a' }], handlers), true)
  assert.equal(draft, '/side ')
  assert.equal(handlers.draftRef.current, '/side ')
  assert.equal(toolsOpen, false)
  assert.equal(dismissed, '')
  assert.equal(invoked, null)
  assert.equal(cleared, 0)
  assert.equal(focused, 1)

  assert.equal(wbcApplyClientSlashChoice(sideCmd, 'enter', [{ id: 'a' }], handlers), true)
  assert.equal(cleared, 1)
  assert.equal(invoked.cmd.id, 'side')
  assert.equal(invoked.payload.message, '')
  assert.deepEqual(invoked.payload.attachments, [{ id: 'a' }])
  assert.equal(focused, 2)
})

test('acceptsAssistantScope excludes side-chat from both main and isolated conversation lists', () => {
  assert.equal(acceptsAssistantScope({ kind: 'side-chat' }, false), false)
  assert.equal(acceptsAssistantScope({ kind: 'side-chat' }, true), false)
  assert.equal(acceptsAssistantScope({ kind: 'chat' }, false), true)
  assert.equal(acceptsAssistantScope({ kind: 'assistant-task' }, true), true)
})
