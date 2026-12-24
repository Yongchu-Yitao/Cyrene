(function(method, args) {
  try {
    const state = window.__cyreneNativeDOM || (window.__cyreneNativeDOM = { refs: new Map(), sequence: 0 });
    const visible = el => { const r=el.getBoundingClientRect(), s=getComputedStyle(el);return r.width>0&&r.height>0&&s.display!=="none"&&s.visibility!=="hidden"; };
    const info = () => ({ ok:true, url:location.href, title:document.title, status:200 });
    const text = el => String(el.innerText || el.getAttribute("aria-label") || el.getAttribute("placeholder") || "").trim();
    const box = el => {const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};};
    const elements = () => Array.from(document.querySelectorAll('a[href],button,input,textarea,select,[role="button"],[contenteditable="true"]')).filter(visible);
    const element = () => {
      const el = args.ref ? state.refs.get(String(args.ref)) : args.selector ? document.querySelector(args.selector) : null;
      if (!el || !el.isConnected || !visible(el)) throw Error("Element unavailable; take a fresh snapshot");
      return el;
    };
    const links = () => Array.from(document.querySelectorAll('a[href]')).filter(visible).slice(0,200).map(el=>({text:text(el),url:el.href}));
    if (method === "snapshot" || method === "inspect") {
      state.refs.clear();
      const list=elements().slice(0, Math.max(1,Math.min(200,args.maxElements||80))).map(el=>{
        const ref="a"+(++state.sequence);state.refs.set(ref,el);
        const b=box(el);
        return {ref,tag:el.tagName.toLowerCase(),role:el.getAttribute("role")||"",text:text(el).slice(0,Math.min(args.textLimit||160,1000)),inputType:el.getAttribute("type")||"",box:b,rect:{x:b.x,y:b.y,w:b.width,h:b.height},href:el.href||"",accept:el.getAttribute("accept")||"",multiple:!!el.multiple};
      });
      return {...info(),text:(document.body?.innerText||"").slice(0,Math.max(0,Math.min(50000,args.maxChars??8000))),elements:list,links:links()};
    }
    if (method === "visibleLinkMatches") return {...info(),matches:links().filter(link=>link.url===args.url)};
    if (["click","clickRef","clickText","clickAt"].includes(method)) {
      let el;
      if (method === "clickText") el=elements().find(el=>args.exact?text(el)===args.text:text(el).includes(args.text));
      else if(method === "clickAt") el=document.elementFromPoint(Number(args.x),Number(args.y));
      else el=element();
      if(!el||!visible(el)) throw Error("Clickable element not found");
      el.scrollIntoView({block:"center"});el.click();return {...info(),box:box(el)};
    }
    if (method === "type" || method === "typeRef") {
      const el=element();if(el.disabled||el.readOnly||el.type==="file") throw Error("Element is not editable");
      el.focus();
      if(el.isContentEditable) el.textContent=String(args.text||"");
      else {const proto=el instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:el instanceof HTMLInputElement?HTMLInputElement.prototype:null;
        if(!proto) throw Error("Element is not a text field");Object.getOwnPropertyDescriptor(proto,"value").set.call(el,String(args.text||""));}
      el.dispatchEvent(new Event("input",{bubbles:true}));el.dispatchEvent(new Event("change",{bubbles:true}));
      if(args.submit&&el.form)el.form.requestSubmit();return {...info(),box:box(el)};
    }
    if (["keyPress","keyDown","keyUp","keyType"].includes(method)) {
      let targetBox=null;
      if (method !== "keyUp" && args.ref) {
        const refEl=state.refs.get(String(args.ref));
        if (!refEl || !refEl.isConnected || !visible(refEl)) throw Error("Element unavailable; take a fresh snapshot");
        refEl.scrollIntoView({block:"nearest",inline:"nearest"});
        if (typeof refEl.focus==="function") refEl.focus({preventScroll:true});
        targetBox=box(refEl);
      }
      const target=document.activeElement||document.body||document.documentElement;
      const isEditable=el=>el&&!el.disabled&&!el.readOnly&&(el.tagName==="TEXTAREA"||(el.tagName==="INPUT"&&!["button","checkbox","color","file","hidden","image","radio","range","reset","submit"].includes(String(el.type||"text").toLowerCase()))||el.isContentEditable);
      const insertAtCursor=(el,ch)=>{
        if (el.isContentEditable) {
          document.execCommand?.("insertText",false,ch);
        } else {
          const proto=el instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:el instanceof HTMLInputElement?HTMLInputElement.prototype:null;
          const setter=proto&&Object.getOwnPropertyDescriptor(proto,"value")?.set;
          const val=String(el.value??"");
          const s=typeof el.selectionStart==="number"?el.selectionStart:val.length;
          const e=typeof el.selectionEnd==="number"?el.selectionEnd:val.length;
          const next=val.slice(0,s)+ch+val.slice(e);
          if(setter) setter.call(el,next); else el.value=next;
          if(typeof el.setSelectionRange==="function") el.setSelectionRange(s+ch.length,s+ch.length);
        }
        el.dispatchEvent(new Event("input",{bubbles:true}));
      };
      const modMap={ctrl:"control",control:"control",alt:"alt",option:"alt",opt:"alt",shift:"shift",meta:"meta",cmd:"meta",command:"meta",super:"meta",controlormeta:"control",cmdorctrl:"control"};
      const keyMap={enter:"Enter",return:"Enter",escape:"Escape",esc:"Escape",tab:"Tab",backspace:"Backspace",delete:"Delete",del:"Delete",insert:"Insert",ins:"Insert",space:" ",spacebar:" ",arrowup:"ArrowUp",up:"ArrowUp",arrowdown:"ArrowDown",down:"ArrowDown",arrowleft:"ArrowLeft",left:"ArrowLeft",arrowright:"ArrowRight",right:"ArrowRight",home:"Home",end:"End",pageup:"PageUp",pgup:"PageUp",pagedown:"PageDown",pgdown:"PageDown",plus:"+",minus:"-"};
      const parseKey=(raw,extraMods,allowChord)=>{
        if(typeof raw!=="string"||!raw) throw Error("Key must be a non-empty string");
        let modTokens=[],keyToken="";
        if(raw===" "||raw==="+"){keyToken=raw;}
        else{
          const trimmed=raw.trim();if(!trimmed) throw Error("Key must not be empty");
          if(trimmed==="+") keyToken="+";
          else if(trimmed.endsWith("++")){const p=trimmed.slice(0,-2).split("+");if(!p.length||p.some(x=>!x.trim())) throw Error("Invalid key chord");modTokens=p.map(x=>x.trim());keyToken="+";}
          else{const p=trimmed.split("+");if(p.some(x=>!x.trim())) throw Error("Invalid key chord");keyToken=p.pop().trim();modTokens=p.map(x=>x.trim());}
        }
        const extra=Array.isArray(extraMods)?extraMods:[];
        if(!allowChord&&(modTokens.length||extra.length)) throw Error("Chords are not supported");
        const mods=new Set();
        for(const t of [...modTokens,...extra]){const m=modMap[String(t).trim().toLowerCase()];if(!m) throw Error("Unknown modifier: "+t);mods.add(m);}
        const lower=keyToken.toLowerCase();
        const key=keyToken===" "?" ":keyToken==="+"?"+":keyMap[lower]||(modMap[lower]?({control:"Control",alt:"Alt",shift:"Shift",meta:"Meta"}[modMap[lower]]):/^f([1-9]|1[0-9]|2[0-4])$/i.test(keyToken)?("F"+keyToken.slice(1)):Array.from(keyToken).length===1?keyToken:null);
        if(!key) throw Error("Unsupported key: "+keyToken);
        return {key,ctrlKey:mods.has("control"),altKey:mods.has("alt"),shiftKey:mods.has("shift"),metaKey:mods.has("meta")};
      };
      if (method === "keyType") {
        const str=String(args.text??"");if(!str) throw Error("text must be a non-empty string");
        for (const ch of Array.from(str)) {
          const evKey=ch==="\n"||ch==="\r"?"Enter":ch==="\t"?"Tab":ch;
          const init={key:evKey,bubbles:true,cancelable:true};
          const kd=new KeyboardEvent("keydown",init);
          target.dispatchEvent(kd);
          if(!kd.defaultPrevented&&isEditable(target)&&ch!=="\t"){
            if(ch==="\n"||ch==="\r"){if(target.tagName==="TEXTAREA"||target.isContentEditable)insertAtCursor(target,"\n");else if(target.form)target.form.requestSubmit();}
            else insertAtCursor(target,ch);
          }
          target.dispatchEvent(new KeyboardEvent("keyup",init));
        }
        return {...info(),length:Array.from(str).length,box:targetBox};
      }
      const parsed=parseKey(args.key,method==="keyPress"?args.modifiers:[],method==="keyPress");
      const init={key:parsed.key,ctrlKey:parsed.ctrlKey,altKey:parsed.altKey,shiftKey:parsed.shiftKey,metaKey:parsed.metaKey,bubbles:true,cancelable:true};
      if(method==="keyDown"){target.dispatchEvent(new KeyboardEvent("keydown",init));return {...info(),key:parsed.key,box:targetBox};}
      if(method==="keyUp"){target.dispatchEvent(new KeyboardEvent("keyup",init));return {...info(),key:parsed.key};}
      const repeat=Math.max(1,Math.min(50,Number(args.repeat)||1));
      for(let i=0;i<repeat;i++){
        const kd=new KeyboardEvent("keydown",init);
        target.dispatchEvent(kd);
        if(!kd.defaultPrevented&&!parsed.ctrlKey&&!parsed.altKey&&!parsed.metaKey&&isEditable(target)){
          if(parsed.key==="Enter"){if(target.tagName==="TEXTAREA"||target.isContentEditable)insertAtCursor(target,"\n");else if(target.form)target.form.requestSubmit();}
          else if(Array.from(parsed.key).length===1){insertAtCursor(target,parsed.key);}
        }
        target.dispatchEvent(new KeyboardEvent("keyup",init));
      }
      return {...info(),key:parsed.key,repeat,box:targetBox};
    }
    if(method === "scroll") {window.scrollBy(Number(args.x??args.deltaX??0),Number(args.y??args.deltaY??500));return info();}
    if(method === "waitFor") return {...info(),matched:(!args.selector||!!document.querySelector(args.selector))&&(!args.text||(document.body?.innerText||"").includes(args.text))&&(!args.urlContains||location.href.includes(args.urlContains))};
    if(method === "setMuted") {document.querySelectorAll("audio,video").forEach(el=>el.muted=!!args.muted);return info();}
    return {ok:false,code:"ANDROID_BROWSER_UNSUPPORTED",error:"Unsupported Android page command: "+method};
  } catch(error) {return {ok:false,code:"ANDROID_BROWSER_PAGE_ERROR",error:String(error.message||error)};}
})
