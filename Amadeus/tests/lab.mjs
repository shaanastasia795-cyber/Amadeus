// node --experimental-default-type=module --test tests/lab.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {setMaxListeners} from 'node:events';
import {PerspectiveCamera} from '../web/lab/three.min.js';
import {rig} from '../web/lab/camera.js';

function rigEvents(){
  const events=new AbortController();
  // Browser listeners for the whole rig share the scene's disposal signal.
  setMaxListeners(20,events.signal);
  return events;
}

test('Lab context follows the rendered lens, presets, movement and return to the call',()=>{
  globalThis.window=new EventTarget();
  globalThis.document=new EventTarget();
  globalThis.matchMedia=()=>({matches:false});
  const canvas=new EventTarget(), camera=new PerspectiveCamera();
  canvas.style={};
  const controls=rig(canvas,camera,{},false,rigEvents().signal);
  assert.deepEqual(controls.snapshot(),{mode:'call'});
  for(const shot of ['window','lounge','kitchen','home']){
    controls.switchTo(true,shot);
    assert.deepEqual(controls.snapshot(),{mode:'lab',moving:true});
    controls.update(2,1.4);
    controls.update(.1,1.4);
    const snapshot=controls.snapshot();
    assert.equal(snapshot.shot,shot);
    assert.equal(snapshot.x,camera.position.x);
    assert.equal(snapshot.y,-camera.position.z);
    assert.equal(snapshot.h,camera.position.y);
    assert.equal(snapshot.yaw,camera.rotation.y);
    assert.equal(snapshot.pitch,camera.rotation.x);
  }
  const home=controls.snapshot();
  canvas.dispatchEvent(Object.assign(new Event('wheel'),{deltaY:1}));
  controls.update(.1,.4);
  assert.equal(controls.snapshot().fov,camera.fov);
  assert.ok(camera.fov>home.fov);
  controls.stick.x=1;
  controls.update(.1,.4);
  assert.notEqual(controls.snapshot().x,home.x);
  assert.equal(controls.snapshot().shot,undefined);
  controls.switchTo(false);
  controls.update(2,1.4);
  assert.deepEqual(controls.snapshot(),{mode:'call'});
});

function labRig(reduced=true){
  globalThis.window=new EventTarget();
  globalThis.document=new EventTarget();
  document.querySelector=()=>null;
  globalThis.matchMedia=()=>({matches:reduced});
  const events=rigEvents(), canvas=new EventTarget(), camera=new PerspectiveCamera();
  const emit=(target,name,fields={})=>target.dispatchEvent(Object.assign(new Event(name,{cancelable:true}),fields));
  const lock=element=>{document.pointerLockElement=element;emit(document,'pointerlockchange');};
  document.exitPointerLock=()=>lock(null);
  Object.assign(canvas,{style:{},clientWidth:900,focus(){},setPointerCapture(){},requestPointerLock:()=>lock(canvas)});
  const view=rig(canvas,camera,{},true,events.signal);
  const read=()=>{view.update(.1,1.5);return view.snapshot();};
  const mouse=(movementX,movementY)=>emit(canvas,'mousemove',{movementX,movementY,buttons:0});
  const click=()=>emit(canvas,'pointerdown',{pointerType:'mouse',button:0});
  return {canvas,view,events,emit,lock,read,mouse,click};
}

test('Lab follows unpressed mouse movement and Escape releases the pointer before call shortcuts',()=>{
  const {canvas,view,emit,read,mouse,click}=labRig();
  const before=read();
  mouse(50,20);
  assert.deepEqual(read(),before);
  click();
  assert.equal(document.pointerLockElement,canvas);
  mouse(60,-30);
  const moved=read();
  assert.ok(moved.yaw<before.yaw && moved.pitch>before.pitch);
  mouse(-60,30);
  assert.ok(Math.abs(read().yaw-before.yaw)<1e-6);
  let cuts=0;
  document.addEventListener('keydown',()=>cuts++);
  assert.equal(emit(document,'keydown',{key:'Escape'}),false);
  assert.equal(cuts,0);
  assert.equal(document.pointerLockElement,null);
  const stopped=read();
  mouse(-450,150);
  assert.deepEqual(read(),stopped);
  click();
  mouse(0,5000);
  assert.equal(read().pitch,-1.32);
  view.switchTo(false);
  assert.equal(document.pointerLockElement,null);
  click();
  assert.equal(view.mouse,'free');
  emit(document,'keydown',{key:'Escape'});
  assert.equal(cuts,1);
});

test('Lab releases on focus changes, native unlock and teardown, and rejects a late lock',()=>{
  const {canvas,events,view,emit,lock,read,click}=labRig();
  for(const release of [()=>emit(window,'blur'),()=>emit(document,'visibilitychange'),
    ()=>emit(document,'focusin'),()=>lock(null)]){
    click();
    assert.equal(view.mouse,'locked');
    emit(window,'keydown',{code:'KeyW'});
    const before=read();
    release();
    assert.equal(view.mouse,'free');
    assert.deepEqual(read(),before);
  }
  canvas.requestPointerLock=()=>{};
  click();
  assert.equal(view.mouse,'pending');
  view.switchTo(false);
  lock(canvas);
  assert.equal(document.pointerLockElement,null);
  view.switchTo(true);
  click();
  lock(canvas);
  events.abort();
  assert.equal(document.pointerLockElement,null);
});

test('Mouse movement during Lab entry survives the animation without changing the home preset',()=>{
  const {view,read,click,mouse}=labRig(false);
  const home=read();
  view.switchTo(false);
  view.update(2,1.5);
  view.switchTo(true);
  click();
  assert.ok(view.moving);
  mouse(100,50);
  view.update(2,1.5);
  const turned=read();
  assert.ok(turned.yaw<home.yaw && turned.pitch<home.pitch);
  view.switchTo(true);
  view.update(2,1.5);
  assert.equal(read().shot,'home');
});

test('Lab supports canvas motion when lock is denied, and keeps touch drag independent',async()=>{
  const {view,canvas,emit,click,read,mouse}=labRig();
  canvas.requestPointerLock=()=>Promise.reject(new Error('denied'));
  click();
  await Promise.resolve();
  assert.equal(view.mouse,'hover');
  const before=read();
  mouse(-40,30);
  const after=read();
  assert.ok(after.yaw>before.yaw && after.pitch<before.pitch);
  emit(document,'keydown',{key:'Escape'});
  mouse(50,50);
  assert.deepEqual(read(),after);
  const touch={pointerType:'touch',button:0,pointerId:2,clientX:120,clientY:80};
  emit(canvas,'pointerdown',touch);
  emit(canvas,'pointermove',{...touch,clientX:155});
  assert.ok(read().yaw>after.yaw);
  assert.equal(view.mouse,'free');
  emit(canvas,'lostpointercapture',touch);
  const finished=read();
  emit(canvas,'pointermove',{...touch,clientX:190});
  assert.deepEqual(read(),finished);
});
