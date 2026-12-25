import { MathUtils } from './three.min.js';
import { canStand, move } from './movement.js';

// Floor coordinates follow the Blender file. yaw=0 looks toward the workbench.
export const AX = .28, AY = 3.10, HEIGHT = 1.62;
const clamp = MathUtils.clamp, lerp = MathUtils.lerp;
const angle = d => Math.atan2(Math.sin(d), Math.cos(d));
const view = (x,y,h,target,fov) => ({
  x,y,h,yaw:Math.atan2(x-AX, AY-y), pitch:Math.atan2(target-h, Math.hypot(AX-x, AY-y)), fov,
});
const home = view(1.03,1.14,1.36,.90,57);
const call = view(.68,2.07,1.45,1.30,41);
const shots = {
  home,
  window: view(-1.07,3.68,1.20,.88,68),
  lounge: view(1.44,2.22,1.18,.91,69),
  kitchen: view(.15,5.37,1.42,.89,53),
};
for(const {x,y} of [...Object.values(shots),call]){
  if(!canStand(x,y,AX,AY)) throw Error('场景机位与家具冲突');
}
const keys = ['KeyW','KeyA','KeyS','KeyD','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'];
function editing(e) {
  return e.target.matches?.('input,textarea,select,[contenteditable]') || document.querySelector('dialog[open]');
}

export function rig(canvas, camera, actor, startInLab, signal) {
  let walk=startInLab, current={...(walk?home:call)}, transition=null, drag=null;
  let mouse='free';
  const held=new Set(), stick={x:0,y:0};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const listen=(el,event,fn,options={})=>el.addEventListener(event,fn,{signal,...options});
  const release=()=>{held.clear();stick.x=stick.y=0;drag=null;};
  const turn=(dx,dy,lens=current)=>{
    lens.yaw=angle(lens.yaw+dx);
    lens.pitch=clamp(lens.pitch+dy,-1.32,1.18);
  };
  const locked=()=>document.pointerLockElement===canvas;
  function mouseMode(mode){
    if(mouse===mode)return;
    mouse=mode;
    canvas.dispatchEvent(new Event('lablookchange'));
  }
  function unlock(){
    release();
    mouseMode('free');
    if(locked())document.exitPointerLock();
  }
  function denied(){
    // Embedded browsers can deny pointer lock. Follow motion over the canvas only.
    if(mouse==='pending')mouseMode('hover');
  }
  function captureMouse(){
    if(!walk || signal.aborted || mouse!=='free' || document.pointerLockElement)return;
    canvas.focus({preventScroll:true});
    mouseMode('pending');
    if(!canvas.requestPointerLock){denied();return;}
    try {
      // Some runtimes signal completion only via pointerlockchange/error.
      canvas.requestPointerLock()?.then(()=>{
        if(signal.aborted && locked())document.exitPointerLock();
      },denied);
    } catch { denied(); }
  }
  listen(document,'pointerlockchange',()=>{
    if(locked()){
      if(mouse==='free' || !walk)document.exitPointerLock();
      else mouseMode('locked');
    } else if(mouse==='locked')unlock();
  });
  listen(document,'pointerlockerror',denied);
  listen(canvas,'mousemove',e=>{
    if(!walk || drag || (mouse!=='hover' && !(mouse==='locked' && locked())))return;
    // The lens turns opposite to scene-dragging. Right and up follow the mouse.
    const dx=-e.movementX*.0024,dy=-e.movementY*.0024;
    turn(dx,dy);
    // Keep input during the entrance animation without changing the saved presets.
    if(transition){
      turn(dx,dy,transition.from);
      turn(dx,dy,transition.goal);
    }
  });
  // Escape releases the cursor before the app can interrupt speech or close a panel.
  listen(document,'keydown',e=>{
    if(e.key!=='Escape' || mouse==='free')return;
    e.preventDefault();
    e.stopImmediatePropagation();
    unlock();
  },{capture:true});
  signal.addEventListener('abort',unlock,{once:true});
  function switchTo(lab, shot='home') {
    if(lab)release();else unlock();
    const goal=lab?shots[shot]:call;
    // Use a gentle dip to return from distant walks, rather than flying
    // through furniture or crossing the character on the way to the call.
    const distant=Math.hypot(current.x-home.x,current.y-home.y)>.38
      && Math.hypot(current.x-call.x,current.y-call.y)>.38;
    const cut=distant || shot!=='home' || Math.abs(angle(current.yaw-goal.yaw))>1.2;
    walk=lab;
    if (reduced.matches) { current={...goal}; transition=null; canvas.style.opacity=''; }
    else transition={from:{...current},goal:{...goal},cut,progress:0};
  }
  listen(window,'blur',unlock);
  listen(document,'visibilitychange',unlock);
  listen(document,'focusin',e=>{if(e.target!==canvas && (mouse!=='free' || editing(e)))unlock();});
  listen(window,'keydown',e=>{
    if (!walk || e.ctrlKey || e.metaKey || e.altKey || editing(e)) return;
    if (keys.includes(e.code)) { held.add(e.code); e.preventDefault(); }
    if (/^Digit[0-3]$/.test(e.code) && !e.repeat) switchTo(true,Object.keys(shots)[+e.code.at(-1)]);
  });
  listen(window,'keyup',e=>held.delete(e.code));
  listen(window,'pointermove',e=>{
    if (!walk && e.pointerType!=='touch') {
      const b=canvas.getBoundingClientRect();
      if (b.width && b.height) actor.look(2*(e.clientX-b.left)/b.width-1, .63-2*(e.clientY-b.top)/b.height);
    }
  });
  listen(canvas,'pointerdown',e=>{
    if (!walk || drag || e.button!==0) return;
    if(e.pointerType==='mouse'){captureMouse();return;}
    if(transition || locked())return;
    canvas.focus({preventScroll:true});
    canvas.setPointerCapture(e.pointerId);
    drag={x:e.clientX,y:e.clientY,id:e.pointerId};
  });
  listen(canvas,'lostpointercapture',e=>{ if (e.pointerId===drag?.id) drag=null; });
  listen(canvas,'pointermove',e=>{
    if (drag?.id!==e.pointerId || !walk) return;
    const speed=2.4/Math.max(canvas.clientWidth,480);
    turn((e.clientX-drag.x)*speed,(e.clientY-drag.y)*speed);
    drag.x=e.clientX; drag.y=e.clientY;
  });
  listen(canvas,'wheel',e=>{
    if(!walk || transition || e.ctrlKey) return;
    e.preventDefault();
    current.fov=clamp(current.fov+Math.sign(e.deltaY)*3,34,78);
  },{passive:false});
  function update(dt,aspect) {
    if (transition) {
      const tr=transition;
      const p=tr.progress=Math.min(1,tr.progress+dt/(tr.cut ? .56 : 1.15));
      const a=p*p*(3-2*p);
      if(tr.cut) {
        canvas.style.opacity=String(Math.abs(2*a-1));
        if(p>=.5) current={...tr.goal};
      } else {
        canvas.style.opacity='';
        for(const k of ['x','y','h','pitch','fov']) current[k]=lerp(tr.from[k],tr.goal[k],a);
        current.yaw=tr.from.yaw+angle(tr.goal.yaw-tr.from.yaw)*a;
      }
      if(p===1) { current={...tr.goal}; transition=null; canvas.style.opacity=''; }
    } else if (walk) {
      const key=k=>Number(held.has(k));
      turn((key('ArrowLeft')-key('ArrowRight'))*1.7*dt, (key('ArrowUp')-key('ArrowDown'))*1.3*dt);
      const u=key('KeyD')-key('KeyA')+stick.x, v=key('KeyW')-key('KeyS')-stick.y;
      if(u || v) {
        const d=dt*1.35/Math.max(1,Math.hypot(u,v)), c=Math.cos(current.yaw),s=Math.sin(current.yaw);
        const [x,y]=move(current.x,current.y,(u*c-v*s)*d,(v*c+u*s)*d,AX,AY);
        if(canStand(x,y,AX,AY)){current.x=x; current.y=y;}
      }
    }
    const {x,y,h,yaw,pitch,fov}=current;
    camera.position.set(x,h,-y);
    camera.rotation.set(pitch,yaw,0,'YXZ');
    const span=Math.max(0, .8-aspect);
    const vfov=fov+span*24+Math.max(0,.48-aspect)*40;
    if(camera.aspect!==aspect || camera.fov!==vfov) {
      camera.aspect=aspect;
      camera.fov=vfov;
      camera.updateProjectionMatrix();
    }
  }
  // Read the rendered lens on demand, including portrait FOV and wheel zoom.
  function snapshot() {
    const mode=walk?'lab':'call';
    if(transition) return {mode,moving:true};
    if(!walk) return {mode};
    const {x,y:h,z}=camera.position, y=-z, yaw=camera.rotation.y, pitch=camera.rotation.x;
    const shot=Object.keys(shots).find(key=>{
      const p=shots[key];
      return p.x===x && p.y===y && Math.abs(p.yaw-yaw)<1e-6 && p.pitch===pitch;
    });
    return {mode,shot,x,y,h,yaw,pitch,fov:camera.fov,aspect:camera.aspect};
  }
  return {switchTo, update, snapshot, stick, captureMouse, get mouse(){return mouse;},
    get walking(){return walk;}, get moving(){return !!transition;}};
}

