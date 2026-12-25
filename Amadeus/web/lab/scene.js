import * as T from './three.min.js';
import { createAvatar } from '../avatar.js';
import { rig, AX, AY, HEIGHT } from './camera.js';
import { callFocus } from './focus.js';

const URL_BASE = '/web/lab/assets/';
const planeHeight=HEIGHT*1152/1061, width=planeHeight/2;
const { clamp } = T.MathUtils;
const blend = weights=> (a,b,c)=>weights.x*a + weights.y*b + weights.z*c;
const uvVertex = `
  varying vec2 vUv;
  void main(){
    vUv=uv;
    gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
  }`;

// The Cycles atlases are display-referred AgX images. Keep them in the
// original display space and match the live elements to the same light cues.
function room(scene, mesh, maps, common) {
  const mat=new T.ShaderMaterial({
    side:T.DoubleSide,
    uniforms:{...common,day:{value:maps[0]},amber:{value:maps[1]},night:{value:maps[2]}},
    vertexShader:`
      varying vec2 vUv;
      varying float distanceToEye;
      uniform float time;
      void main(){
        vec3 p=position;
        vUv=uv;
        float x=abs(p.x);
        if(x>1.54 && x<2.22 && abs(p.z+4.49)<.095 && p.y<2.45){
          p.z+=.013*sin(time*1.24+p.x*7.+p.y)*max(0.,1.-p.y/2.46);
        }
        vec4 v=modelViewMatrix*vec4(p,1.);
        distanceToEye=length(v.xyz);
        gl_Position=projectionMatrix*v;
      }`,
    fragmentShader:`
      varying vec2 vUv;
      varying float distanceToEye;
      uniform vec3 lightMix;
      uniform sampler2D day,amber,night;
      void main(){
        vec3 c=texture2D(day,vUv).rgb*lightMix.x+texture2D(amber,vUv).rgb*lightMix.y
              +texture2D(night,vUv).rgb*lightMix.z;
        vec3 haze=vec3(.56,.63,.72)*lightMix.x+vec3(.82,.58,.41)*lightMix.y+
                  vec3(.10,.14,.24)*lightMix.z;
        float d=min(.14,distanceToEye*.018);
        gl_FragColor=vec4(mix(c,haze,d),1.);
      }`
  });
  mesh.traverse(m=>{if(m.isMesh){m.material.dispose();m.material=mat;}});
  scene.add(mesh);
  const sky=new T.Mesh(new T.SphereGeometry(100,36,18),new T.ShaderMaterial({
    side:T.BackSide,depthWrite:false,
    uniforms:{...common,day:{value:maps[3]},amber:{value:maps[4]}},
    vertexShader:`varying vec3 dir; void main(){dir=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader:`
      varying vec3 dir;
      uniform vec3 lightMix;
      uniform sampler2D day,amber;
      uniform float time;
      void main(){
        vec3 n=normalize(dir);
        vec2 uv=vec2(.5+atan(-n.z,n.x)*.159155,.5+asin(n.y)*.31831);
        uv.x=fract(uv.x+.006*sin(time*.036));
        vec3 c=texture2D(day,uv).rgb*lightMix.x+texture2D(amber,uv).rgb*lightMix.y
                +mix(vec3(.12,.18,.28),vec3(.02,.04,.12),clamp(n.y*2.,0.,1.))*lightMix.z;
        gl_FragColor=vec4(c,1.);
      }`
  }));
  sky.renderOrder=-1;
  scene.add(sky);
}

function mechanisms(scene, gltf) {
  const parts=gltf.scene, mixer=new T.AnimationMixer(parts);
  for(const clip of gltf.animations) mixer.clipAction(clip).play();
  const head=parts.getObjectByName('fanHead'), blades=parts.getObjectByName('fanRotor');
  const hand=parts.getObjectByName('clockSeconds');
  let secs=0;
  scene.add(parts);
  const fill=new T.HemisphereLight(0xfff7ec,0xd7b9a8,1.2);
  const windowLight=new T.DirectionalLight(0xffedd9,1.6);
  windowLight.position.set(4,2.2,1);
  const labLight=new T.PointLight(0xffdbac,1.1,2.65,2);
  labLight.position.set(.04,1.89,-6.1);
  const kitchen=new T.PointLight(0xffe4be,.32,1.52,2);
  kitchen.position.set(-.045,1.70,-.44);
  scene.add(fill,windowLight,labLight,kitchen);
  return (dt,t,mix)=>{
    mixer.update(dt);
    head.rotation.set(0,-1.91+.469*Math.sin(.927*t+.142),0);
    blades.rotateZ(-Math.PI*2*2.228*dt);
    if(Math.floor(t)!==secs){
      hand.rotateZ(-Math.PI/30*(Math.floor(t)-secs));
      secs=Math.floor(t);
    }
    fill.color.setRGB(mix(1,1,.62),mix(.95,.83,.76),mix(.91,.75,1));
    fill.intensity=mix(1.14,.83,.27);
    windowLight.color.setRGB(mix(1,1,.48),mix(.9,.55,.7),mix(.79,.32,1));
    windowLight.intensity=mix(1.55,1.15,.32);
    labLight.intensity=mix(.85,.63,.8);
    kitchen.intensity=mix(.28,.28,.07);
  };
}

function character(scene,canvas,common,hair) {
  const atlas=new T.CanvasTexture(canvas);
  atlas.premultiplyAlpha=true;
  const film={value:null}, weight={value:0}, toForehead={value:false};
  function videoFrame(display) {
    if (display.video !== (film.value?.image ?? null)) {
      film.value?.dispose();
      film.value=null;
      if (display.video) {
        film.value=new T.VideoTexture(display.video);
        film.value.flipY=false;
        film.value.needsUpdate=true;
      }
    }
    weight.value=display.mix;
    toForehead.value=display.transition.includes('E');
  }
  const actor=new T.Group();
  actor.position.set(AX,0,-AY);
  const plane=new T.Mesh(new T.PlaneGeometry(width,planeHeight),new T.ShaderMaterial({
    uniforms:{...common,atlas:{value:atlas},key:{value:1},film,weight,toForehead,hair:{value:hair}},
    transparent:true,depthTest:true,depthWrite:true,
    vertexShader:uvVertex,fragmentShader:`
      varying vec2 vUv;
      uniform sampler2D atlas;
      uniform sampler2D film;
      uniform sampler2D hair;
      uniform float weight;
      uniform bool toForehead;
      uniform vec3 lightMix;
      uniform float key;
      // Sample the portrait at its location on the full-height Cubism
      // plane. Both layers are premultiplied before mixing and relighting.
      vec4 transitionFrame(vec4 live, vec2 q) {
        if(q.x<0. || q.x>1. || q.y>1.) return live;
        vec3 c=texture2D(film,q).rgb;
        float x=abs(q.x-.5);
        // Radial paper gradient in the R17 reference renders. Protect
        // bright skin and the white shirt, then decontaminate wispy edges.
        vec2 d=(q-vec2(.5,.31))*vec2(.75,1.);
        float r=clamp((length(d*vec2(.700,.72))-.17*d.y)/.4895,0.,1.);
        vec3 paper=mix(vec3(255.,253.,249.),vec3(235.,231.,229.),r)/255.;
        float ink=max(paper.g-c.g,paper.b-c.b);
        float alpha=smoothstep(.046,.23,ink);
        // Estimate foreground opacity across antialiased dark outlines.
        // The pale source background otherwise leaves a rim in night mode.
        vec2 px=vec2(1.65/1244.,1.65/1660.);
        vec4 nearG=vec4(texture2D(film,q+vec2(px.x,0.)).g,texture2D(film,q-vec2(px.x,0.)).g,
                        texture2D(film,q+vec2(0.,px.y)).g,texture2D(film,q-vec2(0.,px.y)).g);
        float low=paper.g-max(max(nearG.r,nearG.g),max(nearG.b,nearG.a));
        float high=paper.g-min(min(nearG.r,nearG.g),min(nearG.b,nearG.a));
        float edge=(1.-smoothstep(.035,.18,low))*smoothstep(.16,.38,high);
        alpha=mix(alpha,clamp((paper.g-c.g-.035)/max(high-.035,.001),0.,1.),edge);
        float core=mix(.10,.133,smoothstep(.30,.34,q.y));
        core+=.046*smoothstep(.337,.39,q.y)-.014*smoothstep(.46,.51,q.y);
        float solid=(1.-smoothstep(core,core+.007,x))*smoothstep(.119,.146,q.y)
          *(1.-smoothstep(.90,.925,q.y));
        float shirt=(1.-smoothstep(.177,.202,x))*smoothstep(.357,.37,q.y)
          *(1.-smoothstep(.58,.64,q.y))*smoothstep(.001,.014,c.b-c.g);
        float skin=smoothstep(.047,.095,c.r-c.g)*smoothstep(.021,.065,ink);
          // Light fingers pass beyond the opaque head region. Their warm
          // tint survives even where the luminance almost matches the paper.
          if (toForehead && q.x>.53 && q.x<.86 && q.y<.42) {
            float hand=smoothstep(.040,.060,c.r-c.b)*smoothstep(.012,.034,ink);
            skin=max(skin,hand);
          }
        alpha=max(alpha,max(solid,max(shirt,skin)));
        vec3 fg=clamp(c-paper*(1.-alpha),vec3(0.),vec3(alpha));
        // Keep the brows and cheek colour live along with gaze and speech.
        // On forehead routes the filmed fingers must stay in front.
        float keepFace=smoothstep(.84,1.15,length((q-vec2(.495,.244))/vec2(.100,.059)));
        if(toForehead) {
          float brow=.205+.018*smoothstep(.48,.57,q.x);
          keepFace=max(keepFace,1.-smoothstep(brow-.008,brow+.008,q.y));
          keepFace=max(keepFace,smoothstep(.568,.598,q.x));
        }
        float fade=1.-smoothstep(.965,1.,q.y);
        return mix(live,vec4(fg,alpha),weight*fade*keepFace);
      }
      void main(){
        vec4 s=texture2D(atlas,vUv,-.83);
        vec2 art=vec2(128.+576.*vUv.x,1152.*(1.-vUv.y));
        vec2 q=(art-vec2(167.75,-15.))/vec2(496.5,662.);
        // Reuse the same thin back-hair layer as the five filmed anchors.
        // It sits behind the animated locks, sleeves, belt and coat.
        vec2 p=q*vec2(1440.,1920.);
        if(s.a<1. && p.y>1020. && p.y<1440. &&
           ((p.x>216. && p.x<425.) || (p.x>986. && p.x<1195.))) {
          vec3 h=texture2D(hair,vec2(q.x,1.-q.y)).rgb;
          float extent=min(min((p.y-1020.)/32.,(1440.-p.y)/12.),min((p.x-216.)/26.,(1195.-p.x)/32.));
          float a=(1.-s.a)*min(1.,extent)*(1.-smoothstep(.52,.90,h.g));
          s+=vec4(h*a,a);
        }
        if(weight>0.)s=transitionFrame(s,q);
        if(s.a<.025)discard;
        vec3 tex=s.rgb/max(.015,s.a);
        float w=.5+key*(vUv.x-.5);
        float light=smoothstep(.23,.8,w)*smoothstep(.035,.75,vUv.y);
        vec3 day=tex*vec3(.985,.957,.923)+vec3(.058,.054,.042)*light;
        vec3 sunset=tex*vec3(.939,.82,.758)+vec3(.161,.102,.041)*light;
        vec3 night=tex*vec3(.61,.66,.796)+vec3(.031,.040,.058)*light;
        vec3 rgb=day*lightMix.x+sunset*lightMix.y+night*lightMix.z;
        gl_FragColor=vec4(rgb,s.a);
      }`
  }));
  // 54 art pixels below the boot soles. Keep both the pivot and the shadow on the floor.
  plane.position.y=planeHeight*522/1152;
  actor.add(plane);
  const contact=new T.Mesh(new T.PlaneGeometry(1.2,.68),new T.ShaderMaterial({
    transparent:true,depthWrite:false,vertexShader:uvVertex,
    fragmentShader:`
      varying vec2 vUv;
      void main(){
        vec2 p=(vUv-.5)*vec2(1.2,.68);
        float outline=exp(-dot(p*p,vec2(14.,39.)));
        p.x=abs(p.x-.011)-.084;
        float boot=exp(-dot(p*p,vec2(254.,182.)));
        gl_FragColor=vec4(.044,.021,.029,.33*outline+.59*boot);
      }`
  }));
  contact.rotation.x=-Math.PI/2;
  contact.position.y=.002;
  actor.add(contact);
  // A broad, offset penumbra from the side window. Its direction stays in
  // world space when the actor turns, unlike the two contact patches above.
  const shadow=new T.Mesh(new T.PlaneGeometry(2.4,1.45),new T.ShaderMaterial({
    transparent:true,depthWrite:false,vertexShader:uvVertex,uniforms:common,
    fragmentShader:`
      varying vec2 vUv;
      uniform vec3 lightMix;
      void main(){
        vec2 p=(vUv-.5)*vec2(2.4,1.45);
        float d=dot(p,vec2(-.87,.49));
        float w=dot(p,vec2(.49,.87));
        float l=(d-.26)/.47;
        float shade=exp(-l*l-w*w/(.014+.052*max(d,0.)));
        gl_FragColor=vec4(.09,.046,.08,shade*dot(lightMix,vec3(.32,.34,.14)));
      }`
  }));
  shadow.position.set(AX,.001,-AY);
  shadow.rotation.x=-Math.PI/2;
  shadow.renderOrder=contact.renderOrder=-1;
  scene.add(shadow);
  scene.add(actor);
  return {actor, atlas, key:plane.material.uniforms.key,videoFrame,
    dispose(){film.value?.dispose();atlas.dispose();}};
}

function atmosphere(scene, common) {
  const points=[];
  let seed=1947;
  const random=()=> (seed=seed*16807%2147483647)/2147483647;
  for(let i=0;i<145;i++) points.push(random()*4.5-2.2, .15+random()*2.27, -random()*2.68-.44);
  const geom=new T.BufferGeometry();
  geom.setAttribute('position',new T.Float32BufferAttribute(points,3));
  const dust=new T.Points(geom,new T.ShaderMaterial({
    transparent:true,depthWrite:false,uniforms:common,
    vertexShader:`
      uniform float time;
      void main(){
        vec3 p=position;
        p.x+=.12*sin(time*.36+p.z*3.+p.y);
        p.y+=.09*sin(time*.56+p.x*3.);
        p.z+=.15*cos(time*.67+p.y*5.);
        vec4 v=modelViewMatrix*vec4(p,1.);
        gl_Position=projectionMatrix*v;
        gl_PointSize=clamp(3.6/(-v.z),1.,4.);
      }`,
    fragmentShader:`
      uniform vec3 lightMix;
      void main(){
        float a=1.-smoothstep(.04,.5,length(gl_PointCoord-.5));
        gl_FragColor=vec4(1.,.885,.68,a*(.35*lightMix.x+.53*lightMix.y));
      }`
  }));
  scene.add(dust);
}

export function timeOfDay(hour=new Date().getHours()) {
  return hour>=7 && hour<17 ? 'day' : (hour>=17 && hour<19 || hour>=5 && hour<7) ? 'amber' : 'night';
}

export async function createScene(canvas, {walk=false,light='auto',progress=()=>{}}={}) {
  const pause=matchMedia('(prefers-reduced-motion: reduce)');
  const events=new AbortController(), scene=new T.Scene(), foreground=new T.Scene();
  const camera=new T.PerspectiveCamera(45,1,.026,155);
  const offscreen=document.createElement('canvas');
  const renderer=new T.WebGLRenderer({canvas,antialias:true,alpha:false,powerPreference:'high-performance'});
  renderer.autoClear=false;
  const lens=callFocus(renderer);
  const gltf=new T.GLTFLoader(), loader=new T.TextureLoader();
  let raf, last=0, t=0, avatar, model, maps, motion, art, controls;
  function destroy(){
    if(events.signal.aborted) return;
    events.abort();
    cancelAnimationFrame(raf);
    avatar?.destroy();
    art?.dispose();
    maps?.forEach(m=>m.dispose());
    lens.dispose();
    for(const layer of [scene,foreground]) layer.traverse(obj=>{
      obj.geometry?.dispose();
      if(obj.material){
        obj.material.map?.dispose();
        obj.material.dispose();
      }
    });
    renderer.dispose();
  }
  try{
    let count=0;
    const track=async promise=>{const value=await promise;progress(++count,9);return value;};
    const resources=await Promise.allSettled([
      track(createAvatar(offscreen,{texture:true})),
      track(gltf.loadAsync(URL_BASE+'architecture.glb')),
      track(gltf.loadAsync(URL_BASE+'details.glb')),
      ...['day','amber','night','sky-day','sky-amber'].map(name=>track(loader.loadAsync(URL_BASE+name+'.jpg'))),
      track(loader.loadAsync('/assets/transitions/hair.jpg')),
    ]);
    avatar=resources[0].value;
    maps=resources.slice(3).map(r=>r.value).filter(Boolean);
    const failed=resources.find(r=>r.status==='rejected');
    if(failed) throw failed.reason;
    model=resources[1].value.scene;
    maps.slice(0,3).forEach(map=>{map.flipY=false;map.anisotropy=Math.min(4,renderer.capabilities.getMaxAnisotropy());});
    const targets={day:new T.Vector3(1,0,0),amber:new T.Vector3(0,1,0),night:new T.Vector3(0,0,1)};
    const lighting=()=>Object.hasOwn(targets,light)?light:timeOfDay();
    const selected=()=>targets[lighting()];
    const weights=selected().clone(), mix=blend(weights);
    const common={lightMix:{value:weights},time:{value:0}};
    room(scene,model,maps,common);
    motion=mechanisms(scene,resources[2].value);
    atmosphere(scene,common);
    art=character(foreground,offscreen,common,maps[5]);
    controls=rig(canvas,camera,avatar,walk,events.signal);
    let oldX=0, oldY=0, first=true;
    const previousEye=new T.Vector3();
    function tick(now) {
      raf=requestAnimationFrame(tick);
      const w=canvas.clientWidth,h=canvas.clientHeight;
      if(!w || !h || document.hidden || (!avatar.display.transition && now-last<15)) return;
      const dt=clamp((now-last)/1000,0,.085);
      last=now;
      const ratio=Math.min(window.devicePixelRatio||1,2,Math.sqrt(3100000/(w*h)));
      const px=Math.round(w*ratio), py=Math.round(h*ratio);
      if(px!==oldX || py!==oldY){
        renderer.setSize(px,py,false); oldX=px; oldY=py;
      }
      controls.update(dt,w/h);
      const free=pause.matches ? 0 : dt;
      t+=free;
      common.time.value=t;
      weights.lerp(selected(),pause.matches?1:1-Math.exp(-5*dt));
      motion(free,t,mix);
      const deltaX=camera.position.x-AX, deltaZ=camera.position.z+AY;
      const goal=Math.atan2(deltaX,deltaZ);
      const diff=goal-art.actor.rotation.y, error=Math.atan2(Math.sin(diff),Math.cos(diff));
      if(controls.walking) avatar.look(clamp(-error*4,-1,1),clamp((camera.position.y-1.49)*.45,-1,1));
      art.actor.rotation.y=first||pause.matches||previousEye.distanceTo(camera.position)>.3?goal:art.actor.rotation.y+
        clamp(error*(1-Math.exp(-10*dt)),-4*dt,4*dt);
      previousEye.copy(camera.position);
      first=false;
      art.key.value=Math.cos(art.actor.rotation.y);
      if(avatar.draw(now)) art.atlas.needsUpdate=true;
      art.videoFrame(avatar.display);
      for (const key of ['pose','player','transition','lastVideo','face']) {
        if (canvas.dataset[key]!==avatar.display[key]) canvas.dataset[key]=avatar.display[key];
      }
      renderer.clear();
      renderer.render(scene,camera);
      const amount=controls.walking&&!controls.moving?0:clamp((1.76-Math.hypot(deltaX,deltaZ))/.66,0,1);
      lens.draw(camera,px,py,amount);
      renderer.render(foreground,camera);
    }
    tick(performance.now());
    function labContext(){
      if(first || events.signal.aborted) return null;
      return {...controls.snapshot(),light:lighting()};
    }
    return {...avatar,controls,destroy,labContext,setLight(value){light=value;}};
  }catch(error){destroy();throw error;}
}

