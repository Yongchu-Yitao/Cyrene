import test from 'node:test';
import assert from 'node:assert/strict';
import {harness} from './hook-harness.test.mjs';

test('answers use the same stream consumer as normal messages', async () => {
  const h = harness('./model-api.jsx', {workbenchServices: {i18n: () => ({getLang: () => 'zh'})}, wbcRouteAgentEvent: () => false});
  h.context.window.CyreneUI = {has: () => false};
  h.context.TextDecoder = TextDecoder;
  const events = [ {type:'ack', userMessage:{id:'answer'}}, {type:'reply_delta',delta:'working'}, {type:'saved',assistantMessage:{id:'done'}} ];
  let request;
  h.context.fetch = async (url, options) => {
    request = {url, body:JSON.parse(options.body)};
    let done = false;
    return {ok:true,body:{getReader:()=>({read:async()=> {
      if (done) return {done:true}; done=true;
      return {done:false,value:new TextEncoder().encode(events.map(e=>JSON.stringify(e)).join('\n')+'\n')};
    }})}};
  };
  const received=[];
  await h.context.module.exports.WorkbenchChatModel.sendMessage('chat', {questionId:'q',message:'全部要',mode:'default'}, {
    onAck:e=>received.push(e),onReplyDelta:e=>received.push(e),onSaved:e=>received.push(e),
  });
  assert.equal(request.url,'/api/workbench/chats/chat/answer');
  assert.equal(request.body.question_id,'q');
  assert.equal(request.body.answer,'全部要');
  assert.equal(request.body.stream,true);
  assert.equal(received.length,3);
});

for (const order of ['update first', 'ack first']) {
  test(`permission answer keeps a single bubble with ${order}`, () => {
    const timeline = harness('./runtime-timeline.jsx').context.module.exports;
    const runtimeModule = harness('./file-resources.jsx', {
      ...timeline,
      workbenchServices: {events: () => ({subscribe() {}})},
    });
    runtimeModule.context.performance = performance;
    const runtimeEngine = runtimeModule.context.module.exports.WorkbenchChatRuntimes;
    const hooks = harness('./runtime-page-hooks.jsx', timeline);
    const previousAnswer = {id: 'first', role: 'user', content: '允许这次', answerToQuestionId: 'q1'};
    let chat = {id: 'chat', messages: [previousAnswer]};
    hooks.run(api => api.useWbcRuntimePageHooks({
      runtimeEngine, setActiveChat: update => { chat = update(chat); },
    }));
    let stream;
    runtimeEngine.start(chat.id, {questionId: 'q2', message: 'allow_once'}, {
      sendMessage(_chatId, _input, handlers) {
        stream = handlers;
        return new Promise(() => {});
      },
    });
    const optimistic = chat.messages[1];
    assert.equal(optimistic.answerToQuestionId, 'q2');
    const answer = {...previousAnswer, id: 'second', answerToQuestionId: 'q2',
      createdAt: new Date(Date.parse(optimistic.createdAt) + 100).toISOString()};
    const update = () => { chat.messages = timeline.wbcMergeChronologicalMessages(chat.messages, [answer]); };
    const ack = () => stream.onAck({userMessage: answer});
    for (const deliver of (order === 'update first' ? [update, ack] : [ack, update])) {
      deliver();
      assert.deepEqual(Array.from(chat.messages, item => item.id), ['first', 'second']);
      assert.equal(chat.messages[1].content, '允许这次');
      assert.equal(chat.messages[1].createdAt, optimistic.createdAt);
    }
    hooks.unmount();
  });
}

test('suppressed permission answers never emit an optimistic user bubble', () => {
  const timeline = harness('./runtime-timeline.jsx').context.module.exports;
  const runtimeModule = harness('./file-resources.jsx', {
    ...timeline,
    workbenchServices: {events: () => ({subscribe() {}})},
  });
  runtimeModule.context.performance = performance;
  const runtimeEngine = runtimeModule.context.module.exports.WorkbenchChatRuntimes;
  const hooks = harness('./runtime-page-hooks.jsx', timeline);
  let chat = {
    id: 'chat',
    pendingQuestion: {id: 'permission_1', kind: 'delete_confirmation'},
    messages: [{id: 'u1', role: 'user', content: 'Delete scratch'}],
  };
  hooks.run(api => api.useWbcRuntimePageHooks({
    runtimeEngine, setActiveChat: update => { chat = update(chat); },
  }));
  runtimeEngine.start(chat.id, {
    questionId: 'permission_1',
    message: 'allow_session',
    suppressUserMessage: true,
  }, {
    sendMessage() { return new Promise(() => {}); },
  });
  assert.deepEqual(Array.from(chat.messages, item => item.id), ['u1']);
  assert.deepEqual(Array.from(runtimeEngine.get(chat.id).userMessages), []);
  hooks.unmount();
});
