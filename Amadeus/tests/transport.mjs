// node --experimental-default-type=module --test tests/transport.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {copyFileSync, mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

const flush=()=>new Promise(resolve=>setImmediate(resolve));
const sent=[];
let socket;
globalThis.location={protocol:'http:',host:'127.0.0.1:9876'};
globalThis.WebSocket=class {
  constructor(url){socket=this;this.url=url;this.readyState=0;this.bufferedAmount=0;}
  send(value){sent.push(value);}
  close(){this.readyState=3;this.onclose?.();}
};
globalThis.window=new EventTarget();

test('web uses native fetch with local API headers and a backpressured socket',async t=>{
  const web=await import('../web/transport.js'); // No bridge.js on the web server.
  assert.equal(web.isDesktop,false);
  const {signal}=new AbortController();
  const fetch=t.mock.method(globalThis,'fetch',async()=>new Response('{}'));
  await web.request('/api/voice',{method:'POST',body:'{}',signal});
  const [url,options]=fetch.mock.calls[0].arguments;
  assert.equal(url,'/api/voice');
  assert.equal(options.method,'POST');
  assert.equal(options.body,'{}');
  assert.equal(options.signal,signal);
  assert.equal(new Headers(options.headers).get('X-Amadeus'),'1');
  assert.equal(new Headers(options.headers).get('Content-Type'),'application/json');
  const events=[];
  const call=web.connect({
    load:async()=>events.push('load'),ready:()=>events.push('ready'),
    event:data=>events.push(data),offline:()=>events.push('offline'),
  });
  assert.equal(socket.url,'ws://127.0.0.1:9876/ws');
  socket.readyState=1;
  const opening=socket.onopen();
  assert.equal(call.send({op:'tick'}),false);
  await opening;
  assert.equal(call.ready,true);
  assert.equal(call.send({op:'tick'}),true);
  const pcm=new ArrayBuffer(4);
  call.pcm(pcm);
  socket.bufferedAmount=64000;
  call.pcm(pcm);
  assert.deepEqual(sent,['{"op":"tick"}',pcm]);
  socket.onmessage({data:'{"event":"done"}'});
  socket.close();
  assert.equal(call.ready,false);
  assert.deepEqual(events,['load','ready',{event:'done'},'offline']);
});

test('a failed web load reconnects once, while a deliberate close stays closed',async()=>{
  const {connect}=await import('../web/transport.js');
  const offline=[];
  const handlers={
    load:async()=>{throw Error('load failed');},
    ready:assert.fail,event:assert.fail,offline:message=>offline.push(message),
  };
  const call=connect(handlers);
  socket.readyState=1;
  await socket.onopen();
  assert.equal(call.ready,false);
  assert.equal(socket.readyState,3);
  const next=connect({...handlers,load:flush});
  socket.readyState=1;
  const opening=socket.onopen();
  next.close();
  await opening;
  assert.equal(next.ready,false);
  assert.deepEqual(offline,['load failed']);
});

test('desktop routes requests, operations and PCM through the packaged bridge only',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'amadeus-transport-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  for(const file of ['web/transport.js','desktop/bridge.js']){
    copyFileSync(new URL('../'+file,import.meta.url),join(dir,file.split('/')[1]));
  }
  const wire=[];
  const host=Object.assign(new EventTarget(),{postMessage:data=>wire.push(data)});
  window.chrome={webview:host};
  t.after(()=>delete window.chrome);
  t.mock.method(globalThis,'fetch',()=>assert.fail('unexpected fetch'));
  t.mock.method(globalThis,'WebSocket',()=>assert.fail('unexpected WebSocket'));
  const desktop=await import(pathToFileURL(join(dir,'transport.js')));
  assert.equal(desktop.isDesktop,true);
  const packet=data=>host.dispatchEvent(new MessageEvent('message',{data}));
  const call=desktop.connect({load:async()=>{},ready(){},event(){},offline:assert.fail});
  t.after(()=>call.close());
  await flush();
  assert.equal(wire[0].type,'reset');
  packet({type:'ready',id:wire[0].id});
  await flush();
  assert.equal(call.send({op:'tick'}),true);
  call.pcm(new Uint8Array([0,1]).buffer);
  assert.deepEqual(wire.slice(1),[{type:'op',data:{op:'tick'}},{type:'pcm',data:'AAE='}]);
  const controller=new AbortController();
  const pending=desktop.request('/api/voice/start',{method:'POST',signal:controller.signal});
  const request=wire.at(-1);
  assert.equal(request.type,'request');
  assert.equal(request.path,'/api/voice/start');
  controller.abort();
  await assert.rejects(pending,{name:'AbortError'});
  assert.deepEqual(wire.at(-1),{type:'abort',id:request.id});
});

test('#sound off/on during startup ignores obsolete rejection, cleanup and success',async t=>{
  // Mount the real handlers without the lab renderer, timers or an audio device.
  const element=()=>({
    value:'',lastChild:{},elements:{kind:{add(){}}},classList:{toggle(){}},
    getContext:()=>({}),append(){},replaceChildren(){},prepend(){},
    setAttribute(name,value){this[name]=value;},
  });
  const nodes=new Map();
  const id=name=>{
    if(!nodes.has(name))nodes.set(name,element());
    return nodes.get(name);
  };
  globalThis.document=Object.assign(new EventTarget(),{
    body:element(),getElementById:id,querySelector:id,querySelectorAll:()=>[],
    createElement:element,createElementNS:element,createDocumentFragment:element,
  });
  globalThis.localStorage={getItem(){},setItem(){}};
  globalThis.Option=class {};
  globalThis.AudioContext=class {createAnalyser(){return {connect(){}};}};
  t.mock.method(globalThis,'setInterval',()=>{});
  t.mock.method(globalThis,'setTimeout',()=>{});
  const starts=[];
  t.mock.method(globalThis,'fetch',async(url,{signal}={})=>{
    if(url==='/assets/sample.wav')return new Promise(()=>{});
    if(url==='/api/state')return Response.json({brain:{},prefs:{},initiative:{},reminders:[],session:1});
    if(url.startsWith('/api/history?'))return Response.json([]);
    assert.equal(url,'/api/voice/start');
    return new Promise((resolve,reject)=>starts.push({signal,reject,finish:()=>resolve(Response.json({}))}));
  });
  await import('../web/app.js');
  socket.readyState=1;
  await socket.onopen();
  const sound=id('sound'), link=id('link'), toast=id('toast');
  const first=sound.onclick();
  sound.onclick();
  assert.equal(sound['aria-pressed'],'false');
  const second=sound.onclick();
  assert.equal(starts.length,2);
  assert.equal(starts[0].signal.aborted,true);
  starts[0].reject(new DOMException('cancelled','AbortError'));
  await first;
  assert.equal(sound['aria-pressed'],'true');
  assert.equal(link.textContent,'语音加载中');
  sound.onclick();
  assert.equal(starts[1].signal.aborted,true);
  const third=sound.onclick();
  const loading=toast.textContent;
  starts[1].finish();
  await second;
  assert.equal(toast.textContent,loading);
  assert.equal(link.textContent,'语音加载中');
  starts[2].finish();
  await third;
  assert.equal(sound['aria-pressed'],'true');
  assert.equal(link.textContent,'本地在线');
  assert.match(toast.textContent,/已就绪/);
  sound.onclick();
  const failed=sound.onclick();
  starts[3].reject(Error('unavailable'));
  await failed;
  assert.equal(sound['aria-pressed'],'false');
  assert.equal(toast.textContent,'unavailable');
});
