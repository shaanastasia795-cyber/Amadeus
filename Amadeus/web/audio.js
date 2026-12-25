import {request} from './transport.js';

// A reply uses a single Web Audio source. Its audio clock also drives the captions and pose.
let ctx, analyser, current, animation, turn, token = 0, recordCtx, stream, node, micGen = 0;
const wave = document.querySelector('#wave');
const painter = wave.getContext('2d');
let envelope, demo;
export const busy = () => !!turn;
export const playing = () => !!current?.src;
export const presenting = () => !!current;
export const sampling = () => !!current?.sample;
export const replayId = () => turn?.replay ? turn.id : null;
export const preparing = id => turn?.id === id && turn.voiced && !current;
export const progress = () => !turn?.cues.length ? '正在准备语音' :
  '正在合成 '+turn.decoded+'/'+turn.cues.length;
export function unlock() {
  if (!ctx) {
    ctx = new AudioContext();
    analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.connect(ctx.destination);
  }
  if (ctx.state === 'suspended') ctx.resume();
}
function paint(ratio) {
  if (!envelope) return;
  const {width, height} = wave;
  painter.clearRect(0, 0, width, height);
  envelope.forEach((v,i) => {
    painter.fillStyle = i < ratio * envelope.length ? '#ff838b' : '#ccc1cb';
    const h = Math.max(4, v * height);
    painter.fillRect(i * 9, (height - h) / 2, 4, h);
  });
}
export async function prepare() {
  const file = await fetch('/assets/sample.wav');
  if (!file.ok) throw Error('项目中的试听文件不可用');
  demo = await new OfflineAudioContext(1,1,32000).decodeAudioData(await file.arrayBuffer());
  const pcm = demo.getChannelData(0), length = Math.floor(pcm.length / 67);
  envelope = Array.from({length:67}, (_,i) => {
    let sum = 0;
    for (const x of pcm.subarray(length*i,length*(i+1))) sum += x*x;
    return Math.sqrt(sum/length);
  });
  const peak = Math.max(.001, ...envelope);
  envelope = envelope.map(x => Math.sqrt(x/peak) * .92);
  paint(0);
  document.querySelector('#sample time').textContent = '0:' + String(Math.round(demo.duration)).padStart(2,'0');
}
function play(buffer, sample, ui, batch=null, offsets=[]) {
  const src = ctx.createBufferSource();
  src.buffer = buffer;
  src.connect(analyser);
  const bytes = new Float32Array(analyser.fftSize);
  return new Promise((resolve,reject) => {
    const ended = (natural=true) => {
      if (current?.src === src) {
        cancelAnimationFrame(animation);
        current = null;
        src.disconnect();
        if (sample) paint(0);
        ui.level(0);
        if (batch) ui.line(null,natural);
        ui.state();
      }
      resolve();
    };
    src.onended = () => ended();
    const start = ctx.currentTime;
    function frame() {
      if (current?.src !== src) return;
      const elapsed = ctx.currentTime - start;
      if (batch) {
        let i = batch.index;
        while (i+1 < offsets.length && elapsed >= offsets[i+1]) i++;
        if (i !== batch.index) {
          batch.index = i;
          const seconds = (offsets[i+1] ?? buffer.duration) - offsets[i];
          ui.line({...batch.cues[i],seconds,more:i+1<offsets.length});
        }
      }
      analyser.getFloatTimeDomainData(bytes);
      let sum = 0;
      for (const v of bytes) sum += v*v;
      ui.level(Math.min(1, Math.sqrt(sum / bytes.length) * 8));
      if (sample) paint(elapsed / buffer.duration);
      animation = requestAnimationFrame(frame);
    }
    try { src.start(); }
    catch (error) { src.disconnect();reject(error);return; }
    current = {src, sample, ended};
    frame();
    ui.state();
  });
}

function readCaption(cue, ui) {
  return new Promise(resolve => {
    const ended = (natural=true) => {
      clearTimeout(timer);
      if (current?.ended === ended) {
        current = null;
        ui.line(null,natural);
        ui.state();
      }
      resolve();
    };
    const duration = Math.min(6500, Math.max(1300, 480 + 145 * (cue.zh || cue.ja).length));
    const timer = setTimeout(ended, duration);
    current = {ended};
    ui.level(0);
    ui.line({...cue,seconds:duration/1000});
    ui.state();
  });
}

export function cut() {
  token++;
  turn?.controller.abort();
  turn = null;
  if (current) {
    const old = current;
    old.ended(false);
    old.src?.stop();
  }
}

export function mute() {
  if (!turn || !turn.voiced) return;
  const batch = turn;
  if (batch.replay) { cut();return; }
  if (!batch.final) {
    batch.controller.abort();
    batch.voiced = false;
    batch.ready = [];
    return;
  }
  const remaining = batch.cues.slice(batch.index+1);
  cut();
  if (remaining.length) enqueue(remaining,false,batch.ui);
}
export async function audition(ui) {
  unlock();
  cut();
  const id = token;
  if (!demo) await prepare();
  if (id === token) return play(demo, true, ui);
}

async function synthesize(cue, signal) {
  const r = await request('/api/voice', {
    method:'POST',
    signal, body:JSON.stringify({text:cue.ja, style:cue.style}),
  });
  if (!r.ok) throw Error((await r.json()).detail || '本句语音不可用');
  return ctx.decodeAudioData(await r.arrayBuffer());
}

// Decoding resamples the worker's mono WAVs to a common rate. Only shorten
// excess digital silence at internal joins. Preserve breaths and punctuation.
function boundary(pcm, fromEnd, rate) {
  const keep = Math.round(rate*.075);
  const limit = Math.min(Math.floor(pcm.length/3), Math.round(rate*.75));
  let i = 0;
  while (i < limit && Math.abs(pcm[fromEnd ? pcm.length-1-i : i]) < .00025) i++;
  return Math.max(0, i-keep);
}

export function joinSpeech(parts) {
  if (parts.length===1) return {buffer:parts[0], offsets:[0]};
  const rate = parts[0].sampleRate;
  const spans = parts.map((part,i) => {
    const pcm = part.getChannelData(0);
    const from = i ? boundary(pcm,false,rate) : 0;
    const end = i===parts.length-1 ? pcm.length : pcm.length-boundary(pcm,true,rate);
    return pcm.subarray(from,end);
  });
  const buffer = ctx.createBuffer(1,spans.reduce((size,s)=>size+s.length,0),rate);
  const output = buffer.getChannelData(0), offsets = [];
  let at = 0;
  for (const span of spans) {
    offsets.push(at/rate);
    output.set(span,at);
    at += span.length;
  }
  return {buffer, offsets};
}

// Keep recent decoded replies in this window only. The persistent transcript
// holds the per-line plan so an evicted or older reply can be spoken again.
const saved = new Map();
let savedBytes = 0;
function remember(id, track) {
  if (!id) return;
  const bytes = track.buffer.length * track.buffer.numberOfChannels * 4;
  if (bytes > 32*1024*1024) return;
  if (saved.has(id)) {
    savedBytes -= saved.get(id).bytes;
    saved.delete(id);
  }
  saved.set(id,{...track,bytes});
  savedBytes += bytes;
  while (saved.size>12 || savedBytes>32*1024*1024) {
    const oldest = saved.keys().next().value;
    savedBytes -= saved.get(oldest).bytes;
    saved.delete(oldest);
  }
}

function newTurn(ui, voiced, replay=false, id=null) {
  return {ui, voiced, replay, id, controller:new AbortController(), index:-1, final:false,
          ready:[], cues:[], decoded:0};
}

function stage(batch, cues) {
  const {signal} = batch.controller;
  for (const cue of cues) {
    if (!cue.ja) continue;
    batch.cues.push(cue);
    if (!batch.voiced) continue;
    // One request may be queued while the local GPU is working. Avoid timing
    // out a long reply by sending every request to the serial worker at once.
    const previous = batch.ready.at(-2);
    const ready = (async()=>{
      if (previous) await previous;
      if (signal.aborted || batch.failed) return null;
      try {
        const part = await synthesize(cue,signal);
        if (signal.aborted) return null;
        batch.decoded++;
        batch.ui.state();
        return part;
      } catch (error) {
        if (!signal.aborted) batch.failed = error;
        return null;
      }
    })();
    batch.ready.push(ready);
  }
}

async function present(batch, cached=null) {
  const {ui} = batch;
  batch.final = true;
  try {
    if (batch.voiced && batch.cues.length) {
      try {
        let track = cached;
        if (!track) {
          const buffers = await Promise.all(batch.ready);
          if (turn !== batch) return;
          if (batch.failed) throw batch.failed;
          track = {...joinSpeech(buffers), cues:batch.cues};
          batch.ready = [];
        }
        remember(batch.id,track);
        await play(track.buffer,false,ui,batch,track.offsets);
        return;
      } catch (error) {
        if (turn !== batch) return;
        ui.error(error.message || '语音不可用，本次仅显示字幕。');
        if (batch.replay) return;
      }
    }
    // A failed line must never leave a hole in an otherwise voiced reply.
    batch.voiced = false;
    for (const [i,cue] of batch.cues.entries()) {
      if (turn !== batch) return;
      batch.index = i;
      await readCaption(cue,ui);
    }
  } finally {
    if (turn === batch) {
      turn = null;
      ui.state();
    }
  }
}

// Streamed lines can begin synthesis immediately. A final frame (even with
// no extra cues) seals the list. No sound or pose starts before that barrier.
export function enqueue(cues, voiced, ui, {final=true,id=null}={}) {
  if (turn?.final) cut();
  const batch = turn ??= newTurn(ui,voiced);
  stage(batch,cues);
  if (final) {
    batch.id = id;
    void present(batch);
  }
  ui.state();
}

export async function replay(id, load, ui) {
  unlock();
  cut();
  const batch = turn = newTurn(ui,true,true,id);
  ui.state();
  try {
    const cached = saved.get(id);
    if (cached) batch.cues = cached.cues;
    else {
      const cues = await load(batch.controller.signal);
      if (turn !== batch) return;
      if (!cues.length) throw Error('这条回复没有可播放的日语。');
      stage(batch,cues);
    }
    void present(batch,cached);
  } catch (error) {
    if (turn !== batch) return;
    turn = null;
    ui.error(error.message || '读取语音失败。');
    ui.state();
  }
}

export async function micStart(send) {
  const id = ++micGen;
  const input = await navigator.mediaDevices.getUserMedia({audio:{
    channelCount:1, echoCancellation:true, noiseSuppression:true, autoGainControl:true
  }, video:false});
  if (id !== micGen) {
    input.getTracks().forEach(t=>t.stop());
    return false;
  }
  stream = input;
  recordCtx = new AudioContext({sampleRate:16000});
  await recordCtx.audioWorklet.addModule('/web/pcm.js');
  if (id !== micGen) return false;
  await recordCtx.resume();
  if (id !== micGen) return false;
  node = new AudioWorkletNode(recordCtx, 'recorder');
  node.port.onmessage = e => { if (micGen === id) send(e.data); };
  recordCtx.createMediaStreamSource(input).connect(node);
  node.connect(recordCtx.destination);
  return true;
}
export function micStop() {
  micGen++;
  stream?.getTracks().forEach(t => t.stop());
  node?.disconnect();
  recordCtx?.close();
  stream = recordCtx = node = null;
}
