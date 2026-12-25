// node --experimental-default-type=module --test tests/desktop_recovery.mjs
import test from 'node:test';
import assert from 'node:assert/strict';

const wire=[];
const host=Object.assign(new EventTarget(),{postMessage:data=>wire.push(data)});
globalThis.window={chrome:{webview:host}};
const {connectDesktop,request}=await import('../desktop/bridge.js');
const packet=data=>host.dispatchEvent(new MessageEvent('message',{data}));
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('engine recovery reloads state exactly once and never retries a turn or a write',async t=>{
  const events=[], offline=[], ready=[];
  const connect=()=>connectDesktop({
    load:async()=>{await request('/api/state');await request('/api/history');},
    ready:()=>ready.push(true),event:e=>events.push(e),offline:why=>offline.push(why)
  });
  const reply=async(path)=>{
    const message=wire.at(-1);
    assert.equal(message.path,path);
    packet({type:'response',id:message.id,status:200,body:'{}'});
    await flush();
  };
  let previous;
  for(let attempt=0;attempt<2;attempt++){
    const call=connect();
    t.after(()=>call.close());
    await flush();
    const reset=wire.at(-1);
    assert.equal(reset.type,'reset');
    assert.ok(Number.isInteger(reset.id));
    assert.notEqual(reset.id,previous);
    packet({type:'ready'}); // Unsolicited process startup.
    packet({type:'ready',id:previous});
    assert.equal(call.connected,false);
    packet({type:'ready',id:reset.id});
    packet({type:'ready',id:reset.id});
    assert.equal(call.connected,true);
    assert.equal(call.send({op:'invite'}),false);
    packet({type:'event',data:{event:'mic',on:true}});
    await reply('/api/state');
    await reply('/api/history');
    assert.equal(call.ready,true);
    if(!attempt){
      assert.equal(call.send({op:'say',text:'只发一次'}),true);
      const pending=request('/api/reminders',{method:'POST',body:'{}'});
      packet({type:'disconnected',detail:'引擎重启中'});
      packet({type:'disconnected'});
      packet({type:'event',data:{event:'delta'}});
      await assert.rejects(pending,{name:'AbortError'});
      assert.equal(call.ready,false);
      assert.equal(call.send({op:'say',text:'不能发送'}),false);
      call.pcm(new ArrayBuffer(20));
    }
    previous=reset.id;
  }
  assert.deepEqual(offline,['引擎重启中']);
  assert.deepEqual(events,[]);
  assert.equal(ready.length,2);
  assert.equal(wire.filter(m=>m.type==='op').length,1);
  assert.equal(wire.filter(m=>m.type==='pcm').length,0);
  assert.deepEqual(wire.filter(m=>m.type==='request').map(m=>m.path),[
    '/api/state','/api/history','/api/reminders','/api/state','/api/history'
  ]);
});
