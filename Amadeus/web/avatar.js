// R16.1 drives the five rest poses and the live face between transitions.
import {ease, letters, loadTransitions, motionNames} from './transitions.js';
const ROOT = '/assets/standing/';
const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
const approach = (v, goal, dt, rate) => v + (goal - v) * (1 - Math.exp(-dt * rate));
// Portraits supply live geometry. The matching hand-drawn layers are brief
// accents, so that gaze, blinking and lip sync remain independently animated.
const accents = {
  // parameter, peak time, release start, end, peak opacity
  smile:   ['ArtSmile',    .18,.42,.83,.68],
  blush:   ['ArtBlush',    .28,.94,1.93,.86],
  doubt:   ['ArtDoubt',    .16,.42,.96,.58],
  angry:   ['ArtAngry',    .12,.59,1.21,.76],
  startle: ['ArtStartle',  .09,.36,.76,.89],
  wink:    ['ArtWink',     .14,.38,.63,1],
  stars:   ['ArtStarEyes', .19,.71,1.16,1],
  sweat:   ['ArtSweat',    .22,.81,1.45,1],
};
async function readPortraits(files) {
  const list = files.filter(x => x.Name.startsWith('Portrait'));
  return Object.fromEntries(await Promise.all(list.map(async ({Name, File}) => {
    const {Parameters} = await (await asset(File)).json();
    return [Name, Parameters];
  })));
}

export function createFace(portraits) {
  const targets = {};
  for (const [name, params] of Object.entries(portraits)) {
    const values = {};
    for (const {Id, Value} of params) {
      values[Id.slice(5)] = Value;
    }
    targets[name.slice(8).toLowerCase()] = values;
  }
  const rest = targets.neutral;
  targets.soft = {...rest, EyeLOpen:.88, EyeROpen:.89, EyeFocus:-.32,
    BrowLY:.16, BrowRY:.12, BrowLForm:.27, BrowRForm:.30, CheekWarmth:.12};
  targets.sad = {...rest, BrowLY:.18, BrowRY:.14, BrowLForm:.85, BrowRForm:.88,
    EyeLOpen:.73, EyeROpen:.72, EyeFocus:-.53, MouthForm:-.66, MouthWidth:-.18};
  targets.tears = targets.sad;
  targets.wink = targets.smile;
  targets.stars = {...targets.smile, EyeLOpen:1.09, EyeROpen:1.09, EyeLSmile:0,
    EyeRSmile:0, EyeFocus:.77, BrowLY:.62, BrowRY:.56, MouthOpenY:.34};
  targets.sweat = {...targets.doubt, EyeLOpen:.82, EyeROpen:.77, BrowRForm:.35};
  const current = {...rest};
  let name = 'neutral', amount = 0, elapsed = 0, tears = 0;
  let linger = 0, release = null;
  let repeated = false;
  return {
    set(cue, natural=false) {
      if (!cue && natural && linger>0) {
        // Keep a trace of the last look, without holding a tear or a startle.
        if (name==='tears') name='sad';
        release = 0;
        return;
      }
      release = null;
      linger = Number.isFinite(cue?.linger) ? clamp(cue.linger,0,6) : 0;
      repeated = !!cue && cue.face===name && elapsed<1.6;
      name = cue && Object.hasOwn(targets, cue.face) ? cue.face : 'neutral';
      amount = Number.isFinite(cue?.strength) ? clamp(cue.strength) : 0;
      elapsed = 0;
      if (!cue) return;
      if (name !== 'tears') tears = 0;
      // Cross incompatible expressions via neutral, never carry a grin onto
      // the first syllable of a rebuke, even when there is no gap.
      if (targets[name].MouthForm <= 0 && current.MouthForm > 0) {
        current.MouthForm = current.EyeLSmile = current.EyeRSmile = 0;
      } else if (targets[name].MouthForm > 0 && current.MouthForm < 0) {
        current.MouthForm = current.BrowLForm = current.BrowRForm = 0;
      }
    },
    apply(pose, dt, reading=false, reduced=false) {
      elapsed += dt;
      let carry = 1;
      if (release!==null) {
        release += dt;
        carry = (.38 + .62*Math.exp(-release*5)) * (1-ease(release/linger));
        if (release>=linger) {
          release=null;
          name='neutral';
          amount=linger=0;
        }
      }
      const target = targets[name];
      // A startled look peaks early. Quiet, sustained expressions last as
      // long as this line plays, even on a long or slowly delivered sentence.
      const scale = amount * carry * (name==='startle' ? .26+.74*clamp((1.45-elapsed)/.82) : 1);
      for (const key in rest) {
        const goal = rest[key] + ((target[key] ?? rest[key]) - rest[key]) * scale;
        const speed = name==='neutral' ? 8 : key==='CheekWarmth' ? 6 : key.startsWith('Brow') ? 17 : 13;
        current[key] = approach(current[key],goal,dt,speed);
        if (key==='MouthOpenY' || key==='JawOpen') {
          // Captions have no audio envelope. Use the drawn mouth briefly,
          // without an artificial talking loop or overwriting spoken vowels.
          if (reading) pose[key]=current[key]*(.24+.76*(1-ease((elapsed-.27)/.68)));
          continue;
        }
        if (key==='EyeLOpen' || key==='EyeROpen') pose[key] *= current[key];
        else pose[key] = current[key];
      }
      tears = approach(tears,name==='tears' && elapsed<2.2 ? amount : 0,dt,8);
      pose.ArtTears = tears;
      for (const [param] of Object.values(accents)) pose[param]=0;
      const accent=accents[name];
      if (accent && !repeated && !reduced && release===null) {
        const [param,attack,hold,end,peak]=accent;
        const pulse=ease(elapsed/attack)*(1-ease((elapsed-hold)/(end-hold)));
        pose[param]=pulse*peak*amount;
      }
    },
  };
}
let coreReady;
function loadCore() {
  if (window.Live2DCubismCore) return Promise.resolve(window.Live2DCubismCore);
  return coreReady ??= new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = '/assets/preview/live2dcubismcore.min.js';
    script.onload = () => resolve(window.Live2DCubismCore);
    script.onerror = () => {
      coreReady = null;
      reject(new Error('无法加载本地 Cubism Core'));
    };
    document.head.append(script);
  });
}

async function asset(path) {
  const res = await fetch(ROOT + path + '?v=16.1');
  if (!res.ok) throw new Error('无法读取立绘文件 ' + path);
  return res;
}

// R16.1 exports linear keys. The curves are also the no-video fallback.
async function readMotions(files) {
  const names = Object.values(motionNames);
  return Object.fromEntries(await Promise.all(names.map(async name => {
    const { Meta, Curves } = await (await asset(files[name][0].File)).json();
    const curves = Curves.map(({ Id, Segments }) => [
      Id.slice(5), Float32Array.from(Segments.filter((_, i) => i % 3 === 1)),
    ]);
    return [name, { curves, fps: Meta.Fps, duration: Meta.Duration }];
  })));
}

function sample({ curves, fps }, elapsed) {
  const pose = {};
  const f = fps * elapsed;
  const i = Math.floor(f);
  for (const [key, data] of curves) {
    const a = data[i] ?? data.at(-1);
    pose[key] = a + ((data[i + 1] ?? a) - a) * (f - i);
  }
  return pose;
}

export function makePerformance(motions, transitions, face) {
  const {anchors, display} = transitions;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');
  let state = 'idle', emotion = 'neutral', level = 0, mouth = 0;
  let t = 0, stateAt = 0, nextBlink = 2.4, glanceUntil = 0;
  let arm = 'crossed', to = arm, moving = null, progress = 0, settledAt = -1;
  let requested = null, align = 0;
  let intent = null, poseAt = 0, returnAt = Infinity, linger = 0;
  let lineDuration = 0, motionDuration = 1.25;
  let base = anchors.C;
  let eyeX = 0, eyeY = 0, turn = 0, pitch = 0, tilt = 0, sway = 0, swing = 0;
  let pointer = { x: 0, y: 0, at: -10 };
  return {
    setState(value) {
      if (state === value) return;
      state = value;
      stateAt = t;
      if (state !== 'idle') requested = null;
      if (state !== 'speaking') level = 0;
    },
    setCue(cue, natural=false) {
      emotion = cue?.emotion ?? 'neutral';
      face.set(cue,natural);
      display.face = cue?.face ?? 'neutral';
      if (cue) {
        requested=null;
        lineDuration=Number.isFinite(cue.seconds) ? cue.seconds : 0;
        const brief=cue.more && lineDuration>0 && lineDuration<.75;
        const next=!brief && Object.hasOwn(letters,cue.pose) ? cue.pose : null;
        if (intent!==next) poseAt=t;
        intent=next;
        linger=clamp(cue.linger||0,0,6);
        returnAt=Infinity;
      } else {
        intent=null;
        returnAt=t+(natural ? Math.max(1.8,linger) : .25);
      }
    },
    setMouth(value) { level = Number.isFinite(value) ? clamp(value) : 0; },
    look(x, y) { pointer = { x: clamp(x, -1, 1), y: clamp(y, -1, 1), at: t }; },
    gesture(name) {
      if (state !== 'idle' || !Object.hasOwn(letters, name)) return false;
      requested = name;
      return true;
    },
    frame(dt) {
      t += dt;
      const listening = state === 'listening', thinking = state === 'thinking';
      const speaking = state === 'speaking', age = t - stateAt;
      const mood = emotion;
      // The playing sentence is the only automatic pose request. Ignore
      // superseded lines during a 1.25 s route, and release hand contact
      // even if a single long sentence lasts much longer than the gesture.
      let target=arm;
      if (requested) target=requested;
      else if (speaking || state==='reading') {
        if (intent==='tie' || intent==='sigh') target=t-poseAt<3.8 ? intent : 'crossed';
        else if (intent) target=intent;
        else if (arm==='sigh' || arm==='tie') target='crossed';
      } else if (listening && age>.55) target='open';
      else if (thinking && age>1.25) target='crossed';
      else if (state==='idle' && t>returnAt) target='crossed';
      const acting=(state==='reading'||speaking) && intent;
      const ready = requested || (!reduce.matches && t - settledAt > (acting ? .14 : .36));
      // One in-flight route, one latest intent. Never cut to an unrelated
      // first frame when a new pose is selected during a transition.
      if (!moving && arm !== target && ready) {
        to = target;
        const code = letters[arm] + letters[to];
        moving = motions[motionNames[code]];
        progress = 0;
        // Speed up only the motion, never the audio. Lock the chosen tempo for
        // the entire route, even if the next line changes intent mid-gesture.
        motionDuration = acting && lineDuration ? clamp(lineDuration*.76,.83,1.25) : 1.25;
        transitions.start(code,motionDuration);
      }
      if (moving) {
        const film = transitions.step(dt);
        if (film && film.progress != null) {
          progress = film.progress;
          base = anchors[letters[progress < .5 ? arm : to]];
        } else {
          if (film) progress = film.fallback;
          progress = Math.min(1,progress + dt / motionDuration);
          base = sample(moving, moving.duration * progress);
          // The older curves have a slightly different hip and wrist endpoint.
          const end = anchors[letters[progress<.5 ? arm : to]];
          const blend = ease(Math.min(progress,1-progress)/.15);
          for (const key in base) {
            if (key in end) base[key] = end[key]+(base[key]-end[key])*blend;
          }
        }
        if (progress>=1) {
          settledAt=t;
          arm=to;
          moving=null;
          base=anchors[letters[arm]];
          transitions.finish(letters[arm]);
        }
      }
      const filming = display.player==='video' || display.player==='loading';
      align = clamp(align + (filming ? dt/.095 : -dt/.23));
      const pose = { ...base };
      const life = reduce.matches ? 0 : 1;
      const phase = t * 1.69;
      const breath = Math.sin(phase);
      pose.Breath = .43 + .37 * life * breath;
      pose.BodyAngleX += life * .46 * Math.sin(phase * .47);
      pose.BodyAngleZ += life * .41 * Math.sin(phase * .63);

      // An eye movement leads a head turn. Sustained thinking and shyness have
      // different directions. After pointer inactivity return to eye contact.
      const focus = clamp(3.4 - (t - pointer.at)) * (listening ? .45 : 1);
      const dx = thinking ? .52 : mood === 'shy' ? -.49 : pointer.x * focus * .74;
      const dy = thinking ? .34 : mood === 'shy' ? -.36 : mood === 'sad' ? -.48 : pointer.y * focus * .63;
      eyeX = approach(eyeX, life * (dx + .042 * Math.sin(t * 1.81)), dt, 18);
      eyeY = approach(eyeY, life * dy, dt, 17);
      const previous = turn;
      turn = approach(turn, 17 * eyeX, dt, 5.5);
      pitch = approach(pitch, 14 * eyeY + (listening ? 2 : 0), dt, 5.8);
      tilt = approach(tilt, thinking || mood === 'curious' ? -10 : listening ? 6 : 0, dt, 4);
      const nod = listening ? -5 * Math.sin(Math.PI * clamp((age - .35) / .54)) ** 2
        : speaking ? 1.35 * Math.sin(4.52 * age) : 0;
      pose.EyeBallX = eyeX;
      pose.EyeBallY = eyeY;
      pose.AngleX = life * (turn + 1.3 * breath);
      pose.AngleY = life * (pitch + 1.1 * breath + nod);
      pose.AngleZ = life * (tilt + 1.9 * Math.sin(phase * .6));
      // A damped spring gives the hair some lag after the head changes direction.
      swing += ((-sway - .014 * turn) * 32 - 8 * swing) * dt - .22 * (turn - previous);
      sway = clamp(sway + swing * dt, -1, 1);
      pose.SwayFringe += sway + .09 * life * breath;
      pose.SwayR += .68 * sway;
      pose.SwayL += .73 * sway;
      pose.WispL += .15 * life * Math.sin(phase - .25);
      pose.WispR += .15 * life * Math.sin(phase + .38);

      if (t >= nextBlink) {
        glanceUntil = t + .21;
        nextBlink = t + 2.9 + 3 * Math.random();
      }
      const blink = clamp((glanceUntil - t) / .21);
      pose.EyeLOpen = pose.EyeROpen = 1 - (reduce.matches ? 0 : Math.min(1, blink * 1.9, (1 - blink) * 2.7));
      face.apply(pose,dt,state==='reading',reduce.matches);
      mouth = approach(mouth, level, dt, level > mouth ? 38 : 24);
      if (state!=='reading') {
        pose.MouthOpenY = mouth;
        pose.JawOpen = mouth * .48;
      }
      // Keep fingers on the forehead. Settle into the filmed camera pose
      // before changing layers; preserve lip sync even during a spoken reply.
      const contact = arm==='sigh' ? .78 : 0;
      const lock = Math.max(contact, ease(align));
      if (lock) {
        for (const key of ['AngleX','AngleY','AngleZ','Breath','BodyAngleX','BodyAngleZ',
          'SwayFringe','SwayL','SwayR','WispL','WispR']) {
          const rest = base[key] ?? 0;
          pose[key] += (rest-pose[key])*lock;
        }
      }
      return pose;
    },
  };
}

function shader(gl, program, type, source) {
  const stage = gl.createShader(type);
  gl.shaderSource(stage, source);
  gl.compileShader(stage);
  if (!gl.getShaderParameter(stage, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(stage));
  gl.attachShader(program, stage);
  gl.deleteShader(stage);
}

async function renderer(gl, model, files, texture) {
  const { canvas } = gl;
  const p = model.parameters, d = model.drawables;
  const keys = p.ids.map(name => name.slice(5));
  const textures = [], buffers = [];
  const program = gl.createProgram();
  function dispose() {
    for (const texture of textures) gl.deleteTexture(texture);
    for (const buffer of buffers) gl.deleteBuffer(buffer);
    gl.deleteProgram(program);
  }
  try {
    shader(gl, program, gl.VERTEX_SHADER, `
      attribute vec2 pos, uv;
      uniform vec2 scale, offset;
      varying vec2 texCoord;
      void main() { texCoord = uv; gl_Position = vec4(pos * scale + offset, 0., 1.); }
    `);
    shader(gl, program, gl.FRAGMENT_SHADER, `
      precision highp float;
      varying vec2 texCoord;
      uniform sampler2D atlas;
      uniform float opacity;
      uniform bool mask;
      void main() {
        vec4 c = texture2D(atlas, texCoord);
        if (mask && c.a < .12) discard;
        gl_FragColor = c * opacity;
      }
    `);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    // Premultiply before making the mip levels, including antialiased hair edges.
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    for (const file of files) {
      const image = new Image();
      image.src = ROOT + file + '?v=16.1';
      await image.decode();
      const tex = gl.createTexture();
      textures.push(tex);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.generateMipmap(gl.TEXTURE_2D);
    }
    if (gl.getError() !== gl.NO_ERROR) throw new Error('显卡无法载入立绘纹理');

    const pos = gl.getAttribLocation(program, 'pos'), uv = gl.getAttribLocation(program, 'uv');
    const uniform = name => gl.getUniformLocation(program, name);
    const scale = uniform('scale'), offset = uniform('offset');
    const opacity = uniform('opacity'), mask = uniform('mask');
    gl.enableVertexAttribArray(pos);
    gl.enableVertexAttribArray(uv);
    function buffer(target, data) {
      const b = gl.createBuffer();
      buffers.push(b);
      gl.bindBuffer(target, b);
      gl.bufferData(target, data, gl.STATIC_DRAW);
      return b;
    }
    const order = Array.from({ length: d.count }, (_, i) => i);
    const uvs = order.map(i => buffer(gl.ARRAY_BUFFER, d.vertexUvs[i]));
    const indices = order.map(i => buffer(gl.ELEMENT_ARRAY_BUFFER, d.indices[i]));
    const vertices = gl.createBuffer();
    buffers.push(vertices);
    function mesh(i, stencil) {
      gl.bindTexture(gl.TEXTURE_2D, textures[d.textureIndices[i]]);
      gl.uniform1f(opacity, d.opacities[i]);
      gl.uniform1i(mask, +stencil);
      gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
      gl.bufferData(gl.ARRAY_BUFFER, d.vertexPositions[i], gl.STREAM_DRAW);
      gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, uvs[i]);
      gl.vertexAttribPointer(uv, 2, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indices[i]);
      gl.drawElements(gl.TRIANGLES, d.indices[i].length, gl.UNSIGNED_SHORT, 0);
    }

    function draw(pose) {
      const ratio = Math.min(globalThis.devicePixelRatio || 1, 2);
      const w = texture ? 1024 : Math.round(canvas.clientWidth * ratio);
      const h = texture ? 2048 : Math.round(canvas.clientHeight * ratio);
      if (!w || !h) return false;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      gl.viewport(0, 0, w, h);
      for (let i = 0; i < keys.length; i++) {
        p.values[i] = clamp(pose[keys[i]] ?? p.defaultValues[i], p.minimumValues[i], p.maximumValues[i]);
      }
      model.update();
      gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
      // The scene uses x=128..704, y=0..1152 of the 832 × 1152 artwork.
      // Its center is (416, 576), with 500 artwork pixels per Cubism unit.
      const span = texture ? 1152 : Math.max(461, Math.min(665, 300 * h / w));
      gl.uniform2f(scale, 1000 * h / (w * span), 1000 / span);
      gl.uniform2f(offset, 0, 1 - 2 * 576 / span);
      order.sort((a, b) => d.renderOrders[a] - d.renderOrders[b]);
      for (const i of order) {
        if (d.opacities[i] < .001) continue;
        if (d.maskCounts[i]) {
          gl.enable(gl.STENCIL_TEST);
          gl.clear(gl.STENCIL_BUFFER_BIT);
          gl.colorMask(false, false, false, false);
          gl.stencilFunc(gl.ALWAYS, 1, 255);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
          for (const id of d.masks[i]) mesh(id, true);
          gl.colorMask(true, true, true, true);
          gl.stencilFunc(gl.EQUAL, 1, 255);
          gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        }
        mesh(i, false);
        if (d.maskCounts[i]) gl.disable(gl.STENCIL_TEST);
      }
      return true;
    }
    return { draw, dispose };
  } catch (error) {
    dispose();
    throw error;
  }
}

export async function createAvatar(canvas, { texture = false } = {}) {
  if (texture) {
    canvas.width = 1024;
    canvas.height = 2048;
  }
  const gl = canvas.getContext('webgl', {
    alpha: true, premultipliedAlpha: true, stencil: true, antialias: true,
    preserveDrawingBuffer: texture,
  });
  if (!gl || !gl.getContextAttributes()?.stencil) throw new Error('请启用 WebGL 硬件加速');
  const { FileReferences: files } = await (await asset('Standing.model3.json')).json();
  const [core, bytes, motions, transitions, portraits] = await Promise.all([
    loadCore(), asset(files.Moc).then(response => response.arrayBuffer()), readMotions(files.Motions), loadTransitions(texture),
    readPortraits(files.Expressions),
  ]);
  const moc = core.Moc.fromArrayBuffer(bytes);
  if (!moc) throw new Error('无法解码 Standing.moc3');
  const model = core.Model.fromMoc(moc);
  const actor = makePerformance(motions, transitions, createFace(portraits));
  const events = new AbortController();
  let screen, raf, last = null, lastDraw = -Infinity;
  // In texture mode the scene calls draw() just before uploading its canvas.
  function draw(now = performance.now()) {
    if (!screen || events.signal.aborted || gl.isContextLost()) return false;
    const dt = last == null ? 1 / 60 : clamp((now - last) / 1000, 0, .09);
    if (dt < .015 && !transitions.display.transition) return false;
    last = now;
    const pose = actor.frame(dt);
    // The movie gets every animation tick. In its opaque middle section
    // only the eyes, lips and legs need the heavier Cubism atlas upload.
    if (transitions.display.mix===1 && now-lastDraw<14) return false;
    lastDraw=now;
    return screen.draw(pose);
  }
  function tick(now) {
    draw(now);
    raf = requestAnimationFrame(tick);
  }
  function destroy() {
    if (events.signal.aborted) return;
    events.abort();
    cancelAnimationFrame(raf);
    transitions.dispose();
    screen?.dispose();
    model?.release();
    moc._release();
  }
  try {
    if (!model) throw new Error('无法初始化 Standing 模型');
    screen = await renderer(gl, model, files.Textures, texture);
    const options = { signal: events.signal };
    canvas.addEventListener('webglcontextlost', e => {
      e.preventDefault();
      cancelAnimationFrame(raf);
      screen = null;
      last = null;
    }, options);
    canvas.addEventListener('webglcontextrestored', async () => {
      screen = await renderer(gl, model, files.Textures, texture);
      if (events.signal.aborted) screen.dispose();
      else if (!texture) tick(performance.now());
    }, options);
    const controls = { setState: actor.setState, setCue: actor.setCue, setMouth: actor.setMouth, destroy };
    if (texture) return { ...controls, draw, look: actor.look, gesture: actor.gesture, display:transitions.display };
    window.addEventListener('pointermove', event => {
      if (event.pointerType === 'touch') return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      actor.look(clamp((event.clientX - rect.left) / rect.width * 2 - 1, -1, 1),
        clamp((.29 - (event.clientY - rect.top) / rect.height) * 2, -1, 1));
    }, options);
    tick(performance.now());
    return controls;
  } catch (error) {
    destroy();
    throw error;
  }
}
