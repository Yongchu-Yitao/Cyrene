import test from 'node:test';
import assert from 'node:assert/strict';
import {captureHomePosition,homeInsertionIndex} from './home-timeline.mjs';
import {presentConversationMessages} from './message-presentation.mjs';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {transformSync} from 'esbuild';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

test('home keeps its place across new messages and missing history', () => {
  const now=Date.now(), history=[{id:'old',createdAt:now-1000}];
  const position=captureHomePosition(history,'assistant',now);
  const messages=[...history,{id:'new',createdAt:now+1000},{id:'reply',createdAt:now+2000}];
  assert.equal(homeInsertionIndex(messages,position),1);
  assert.equal(homeInsertionIndex(messages.slice(1),position),0);
  assert.equal(homeInsertionIndex(messages,captureHomePosition([],'assistant',now)),0);
});

test('actual transcript shows new messages and the latest inline card once across the home boundary', () => {
  const source=readFileSync(new URL('./messages.jsx',import.meta.url),'utf8');
  const code=transformSync(source+`
    wbcGroupConsecutiveActivityMessages = messages => messages;
    WbcUserMessage = ({msg}) => React.createElement('p',null,msg.content);
    WbcAssistantMessageBoundary = ({msg}) => msg.assistantCard
      ? React.createElement('article',null,(msg.assistantCard.snapshot ? 'SNAPSHOT_' : 'CARD_REV_') + msg.assistantCard.revision)
      : React.createElement('p',null,msg.content);
  `,{loader:'jsx',format:'cjs'}).code;
  const deps={homeInsertionIndex,presentConversationMessages,
    createDisclosureSubscriptions:()=>new Map(),
    wbcProjectTranscript:(messages,runtime)=>messages.concat(runtime?.timeline.messages||[]),
    WbcThreadItem:({children})=>React.createElement('section',null,children)};
  const context={module:{exports:{}},require:()=>deps,React};
  vm.runInNewContext(code,context);
  const cardResult = (operation, revision) => ({status:'completed',presentation:{
    kind:'assistant_card',card_id:'card_' + 'a'.repeat(32),operation,revision,
  }});
  const old={id:'old',role:'assistant',content:'OLD',trace:[cardResult('card.create',1)]};
  const user={id:'new',role:'user',content:'NEW'};
  const reply={id:'reply',role:'assistant',content:'REPLY',trace:[cardResult('card.update',2)]};
  for(const live of [true,false]) {
    const html=renderToStaticMarkup(React.createElement(context.module.exports.WbcTranscript,{
      messages:live?[old,user]:[old,user,reply],runtime:live?{timeline:{messages:[reply]}}:null,
      homeInsertion:{position:captureHomePosition([old],'assistant'),content:React.createElement('aside',null,'HOME')}
    }));
    assert.ok(html.indexOf('OLD')<html.indexOf('HOME'));
    assert.ok(html.indexOf('HOME')<html.indexOf('NEW'));
    assert.ok(html.indexOf('NEW')<html.indexOf('REPLY'));
    assert.equal(html.match(/HOME/g).length,1);
    assert.equal(html.match(/REPLY/g).length,1);
    assert.equal(html.match(/CARD_REV_/g).length,1);
    assert.ok(html.includes('SNAPSHOT_1') && html.indexOf('SNAPSHOT_1') < html.indexOf('HOME'));
    assert.ok(html.indexOf('REPLY')<html.indexOf('CARD_REV_2'));
  }
});

test('home claims time slots, keeps its anchor during updates, and stays hidden on restart', async () => {
  const {harness} = await import('./hook-harness.test.mjs');
  const settle = async () => { for(let i=0;i<10;i++) await Promise.resolve(); };
  let slot='2026-11-09:00', owner=null, client=0, displayResponse;
  const mount = () => {
    let messages=[{id:'old'}], currentHooks, deferDisplay=false;
    const h=harness('./assistant-home-transcript.jsx', {
      useState:(...args)=>currentHooks.useWbcState(...args),
      useRef:(...args)=>currentHooks.useWbcRef(...args),
      useEffect:(...args)=>currentHooks.useWbcEffect(...args),
      createElement:(type,props)=>({type,props}),
      AssistantHomeCards:'home', captureHomePosition,
      requestCard:async(_url,options)=> {
        assert.equal(options.headers['Content-Type'],'application/json');
        const id=JSON.parse(options.body).client_id;
        owner ||= id;
        await displayResponse;
        return {slot:owner===id ? slot : null};
      },
    });
    h.context.crypto={randomUUID:()=>String(++client)};
    h.context.setInterval=h.context.window.setTimeout;
    h.context.clearInterval=h.context.window.clearTimeout;
    h.run((mod,hooks)=> {
      currentHooks=hooks;
      return mod.AssistantHomeTranscript({Transcript:'transcript',messages,sessionId:'a',active:true,deferDisplay});
    });
    return {h,append:id=>{messages=[...messages,{id}];h.flush();},
      setBusy:busy=>{deferDisplay=busy;h.flush();}};
  };
  const {h,append,setBusy}=mount();
  assert.equal(h.value.props.homeInsertion.content.props.visible,false);
  h.value.props.homeInsertion.content.props.onReady();h.flush();await settle();h.flush();
  assert.equal(h.value.props.homeInsertion.position.afterId,'old');
  append('new');
  for(const tick of h.timers.values()) tick();
  await settle();h.flush();
  assert.equal(h.value.props.homeInsertion.position.afterId,'old');
  slot='2026-11-09:12';
  let resolveDisplay;
  displayResponse=new Promise(resolve=>{resolveDisplay=resolve;});
  for(const tick of h.timers.values()) tick();
  setBusy(true);
  resolveDisplay();
  await settle();h.flush();
  append('tool');
  assert.equal(h.value.props.homeInsertion.position.afterId,'old');
  append('final-reply');
  setBusy(false);
  assert.equal(h.value.props.homeInsertion.position.afterId,'final-reply');
  h.unmount();assert.equal(h.timers.size,0);
  const reopened=mount().h;
  reopened.value.props.homeInsertion.content.props.onReady();reopened.flush();await settle();reopened.flush();
  assert.equal(reopened.value.props.homeInsertion.content.props.visible,false);
  reopened.unmount();
});
