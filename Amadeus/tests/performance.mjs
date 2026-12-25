// node --experimental-default-type=module --test tests/performance.mjs
// No audio device. Deterministic control of fetch completion and Web Audio end events.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const tick = () => new Promise(r => setImmediate(r));
globalThis.document = {querySelector:()=>({getContext:()=>({})})};
let draw, clock;
globalThis.requestAnimationFrame = fn=>{draw=fn;return 1;};
globalThis.cancelAnimationFrame = ()=>{};
const requests=[], started=[], sources=[], lines=[], errors=[], times=[];
globalThis.fetch=(_url,opts)=>new Promise(resolve=>requests.push({
  payload: JSON.parse(opts.body), signal: opts.signal,
  complete:(id)=>resolve({ok:true,arrayBuffer:async()=>id}),
  fail:()=>resolve({ok:false,json:async()=>({detail:'offline'})}),
}));
// Mock sample slots represent 1 s of content each. No audio device or synthesizer.
function buffer(length){
  const data=new Float32Array(length).fill(1);
  return {length,numberOfChannels:1,sampleRate:1000,duration:length/1000,getChannelData:()=>data};
}
globalThis.AudioContext=class {
  constructor(){clock=this;this.currentTime=0;}
  createAnalyser() {return {connect(){},getFloatTimeDomainData(){}};}
  async decodeAudioData(id) { return buffer(1000*id); }
  createBuffer(_,length){return buffer(length);}
  createBufferSource() {return {connect(){},disconnect(){},stop(){this.stopped=true;},
    start(){started.push(this.buffer.duration);sources.push(this);}};}
};
const audio=await import('../web/audio.js');
const ui={state(){},level(){},error(e){errors.push(e);},line(cue){if(cue){lines.push(cue.face);times.push(cue.seconds);}}};
const a={zh:'别胡闹了！',ja:'ふざけるな！',style:'angry',face:'angry',strength:.9,pose:'crossed',emotion:'angry',linger:3};
const b={zh:'没事就好。',ja:'無事でよかった。',style:'soft',face:'soft',strength:.6,pose:'open',emotion:'concerned',linger:3};
audio.unlock();
test.beforeEach(()=>{audio.cut();clock.currentTime=0;for(const list of [requests,started,sources,lines,errors,times])list.length=0;});
test.afterEach(()=>audio.cut());
test('prepares during streaming but does not play before done and every decode',async()=>{
  audio.enqueue([a],true,ui,{final:false});
  await tick();requests[0].complete(1);await tick();
  assert.deepEqual([started,lines],[[],[]]);
  audio.enqueue([b],true,ui,{id:90});
  await tick();
  assert.deepEqual(requests.map(r=>r.payload),[{text:a.ja,style:'angry'},{text:b.ja,style:'soft'}]);
  assert.deepEqual([started,lines],[[],[]]);
  requests[1].complete(2);await tick();
  assert.deepEqual([started,lines],[[3],['angry']]);
  clock.currentTime=.99;draw();assert.deepEqual(lines,['angry']);
  clock.currentTime=1.01;draw();assert.deepEqual(lines,['angry','soft']);
  assert.deepEqual(times,[1,2]);
  sources[0].onended();await tick();
  assert.ok(!audio.busy()&&!audio.presenting());
  await audio.replay(90,()=>assert.fail('cache miss'),ui);await tick();
  assert.equal(sources[0].buffer,sources[1].buffer);
  assert.deepEqual(started,[3,3]);
  assert.equal(requests.length,2);
  assert.equal(audio.replayId(),90);
  sources[1].onended();await tick();
  assert.equal(audio.replayId(),null);
});
test('out of order decodes wait for the final event, even when it has no tail',async()=>{
  audio.enqueue([a,b],true,ui,{final:false});
  await tick();
  requests[1].complete(2);requests[0].complete(1);await tick();
  assert.deepEqual(started,[]);
  audio.enqueue([],true,ui,{id:91});await tick();
  assert.deepEqual([started,lines],[[3],['angry']]);
});
test('join shortens padding at internal joins only and preserves the spoken samples',()=>{
  const one=buffer(1000),two=buffer(1000);
  one.getChannelData(0).fill(0,0,100).fill(0,800);
  two.getChannelData(0).fill(0,0,120).fill(0,800);
  const joined=audio.joinSpeech([one,two]);
  assert.deepEqual(joined.offsets,[0,.875]);
  assert.equal(joined.buffer.length,1830);
  const pcm=joined.buffer.getChannelData(0);
  assert.equal(pcm.indexOf(1),100);
  assert.equal(pcm.lastIndexOf(1),1629);
  assert.equal(pcm.filter(x=>x===1).length,1380);
});
test('cold replay is cancellable during record lookup and during synthesis',async()=>{
  let release;
  const waiting=audio.replay(92,()=>new Promise(resolve=>release=resolve),ui);
  await tick();audio.cut();release([a]);await waiting;await tick();
  assert.deepEqual(requests,[]);
  audio.replay(92,async()=>[b],ui);await tick();
  assert.equal(requests.length,1);
  audio.cut();assert.ok(requests[0].signal.aborted);
  requests[0].complete(1);await tick();assert.deepEqual(started,[]);
});
test('cut rejects late speech and stale playback callbacks',async()=>{
  audio.enqueue([a],true,ui);await tick();requests[0].complete(1);await tick();
  const frame=draw;
  audio.cut();assert.ok(sources[0].stopped);
  audio.enqueue([b],false,ui);await tick();
  sources[0].onended();frame();await tick();
  assert.deepEqual(started,[1]);
  assert.deepEqual(lines,['angry','soft']);
  assert.ok(audio.presenting()&&!audio.playing());
  audio.cut();assert.ok(!audio.busy()&&!audio.presenting());
});
test('switching voice off preserves unplayed captions without restarting spoken lines',async()=>{
  audio.enqueue([a,b],true,ui);await tick();
  requests[0].complete(1);requests[1].complete(2);await tick();
  audio.mute();await tick();
  assert.deepEqual(started,[3]);assert.deepEqual(lines,['angry','soft']);
  assert.ok(!audio.playing() && audio.presenting());
});
test('failed synthesis keeps the whole turn silent and never plays partial audio',async()=>{
  audio.enqueue([a,b],true,ui);await tick();requests[0].complete(1);requests[1].fail();await tick();
  assert.equal(errors.length,1);
  assert.deepEqual(lines,['angry']);
  assert.ok(audio.presenting()&&!audio.playing());assert.deepEqual(started,[]);
});
test('cut or mute before final invalidates buffered synthesis',async()=>{
  audio.enqueue([a],true,ui,{final:false});await tick();audio.mute();
  assert.ok(requests[0].signal.aborted);
  requests[0].complete(1);audio.enqueue([b],false,ui,{id:93});await tick();
  assert.deepEqual([started,lines],[[],['angry']]);
  audio.cut();audio.enqueue([a],true,ui,{final:false});await tick();audio.cut();
  requests[1].complete(1);await tick();assert.deepEqual(started,[]);
});
test('natural pose routes finish, obsolete requests are skipped and gestures settle',async()=>{
  const {makePerformance}=await import('../web/avatar.js');
  const {motionNames}=await import('../web/transitions.js');
  const moves=[], display={player:'motion'}, anchors=Object.fromEntries([...'ABCDE'].map(l=>[l,{}]));
  const transitions={anchors,display,start(code){moves.push(code);},step(){return null;},finish(id){display.pose=id;}};
  const motions=Object.fromEntries(Object.values(motionNames).map(n=>[n,{duration:1.25,curves:[]}]));
  const reduce={matches:false};
  globalThis.matchMedia=()=>reduce;
  const actor=makePerformance(motions,transitions,{set(){},apply(){}});
  function advance(seconds){for(let i=0;i<Math.ceil(60*seconds);i++)actor.frame(1/60);}
  actor.setState('speaking');actor.setCue({...a,pose:'tie'});advance(.24);
  assert.deepEqual(moves,['CD']);
  actor.setCue({...a,pose:'sigh'});advance(.2);
  actor.setCue(b);advance(3.2);
  assert.deepEqual(moves,['CD','DA']);
  actor.setCue({...a,pose:'sigh'});advance(1.8);assert.equal(display.pose,'E');
  actor.setCue(null,true);actor.setState('idle');advance(8);
  assert.notEqual(display.pose,'E');
  assert.equal(actor.gesture('hip'),true);advance(10);assert.equal(display.pose,'B');
  reduce.matches=true;actor.setState('reading');actor.setCue(a);advance(9);
  assert.equal(display.pose,'B');
});
test('adapt gesture duration to short lines and skip fleeting intermediate poses',async()=>{
  const {makePerformance}=await import('../web/avatar.js');
  const {motionNames}=await import('../web/transitions.js');
  const moves=[], display={player:'motion'}, anchors=Object.fromEntries([...'ABCDE'].map(l=>[l,{}]));
  const transitions={anchors,display,start(code,seconds){moves.push([code,seconds]);},step(){return null;},finish(id){display.pose=id;}};
  const motions=Object.fromEntries(Object.values(motionNames).map(n=>[n,{duration:1.25,curves:[]}]));
  globalThis.matchMedia=()=>({matches:false});
  const actor=makePerformance(motions,transitions,{set(){},apply(){}});
  actor.setState('speaking');
  actor.setCue({...a,pose:'sigh',seconds:.32,more:true});
  for(let i=0;i<18;i++)actor.frame(1/60);
  assert.equal(moves.length,0);
  actor.setCue({...b,seconds:1.1,more:true});
  for(let i=0;i<64;i++)actor.frame(1/60);
  assert.equal(display.pose,'A');
  assert.ok(moves[0][1]>=.8 && moves[0][1]<1.05);
  actor.setCue({...a,seconds:3});
  for(let i=0;i<125;i++)actor.frame(1/60);
  assert.deepEqual(moves[1],['AC',1.25]);
});
test('portrait blending preserves lips and blinks, clears incompatible expressions and releases',async()=>{
  const mod=await import('../web/avatar.js');
  assert.equal(typeof mod.createFace,'function');
  const base=new URL('../../Kurisu_R16_1/Model/Standing/',import.meta.url);
  const read=path=>JSON.parse(fs.readFileSync(new URL(path,base),'utf8'));
  const list=read('Standing.model3.json').FileReferences.Expressions;
  const actor=mod.createFace(Object.fromEntries(list.filter(x=>x.Name.startsWith('Portrait')).map(x=>[x.Name,read(x.File).Parameters])));
  const frame=()=>{const p={MouthOpenY:.41,EyeLOpen:0,EyeROpen:1};actor.apply(p,1/60);return p;};
  actor.set({face:'smile',strength:.9});
  let pose;
  for(let i=0;i<60;i++)pose=frame();
  assert.ok(pose.MouthForm>.65&&pose.EyeLSmile>.5);
  actor.set(a);
  pose=frame();
  assert.ok(pose.MouthForm<=0 && pose.EyeLSmile<.25 && !pose.ArtSmile && !pose.ArtStarEyes);
  for(let i=0;i<500;i++)pose=frame();
  assert.ok(pose.MouthForm<-.55&&pose.BrowLForm<-.55);
  assert.equal(pose.MouthOpenY,.41);
  assert.equal(pose.EyeLOpen,0);
  actor.set({face:'tears',strength:.82});
  for(let i=0;i<30;i++)pose=frame();
  assert.ok(pose.ArtTears>.45);
  actor.set(b);pose=frame();
  assert.ok(!pose.ArtTears);
  actor.set(a);
  for(let i=0;i<45;i++)pose=frame();
  actor.set(null,true);
  for(let i=0;i<42;i++)pose=frame();
  assert.ok(pose.MouthForm<-.09 && pose.MouthForm>-.65);
  for(let i=0;i<210;i++)pose=frame();
  assert.ok(Math.abs(pose.MouthForm)<.001);
  actor.set(a);
  for(let i=0;i<45;i++)pose=frame();
  actor.set(null);
  for(let i=0;i<90;i++)pose=frame();
  assert.ok(Math.abs(pose.MouthForm)<.001 && Math.abs(pose.BrowLForm)<.001);
});
test('all drawn accents are reachable and temporary, silent surprise has a mouth',async()=>{
  const {createFace}=await import('../web/avatar.js');
  const base=new URL('../../Kurisu_R16_1/Model/Standing/',import.meta.url);
  const read=path=>JSON.parse(fs.readFileSync(new URL(path,base),'utf8'));
  const list=read('Standing.model3.json').FileReferences.Expressions;
  const actor=createFace(Object.fromEntries(list.filter(x=>x.Name.startsWith('Portrait')).map(x=>[x.Name,read(x.File).Parameters])));
  function advance(n,reading=false,reduced=false) {
    let pose;
    for(let i=0;i<n;i++){
      pose={EyeLOpen:1, EyeROpen:1, MouthOpenY:.39, JawOpen:.16};
      actor.apply(pose,1/60,reading,reduced);
    }
    return pose;
  }
  for(const [face,param] of Object.entries({stars:'StarEyes',wink:'Wink',sweat:'Sweat',blush:'Blush',
    doubt:'Doubt',smile:'Smile',tears:'Tears',angry:'Angry',startle:'Startle'})) {
    actor.set({face,strength:.94});
    const peak=advance(18);
    assert.ok(peak['Art'+param]>.4,face);
    if (face==='stars'||face==='wink')assert.ok(peak['Art'+param]>.68);
    assert.equal(peak.MouthOpenY,.39);
    assert.equal(peak.JawOpen,.16);
    assert.ok(advance(200)['Art'+param]<.01,face);
  }
  actor.set({face:'startle',strength:.94});
  const surprise=advance(16,true);
  assert.ok(surprise.MouthOpenY>.5 && surprise.JawOpen>.45);
  actor.set({face:'wink',strength:.94});
  assert.equal(advance(17,false,true).ArtWink,0);
  actor.set({face:'stars',strength:.94});
  assert.ok(advance(19).ArtStarEyes>.68);
  actor.set(null);
  assert.equal(advance(1).ArtStarEyes,0);
});
