// node --experimental-default-type=module --test tests/camera.mjs
// Simulate the permission prompt, device and JPEG encoder without hardware.
import test from 'node:test';
import assert from 'node:assert/strict';

class Element extends EventTarget{
  classList={add(){},remove(){}};
  setAttribute(name,value){this[name]=value;}
  append(){}
  replaceChildren(){}
  focus(){}
  showModal(){this.open=true;}
  close(){this.open=false;}
}
const dom={}, frames=[], notices=[], requests=[];
const jpeg='data:image/jpeg;base64,/9j/2Q==';
let model, allowed, focused, encode, acquire;
const mediaDevices={getUserMedia:opts=>{requests.push(opts);return acquire();}};
Object.defineProperty(globalThis,'navigator',{value:{mediaDevices},configurable:true});
globalThis.document=Object.assign(new EventTarget(),{
  querySelectorAll:()=>[],
  getElementById:id=>dom[id]??=new Element(),
  createElementNS:()=>new Element(),
  hasFocus:()=>focused,
  createElement:tag=>{
    assert.equal(tag,'canvas');
    return {
      getContext:()=>({drawImage:(video,x,y,w,h)=>frames.push([w,h])}),
      toDataURL:(format,quality)=>encode(format,quality)
    };
  }
});
globalThis.window=new EventTarget();
function device(){
  const track=Object.assign(new EventTarget(),{
    readyState:'live',enabled:true,muted:false,stop(){this.readyState='ended';}
  });
  return {track,getTracks:()=>[track],getVideoTracks:()=>[track]};
}
const {createCamera}=await import('../web/camera.js');
const camera=createCamera({brain:()=>model,canStart:()=>allowed,toast:m=>notices.push(m)});
const open=()=>{dom.camera.onclick();return dom.cameraStart.onclick();};
test.beforeEach(()=>{
  model={configured:true,model:'vision',base:'https://model.invalid/v1',provider:'A'};
  document.hidden=false;
  allowed=focused=true;
  encode=()=>jpeg;
  acquire=async()=>device();
  for(const list of [frames,notices,requests])list.length=0;
  Object.assign(dom.cameraVideo,{videoWidth:1920,videoHeight:1080,readyState:4,play:async()=>{}});
});
test.afterEach(()=>camera.stop());

test('camera requires a connected model, current conversation, and explicit consent',async()=>{
  assert.equal(camera.snapshot(),null);
  model.configured=false;
  await open();
  assert.match(notices.at(-1),/图片输入/);
  model.configured=true;
  allowed=false;
  await open();
  allowed=true;
  dom.camera.onclick();
  assert.equal(dom.cameraConsent.open,true);
  assert.equal(dom.cameraHost.textContent,'model.invalid');
  dom.cameraCancel.onclick();
  assert.deepEqual(requests,[]);
  assert.equal(camera.active,false);
});
test('video-only preview never encodes until send, scales without cropping and releases on close',async()=>{
  await open();
  assert.equal(requests.length,1);
  assert.equal(requests[0].audio,false);
  assert.equal(camera.active,true);
  assert.deepEqual(frames,[]);
  assert.equal(camera.snapshot(),jpeg);
  assert.deepEqual(frames,[[960,540]]);
  const {track}=dom.cameraVideo.srcObject;
  dom.cameraClose.onclick();
  assert.equal(track.readyState,'ended');
  assert.equal(dom.cameraVideo.srcObject,null);
  assert.equal(dom.cameraPreview.hidden,true);
  assert.equal(camera.snapshot(),null);
});
test('portrait frames use a smaller second pass, never return oversized or non-JPEG data',async()=>{
  await open();
  Object.assign(dom.cameraVideo,{videoWidth:1080,videoHeight:1920});
  encode=()=>frames.length===1?jpeg+'a'.repeat(480*1024):jpeg;
  assert.equal(camera.snapshot(),jpeg);
  assert.deepEqual(frames,[[540,960],[360,640]]);
  encode=()=> 'data:image/png;base64,AAAA';
  assert.equal(camera.snapshot(),null);
  assert.equal(camera.active,false);
});
test('late permission cannot revive a cancelled camera or replace another session',async()=>{
  let grant;
  acquire=()=>new Promise(resolve=>grant=resolve);
  const pending=open(), late=device();
  assert.equal(camera.starting,true);
  assert.equal(camera.snapshot(),null);
  dom.camera.onclick();
  assert.equal(camera.starting,false);
  acquire=async()=>device();
  await open();
  const stream=dom.cameraVideo.srcObject;
  grant(late);
  await pending;
  assert.equal(late.track.readyState,'ended');
  assert.equal(dom.cameraVideo.srcObject,stream);
});
test('returning from a permission prompt in the background releases the stream',async()=>{
  const stream=device();
  acquire=async()=>{focused=false;return stream;};
  await open();
  assert.equal(stream.track.readyState,'ended');
  assert.equal(camera.active,false);
  assert.equal(camera.snapshot(),null);
});
test('permission denied and playback failure release the preview without exposing raw errors',async()=>{
  acquire=async()=>{throw new DOMException('private','NotAllowedError');};
  await open();
  assert.match(notices.at(-1),/权限/);
  assert.doesNotMatch(notices.at(-1),/private/);
  const stream=device();
  acquire=async()=>stream;
  dom.cameraVideo.play=async()=>{throw Error('private');};
  await open();
  assert.equal(stream.track.readyState,'ended');
  assert.equal(dom.cameraVideo.srcObject,null);
  assert.equal(camera.active,false);
});
test('consent is invalidated before permission or before capture if the provider changes',async()=>{
  dom.camera.onclick();
  model.provider='B';
  await dom.cameraStart.onclick();
  assert.deepEqual(requests,[]);
  await open();
  model.provider='C';
  assert.equal(camera.snapshot(),null);
  assert.equal(camera.active,false);
  assert.deepEqual(frames,[]);
});
for(const event of ['blur','pagehide','visibilitychange','ended','mute']){
  test(event+' releases camera and rejects stale frames',async()=>{
    await open();
    const {track}=dom.cameraVideo.srcObject;
    if(event==='visibilitychange')document.hidden=true;
    const node=event==='visibilitychange'?document:['ended','mute'].includes(event)?track:window;
    node.dispatchEvent(new Event(event));
    assert.equal(track.readyState,'ended');
    assert.equal(camera.active,false);
    assert.equal(camera.snapshot(),null);
  });
}
