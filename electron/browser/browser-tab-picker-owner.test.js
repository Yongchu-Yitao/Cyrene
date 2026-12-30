const test = require('node:test');
const assert = require('node:assert/strict');
const {EventEmitter} = require('node:events');
const vm = require('node:vm');
const fs = require('node:fs');
function setup() {
 const timers=new Map();let timerId=0;
 const context={module:{exports:{}},console,setTimeout(fn,ms){timers.set(++timerId,{fn,ms});return timerId;},clearTimeout(id){timers.delete(id);}};
 vm.runInNewContext(fs.readFileSync(require.resolve('./browser-tab-picker-owner'),'utf8'),context);
 const views=[];
 class View {
  constructor(options){this.options=options;this.visible=false;const wc=this.webContents=new EventEmitter();wc.dead=false;wc.focused=false;wc.messages=[];
   wc.isDestroyed=()=>wc.dead;wc.loadURL=async url=>{wc.url=url;};wc.insertCSS=async css=>{wc.css=css;};wc.send=(...args)=>wc.messages.push(args);wc.focus=()=>{wc.focused=true;};wc.isFocused=()=>wc.focused;wc.close=()=>{wc.dead=true;};views.push(this);
  }
  setVisible(value){this.visible=value;} setBounds(bounds){this.bounds=bounds;} setBackgroundColor(){}
 }
 function window(){const win=new EventEmitter();win.contentView={children:new Set(),addChildView(v){this.children.add(v);},removeChildView(v){this.children.delete(v);}};win.isDestroyed=()=>false;win.isFocused=()=>true;win.webContents={send(){},focus(){win.refocused=true;}};return win;}
 let win=window(),ready=true;
 const picker=new context.module.exports.BrowserTabPicker({sessionId:'session',View,preloadPath:'preload',flatChromeCSS:'flat',pickerUrl:()=>'/picker',ownerWindow:()=>win,activeTabId:()=>'tab',tabSnapshots:()=>[{id:'tab'}],tabCount:()=>1,surfaceBounds:()=>({x:0,y:60,width:1000,height:700}),hostReady:()=>ready});
 return {picker,timers,views,get win(){return win;},move(){win=window();},block(){ready=false;},flush(ms){for(const [id,t] of [...timers])if(t.ms===ms){timers.delete(id);t.fn();}}};
}

test('picker restores visibility during animated hide and disposes view, timer and window listener',async()=>{
 const h=setup(),p=h.picker;p.setTabPicker({visible:true,variant:'split'});const view=h.views[0];
 assert.equal(view.options.webPreferences.backgroundThrottling,true);assert.equal(view.options.webPreferences.sandbox,true);assert.equal(view.webContents.url,'/picker');
 view.webContents.emit('did-finish-load');await new Promise(resolve=>setImmediate(resolve));assert.equal(p.tabPickerReady,true);assert.equal(view.webContents.css,'flat');
 h.win.emit('blur');assert.equal(p.tabPickerState.visible,false);assert.equal(p.tabPickerState.closing,true);assert.equal([...h.timers.values()].filter(t=>t.ms===220).length,1);
 p.setTabPicker({visible:true,variant:'split'});assert.equal(p.tabPickerState.closing,false);assert.equal([...h.timers.values()].filter(t=>t.ms===220).length,0);
 const oldWin=h.win;h.move();p.syncTabPicker(h.win.contentView,true);assert.equal(oldWin.listenerCount('blur'),0);assert.equal(oldWin.contentView.children.size,0);assert.equal(h.win.listenerCount('blur'),1);
 p.dismissTabPicker(true);p.dispose();h.flush(0);h.flush(220);assert.equal(h.win.listenerCount('blur'),0);assert.equal(h.win.contentView.children.size,0);assert.equal(view.webContents.dead,true);assert.equal(p.tabPickerState.visible,false);
 p.dispose();assert.equal(h.views.length,1);
});

test('stale host hide cannot dismiss the other picker variant; unavailable host hides immediately',async()=>{
 const h=setup(),p=h.picker;p.setTabPicker({visible:true,variant:'split',labels:{title:'x'.repeat(200)}});
 assert.equal(p.tabPickerState.labels.title.length,120);
 p.setTabPicker({visible:false,variant:'maximized'});assert.equal(p.tabPickerState.visible,true);
 h.block();p.syncTabPicker(h.win.contentView);assert.equal(p.tabPickerState.visible,false);assert.equal(h.views[0].visible,false);p.dispose();
});

test('picker anchors directly below the trigger pill when anchor bounds are supplied',()=>{
 const h=setup(),p=h.picker;
 p.setTabPicker({visible:true,variant:'maximized',anchor:{x:24,y:12,width:140,height:36}});
 const bounds=h.views[0].bounds;
 assert.equal(bounds.x,18);
 assert.equal(bounds.y,48);
 assert.equal(bounds.width,340);
 assert.ok(bounds.height>=114);
 p.dispose();
});

test('warmTabPicker preloads hidden picker view without making it visible until opened',async()=>{
 const h=setup(),p=h.picker;
 p.warmTabPicker(h.win.contentView);
 assert.equal(h.views.length,1);
 assert.equal(h.views[0].visible,false);
 assert.equal(h.win.contentView.children.has(h.views[0]),true);
 h.views[0].webContents.emit('did-finish-load');
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(p.tabPickerReady,true);
 assert.equal(h.views[0].visible,false);
 p.setTabPicker({visible:true,variant:'split'});
 assert.equal(h.views.length,1);
 assert.equal(h.views[0].visible,true);
 p.dispose();
});

test('findTabPickerManager matches sender even when empty-session manager exists',()=>{
 const context={module:{exports:{}},console,setTimeout,clearTimeout};
 vm.runInNewContext(fs.readFileSync(require.resolve('./browser-tab-picker-owner'),'utf8'),context);
 const {findTabPickerManager}=context.module.exports;
 const senderA={id:1},senderB={id:2};
 const emptyMgr={tabPicker:{tabPickerView:{webContents:senderA}}};
 const chatMgr={tabPicker:{tabPickerView:{webContents:senderB}}};
 const managers=new Map([['',emptyMgr],['chat_1',chatMgr]]);
 assert.equal(findTabPickerManager(managers,senderB,'',v=>String(v||'').trim()),chatMgr);
 assert.equal(findTabPickerManager(managers,senderB,'chat_1',v=>String(v||'').trim()),chatMgr);
 assert.equal(findTabPickerManager(managers,senderA,'',v=>String(v||'').trim()),emptyMgr);
 assert.equal(findTabPickerManager(managers,{id:99},'',v=>String(v||'').trim()),null);
});

test('picker recovers from HTTP load failure using fallback URL and ignores chrome-error ready',async()=>{
 const timers=new Map();let timerId=0;
 const context={module:{exports:{}},console,setTimeout(fn,ms){timers.set(++timerId,{fn,ms});return timerId;},clearTimeout(id){timers.delete(id);}};
 vm.runInNewContext(fs.readFileSync(require.resolve('./browser-tab-picker-owner'),'utf8'),context);
 const views=[];
 class View {
  constructor(options){this.options=options;this.visible=false;const wc=this.webContents=new EventEmitter();wc.dead=false;wc.urls=[];wc.currentUrl='';wc.messages=[];
   wc.isDestroyed=()=>wc.dead;wc.getURL=()=>wc.currentUrl;wc.loadURL=url=>{
    wc.urls.push(url);wc.currentUrl=url;
    return url.startsWith('http') ? new Promise((_,reject)=>{wc.rejectPrimary=reject;}) : Promise.resolve();
   };wc.insertCSS=async()=>{};wc.send=(...args)=>wc.messages.push(args);wc.focus=()=>{};wc.isFocused=()=>false;wc.close=()=>{wc.dead=true;};views.push(this);
  }
  setVisible(value){this.visible=value;} setBounds(bounds){this.bounds=bounds;} setBackgroundColor(){}
 }
 const win=new EventEmitter();win.contentView={children:[],addChildView(v){this.children.push(v);},removeChildView(v){const i=this.children.indexOf(v);if(i>=0)this.children.splice(i,1);}};win.isDestroyed=()=>false;win.isFocused=()=>true;win.webContents={send(){},focus(){}};
 const picker=new context.module.exports.BrowserTabPicker({sessionId:'s',View,preloadPath:'p',flatChromeCSS:'',pickerUrl:()=>'http://127.0.0.1:9/picker.html',fallbackPickerUrl:()=>'data:text/html,fallback',ownerWindow:()=>win,activeTabId:()=>'t1',tabSnapshots:()=>[{id:'t1'}],tabCount:()=>1,surfaceBounds:()=>({x:0,y:60,width:800,height:600}),hostReady:()=>true});
 picker.setTabPicker({visible:true,variant:'split',anchor:{x:20,y:10,width:140,height:36}});
 const view=views[0];
 view.webContents.currentUrl='chrome-error://chromewebdata/';
 view.webContents.emit('did-finish-load');
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(picker.tabPickerReady,false);
 view.webContents.emit('did-fail-load',{},-102,'ERR_CONNECTION_REFUSED','',false);
 assert.equal(view.webContents.urls.length,1);
 view.webContents.emit('did-fail-load',{},-102,'ERR_CONNECTION_REFUSED');
 view.webContents.rejectPrimary(new Error('ERR_CONNECTION_REFUSED'));
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(view.webContents.dead,false);
 assert.equal(view.webContents.urls.length,2);
 assert.equal(view.webContents.urls.at(-1),'data:text/html,fallback');
 view.webContents.emit('did-finish-load');
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(picker.tabPickerReady,true);
 // Already-top child view is not removed/re-added on raise.
 let removals=0;const origRemove=win.contentView.removeChildView.bind(win.contentView);
 win.contentView.removeChildView=v=>{removals++;origRemove(v);};
 picker.syncTabPicker(win.contentView,true);
 assert.equal(removals,0);
 picker.dispose();
});

test('anchored picker falls back to window bounds when surface is temporarily hidden and stays open during transient hide',()=>{
 const context={module:{exports:{}},console,setTimeout:()=>1,clearTimeout(){}};
 vm.runInNewContext(fs.readFileSync(require.resolve('./browser-tab-picker-owner'),'utf8'),context);
 const views=[];
 class View {
  constructor(){this.visible=false;const wc=this.webContents=new EventEmitter();wc.isDestroyed=()=>false;wc.loadURL=async()=>{};wc.insertCSS=async()=>{};wc.send=()=>{};wc.focus=()=>{};wc.isFocused=()=>false;wc.close=()=>{};views.push(this);}
  setVisible(v){this.visible=v;} setBounds(b){this.bounds=b;} setBackgroundColor(){}
 }
 const win=new EventEmitter();win.contentView={children:[],addChildView(v){this.children.push(v);},removeChildView(v){const i=this.children.indexOf(v);if(i>=0)this.children.splice(i,1);}};win.isDestroyed=()=>false;win.isFocused=()=>true;win.getContentBounds=()=>({width:1200,height:800});win.webContents={send(){},focus(){}};
 const picker=new context.module.exports.BrowserTabPicker({sessionId:'s',View,preloadPath:'p',flatChromeCSS:'',pickerUrl:()=>'data:text/html,ok',ownerWindow:()=>win,activeTabId:()=>'t1',tabSnapshots:()=>[{id:'t1'}],tabCount:()=>1,surfaceBounds:()=>({x:0,y:0,width:0,height:0}),hostReady:()=>picker.hasAnchoredOpen()});
 const res=picker.setTabPicker({visible:true,variant:'split',anchor:{x:620,y:40,width:180,height:46}});
 assert.equal(res.visible,true);
 assert.equal(views[0].visible,true);
 assert.deepEqual({...views[0].bounds},{x:614,y:86,width:340,height:116});
 picker.syncForHiddenSurface(win.contentView,true,false);
 assert.equal(picker.tabPickerState.visible,true);
 picker.syncForHiddenSurface(win.contentView,false,false);
 assert.equal(picker.tabPickerState.visible,false);
 picker.dispose();
});

test('anchored picker ignores offscreen or mismatched surfaceBounds and opens onscreen below anchor',()=>{
 const context={module:{exports:{}},console,setTimeout:()=>1,clearTimeout(){}};
 vm.runInNewContext(fs.readFileSync(require.resolve('./browser-tab-picker-owner'),'utf8'),context);
 const views=[];
 class View {
  constructor(){this.visible=false;const wc=this.webContents=new EventEmitter();wc.isDestroyed=()=>false;wc.loadURL=async()=>{};wc.insertCSS=async()=>{};wc.send=()=>{};wc.focus=()=>{};wc.isFocused=()=>false;wc.close=()=>{};views.push(this);}
  setVisible(v){this.visible=v;} setBounds(b){this.bounds=b;} setBackgroundColor(){}
 }
 const win=new EventEmitter();win.contentView={children:[],addChildView(v){this.children.push(v);},removeChildView(v){const i=this.children.indexOf(v);if(i>=0)this.children.splice(i,1);}};win.isDestroyed=()=>false;win.isFocused=()=>true;win.getContentBounds=()=>({width:1200,height:800});win.webContents={send(){},focus(){}};
 const offscreenPicker=new context.module.exports.BrowserTabPicker({sessionId:'s',View,preloadPath:'p',flatChromeCSS:'',pickerUrl:()=>'data:text/html,ok',ownerWindow:()=>win,activeTabId:()=>'t1',tabSnapshots:()=>[{id:'t1'}],tabCount:()=>1,surfaceBounds:()=>({x:1400,y:120,width:500,height:680}),hostReady:()=>true});
 const res=offscreenPicker.setTabPicker({visible:true,variant:'split',anchor:{x:620,y:40,width:180,height:46}});
 assert.equal(res.visible,true);
 assert.equal(views[0].visible,true);
 assert.deepEqual({...views[0].bounds},{x:614,y:86,width:340,height:116});
 offscreenPicker.dispose();
 const mismatchedPicker=new context.module.exports.BrowserTabPicker({sessionId:'s',View,preloadPath:'p',flatChromeCSS:'',pickerUrl:()=>'data:text/html,ok',ownerWindow:()=>win,activeTabId:()=>'t1',tabSnapshots:()=>[{id:'t1'}],tabCount:()=>1,surfaceBounds:()=>({x:40,y:120,width:400,height:680}),hostReady:()=>true});
 const res2=mismatchedPicker.setTabPicker({visible:true,variant:'split',anchor:{x:700,y:40,width:180,height:46}});
 assert.equal(res2.visible,true);
 assert.deepEqual({...views[1].bounds},{x:694,y:86,width:340,height:116});
 mismatchedPicker.dispose();
});
