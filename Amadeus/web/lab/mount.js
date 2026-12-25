import {createAvatar} from '../avatar.js';
import {letters} from '../transitions.js';

const icons={
  day:'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5M7 12a5 5 0 1 0 10 0 5 5 0 1 0-10 0',
  amber:'M2 17h20M5 20h14M6 14a6 6 0 0 1 12 0M12 3v2M3 7l2 2m16-2-2 2M2 14h1m18 0h1',
  night:'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
  lab:'M3 20h18M5 20V4h12v16M5 4l8 3v15l-8-2M10 13v1',
  call:'M4 6h10a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2ZM16 10l6-3v10l-6-3',
  pose:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M9 10v.5m6-.5v.5M8.5 14a4.5 4.5 0 0 0 7 0',
  camera:'M3 7h4l2-3h6l2 3h4q1 0 1 1v11q0 1-1 1H3q-1 0-1-1V8q0-1 1-1ZM8 13a4 4 0 1 0 8 0 4 4 0 1 0-8 0',
};
const svg=name=>`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="${icons[name]}"/></svg>`;
const lightLabels={auto:'跟随时间',day:'午后',amber:'夕照',night:'深夜'};
const poses={open:'垂手',hip:'扶腰',crossed:'抱胸',tie:'整理领带',sigh:'扶额叹气'};
const shots={home:'实验台',window:'窗边',lounge:'沙发',kitchen:'厨房'};

export async function mountLab(canvas, preview=false, previewFaces=null) {
  const stage=canvas.parentElement;
  const params=new URLSearchParams(location.search);
  const walk=preview ? params.get('mode')!=='call' : params.get('mode')==='lab';
  const loading=stage.querySelector('#loading');
  let light=params.get('light')||localStorage.getItem('lab-light');
  if(!Object.hasOwn(lightLabels,light)) light='auto';
  let actor, timeOfDay;
  try {
    const module=await import('./scene.js');
    timeOfDay=module.timeOfDay;
    loading.textContent='正在载入研究所…';
    actor=await module.createScene(canvas,{walk,light,progress:(done,total)=>{
      loading.textContent=done===total?'正在连接 Live2D…':`正在载入研究所  ${Math.round(100*done/total)}%`;
    }});
  } catch(error) {
    // A fallback still shares the conversation states with the 2D renderer.
    console.error('无法初始化实验室',error);
    const replacement=canvas.cloneNode(false);
    canvas.replaceWith(replacement);
    const flat=await createAvatar(replacement);
    const note=document.createElement('div');
    note.className='lab-error';
    note.textContent='3D 场景加载失败，已切换为静态背景。请检查硬件加速并刷新。';
    stage.append(note);
    return flat;
  }
  const view=actor.controls;
  const events=new AbortController(), opts={signal:events.signal};
  const group=document.createElement('div');
  group.className='lab-tools';
  group.innerHTML=`
    <button class="lab-home" title="选择机位 (0–3)" aria-label="选择机位" aria-expanded="false">${svg('camera')}</button>
    <button class="lab-light" title="选择光照" aria-label="选择光照" aria-expanded="false"></button>
    <button class="lab-pose" title="选择动作" aria-label="选择动作" aria-expanded="false">${svg('pose')}</button>
    <button class="lab-switch"></button>
    <div class="lab-options" hidden></div>`;
  stage.querySelector('header').append(group);
  stage.classList.add('has-lab');
  const el=name=>group.querySelector('.lab-'+name);
  const options=el('options'), poseButton=el('pose'), lightButton=el('light');
  const info=document.createElement('div'),pad=document.createElement('div');
  info.className='lab-info';
  info.setAttribute('role','status');
  pad.className='lab-stick';
  pad.innerHTML='<i></i>';
  stage.append(info,pad);
  let timer, selected;
  function hint(message,duration=5400){
    clearTimeout(timer);
    info.textContent=message;
    info.hidden=!message;
    timer=setTimeout(()=>info.hidden=true,duration);
  }
  function lookHint(){
    if(!view.walking)return;
    const touch=matchMedia('(pointer:coarse)').matches;
    const message={
      free:touch?'摇杆移动 · 拖动环顾':'单击画面开启鼠标环顾　·　WASD 移动　·　0 复位',
      pending:'',
      locked:'鼠标环顾　·　WASD 移动　·　滚轮变焦　·　Esc 释放鼠标',
      hover:'在画面内移动鼠标环顾　·　Esc 暂停　·　单击画面继续',
    };
    hint(message[view.mouse],4800);
  }
  canvas.addEventListener('lablookchange',lookHint,opts);
  function syncMode() {
    stage.classList.toggle('walking', view.walking);
    el('switch').innerHTML=view.walking?svg('call')+'返回通话':svg('lab')+'进入 Lab';
    el('home').hidden=!view.walking;
    canvas.setAttribute('aria-label',view.walking?'未来道具研究所，WASD 行走，鼠标或方向键环顾，Esc 释放鼠标，单击画面继续':'牧濑红莉栖 Live2D');
    canvas.tabIndex=view.walking?0:-1;
    if(view.walking)lookHint();else hint('');
  }
  function syncLight(){
    const actual=light==='auto'?timeOfDay():light;
    lightButton.innerHTML=svg(actual)+'<span>'+lightLabels[actual]+'</span>';
    lightButton.title='选择光照 · '+lightLabels[light];
  }
  function dismiss(){
    if(selected)selected.setAttribute('aria-expanded','false');
    selected=null; options.hidden=true;
  }
  function menu(button,labels,choose,active) {
    const previous=selected;
    dismiss();
    if(previous===button)return;
    selected=button;
    options.replaceChildren();
    for(const [name,text] of Object.entries(labels)){
      const b=document.createElement('button');
      b.type='button'; b.textContent=text; b.classList.toggle('chosen',name===active);
      b.onclick=()=>{dismiss();choose(name);button.focus({preventScroll:true});};
      options.append(b);
    }
    if(button===poseButton) {
      if (previewFaces) {
        const test=document.createElement('button');
        test.type='button';
        test.className='lab-faces';
        test.textContent='表情试演';
        test.title='静音预览，不发送消息或写入对话记录';
        test.onclick=()=>{dismiss();button.focus({preventScroll:true});previewFaces();};
        options.append(test);
      }
      const source=document.createElement('small');
      source.className='lab-credit';
      source.textContent='AI 生成 · 可灵 4.5';
      options.append(source);
    }
    options.hidden=false;
    button.setAttribute('aria-expanded','true');
    options.style.right=Math.max(0,Math.min(group.offsetWidth-button.offsetLeft-button.offsetWidth,stage.clientWidth-options.offsetWidth-52))+'px';
    options.querySelector('.chosen,button')?.focus({preventScroll:true});
  }
  function toggle(e){
    dismiss();
    view.switchTo(!view.walking);
    syncMode();
    // Request during the actual mouse gesture, never on page load or a touch tap.
    if(view.walking && e.isTrusted && (e.pointerType==='mouse' ||
      (!e.pointerType && e.detail>0 && !e.sourceCapabilities?.firesTouchEvents && matchMedia('(pointer:fine)').matches))){
      view.captureMouse();
    }
  }
  lightButton.onclick=()=>menu(lightButton,lightLabels,name=>{
    light=name; localStorage.setItem('lab-light',name); actor.setLight(name);syncLight();
  },light);
  poseButton.onclick=()=>menu(poseButton,poses,name=>{
    if(!actor.gesture(name)) hint('通话动作优先，请在空闲时选择动作',2800);
  },Object.keys(poses).find(name=>letters[name]===(actor.display.transition[1]||actor.display.pose)));
  el('home').onclick=()=>menu(el('home'),shots,name=>{hint('');view.switchTo(true,name);});
  el('switch').onclick=toggle;
  document.addEventListener('pointerdown',e=>{if(!group.contains(e.target))dismiss();},opts);
  document.addEventListener('keydown',e=>{
    if(e.target.matches('input,textarea,select,[contenteditable]')||document.querySelector('dialog[open]'))return;
    if(e.code==='Escape'&&selected){e.stopImmediatePropagation();selected.focus();dismiss();}
    else if(preview&&e.code==='KeyH'&&!e.repeat)stage.classList.toggle('clean');
    else if(preview&&e.code==='Escape')stage.classList.remove('clean');
  },{signal:events.signal,capture:true});
  const knob=pad.querySelector('i');
  const steer=e=>{
    if(!pad.hasPointerCapture(e.pointerId))return;
    const r=pad.getBoundingClientRect();
    const x=e.clientX-r.left-r.width/2,y=e.clientY-r.top-r.height/2;
    const d=Math.max(27,Math.hypot(x,y));
    view.stick.x=x/d;view.stick.y=y/d;
    knob.style.transform=`translate(${27*x/d}px,${27*y/d}px)`;
  };
  pad.onpointerdown=e=>{pad.setPointerCapture(e.pointerId);steer(e);};
  pad.onpointermove=steer;
  pad.onlostpointercapture=()=>{knob.style.transform='';view.stick.x=view.stick.y=0;};
  syncLight();
  syncMode();
  const interval=setInterval(syncLight,60000);
  return {...actor,destroy(){
    events.abort();clearTimeout(timer);clearInterval(interval);
    group.remove();info.remove();pad.remove();actor.destroy();
  }};
}
