// Synthetic storage and lock tests. Browser IndexedDB/encryption tests remain required.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source = fs.readFileSync(new URL('../js/save-queue.js', import.meta.url), 'utf8');
function harness(src, options={}) {
  const data = new Map();
  const apiCalls = [], completedLocks=[], alerts=[];
  const copy = v => v == null ? v : JSON.parse(JSON.stringify(v));
  const textEncoder=class{encode(v){return v}};
  const textDecoder=class{decode(v){return v}};
  const fakeCrypto={randomUUID:()=>"new-op",getRandomValues:a=>a,subtle:{importKey:async()=>({}),digest:async()=>new Uint8Array([0]),decrypt:async(_a,_k,v)=>v,encrypt:async(_a,_k,v)=>v}};
  let closed=false;
  const db={close(){closed=true},transaction(_name,mode){
    if(closed)throw Error("closed");
    let pending=0,finished=false;
    const tx={};
    function makeRequest(fn){
      const req={};pending++;
      Promise.resolve().then(()=>{
        try{req.result=fn();req.onsuccess?.();pending--;Promise.resolve().then(()=>{if(pending===0&&!finished){finished=true;tx.oncomplete?.()}})}
        catch(e){finished=true;req.error=e;tx.error=e;tx.onabort?.()}
      });
      return req;
    }
    tx.objectStore=()=>({
      get:k=>makeRequest(()=>copy(data.get(k))),
      getAll:()=>makeRequest(()=>[...data.values()].map(copy)),
      add:(v,k)=>makeRequest(()=>{if(data.has(k))throw Object.assign(Error("duplicate"),{name:"ConstraintError"});data.set(k,copy(v));return k}),
      put:(v,k)=>makeRequest(()=>{data.set(k,copy(v));return k}),
      delete:k=>makeRequest(()=>data.delete(k))
    });
    return tx;
  }};
  const indexedDB={open(){const req={result:db};Promise.resolve().then(async()=>{
    if(options.openGate)await options.openGate();
    if(options.openError){req.error=Error('fixture storage blocked');req.onerror?.();}
    else req.onsuccess?.();
  });return req}};
  const listeners=new Map();
  const win={addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener:(name)=>listeners.delete(name)};
  class Element {
    constructor(){this.children=[];this.hidden=false;this.textContent=""}
    append(...items){this.children.push(...items)}
    replaceChildren(...items){this.children=items}
    setAttribute(){}
    showModal(){}
    close(){}
    remove(){}
  }
  const doc={body:new Element(),createElement:()=>new Element()};
  let gate=options.gate;
  const nav={onLine:options.onLine!==false,locks:{async request(slot,fn){if(gate){const g=gate;gate=null;await g()}try{return await fn()}finally{completedLocks.push({slot,manual:data.get(slot)?.manual,exists:data.has(slot)})}}}};
  const state={accountId:"owner",authToken:"token",outbox:null};
  const read=async(url,token)=>{apiCalls.push({method:"GET",url});return options.read?options.read(url,token):{item:{_updatedAt:10}}};
  const request=async(url,opt)=>{apiCalls.push({method:"PUT",url,body:JSON.parse(opt.body)});return options.request?options.request(url,opt):{id:"o1",updatedAt:11}};
  const fakeGlobal={indexedDB,crypto:fakeCrypto,structuredClone:copy};
  const env={readApiJson:read,requestApiJson:request,TextEncoder:textEncoder,TextDecoder:textDecoder,Uint8Array,Array,globalThis:fakeGlobal,indexedDB,crypto:fakeCrypto,structuredClone:copy,navigator:nav,window:win,document:doc,IDBKeyRange:{bound:(...args)=>args},atob:()=>"",setTimeout:(fn,ms)=>{if(options.expireInit&&ms===500)Promise.resolve().then(fn);return 0},performance:{now:()=>0,clearMeasures(){},measure(){}},alert:m=>alerts.push(m),confirm:()=>true,URLSearchParams:class{constructor(o){this.o=o}toString(){return Object.entries(this.o).map(([k,v])=>k+"="+v).join("&")}}};
  const run=new Function(...Object.keys(env),src.replace(/^import .*;\n/gm,"").replace(/^export /gm,"")+"\nreturn startSaveQueue;")(...Object.values(env));
  return {data,apiCalls,completedLocks,state,doc,nav,listeners,start:()=>run(state,{ownerId:"owner",key:"fixture",entities:["orders"]},()=>{},async()=>{}),seed:manual=>data.set("00:00",{slot:"00:00",op:"fixture-op",iv:[],data:JSON.stringify({entity:"orders",row:{id:"o1",orderNumber:"T1"},expected:10}),manual}),retryButton(){function find(el){if(!el||typeof el!=="object")return null;if(el.textContent==="核對並重試")return el;for(const child of el.children||[]){const r=find(child);if(r)return r}return null}return find(doc.body)}};
}
async function settle(n=120){for(let i=0;i<n;i++)await Promise.resolve()}
async function runCases(src){
  const results=[];
  let release;
  const h=harness(src,{gate:()=>new Promise(r=>release=r)});h.seed(false);h.start();await settle();
  if(typeof release!=="function")throw Error("lock gate not reached");
  h.data.get("00:00").manual=true;release();await settle();
  results.push({name:"cross-tab manual flag blocks automatic send",ok:h.apiCalls.length===0&&h.state.outbox.list("orders")[0]?.manual===true&&h.data.has("00:00")});
  if(h.retryButton()){await h.retryButton().onclick();await settle();}
  results.push({name:"explicit manual retry can resolve the same operation",ok:h.apiCalls.filter(x=>x.method==="PUT").length===1&&h.state.outbox.list("orders").length===0&&!h.data.has("00:00")});
  const c=harness(src,{read:async()=>({item:{_updatedAt:99}})});c.seed(false);c.start();await settle();
  results.push({name:"definite conflict persists manual flag before lock release",ok:c.apiCalls.filter(x=>x.method==="PUT").length===0&&c.completedLocks[0]?.manual===true&&c.state.outbox.list("orders")[0]?.manual===true});
  let releaseSubmit;
  const s=harness(src,{gate:()=>new Promise(r=>releaseSubmit=r)});s.start();await settle();
  let sent=0;
  const submitted=s.state.outbox.submit("orders",{id:"o1",orderNumber:"T1"},0,async()=>{sent++;return true}).then(()=>false,()=>true);
  await settle();
  if(typeof releaseSubmit!=="function")throw Error("submit gate not reached");
  s.data.delete("00:00");releaseSubmit();await settle();
  results.push({name:"foreground save checks persisted operation under shared lock",ok:await submitted===true&&sent===0});
  return results;
}
test('save queue respects shared manual state and operation ownership', async () => {
  for (const result of await runCases(source)) assert.equal(result.ok, true, result.name);
});


test('slow or unavailable queue initialization never bypasses pending records', async () => {
  let release;
  const slow=harness(source,{openGate:()=>new Promise(r=>release=r),expireInit:true});
  slow.seed(true);slow.start();await settle();
  let sent=0;
  const submit=()=>slow.state.outbox.submit("orders",{id:"o1",orderNumber:"T1"},10,async()=>{sent++;return true});
  await assert.rejects(submit(),/仍在讀取/);
  assert.equal(sent,0);
  assert.equal(slow.data.size,1);
  release();await settle();
  await assert.rejects(submit(),/待儲存/);
  assert.equal(sent,0);
  const broken=harness(source,{openError:true});broken.start();await settle();
  await assert.rejects(broken.state.outbox.submit("orders",{id:"new",orderNumber:"T2"},0,async()=>{sent++;return true}),/無法確認本機待辦/);
  assert.equal(sent,0);
});
