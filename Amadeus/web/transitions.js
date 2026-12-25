// One player per character. Both the call camera and the Lab see the same frame.
const ROOT = '/assets/transitions/';
export const letters = {open:'A', hip:'B', crossed:'C', tie:'D', sigh:'E'};
export const motionNames = {
  AB:'HipIn', AC:'Fold', AD:'IdleToTie', AE:'IdleToSigh',
  BA:'HipOut', BC:'HipToFold', BD:'TieIn', BE:'HipToSigh',
  CA:'Unfold', CB:'FoldToHip', CD:'FoldToTie', CE:'FoldToSigh',
  DA:'TieToIdle', DB:'TieOut', DC:'TieToFold', DE:'TieToSigh',
  EA:'SighToIdle', EB:'SighToHip', EC:'SighToFold', ED:'SighToTie',
};
export const ease = v => {
  v = Math.min(1,Math.max(0,v));
  return v*v*(3-2*v);
};

async function data(file) {
  const res = await fetch(ROOT+file);
  if (!res.ok) throw Error(file+' '+res.status);
  return res.json();
}

export async function loadTransitions(enabled) {
  const rig = await data('rig.json');
  if (rig.camera.join(',') !== '416,316,662' || !Object.values(letters).every(id => rig.poses[id]))
    throw Error('姿势参考与立绘不一致');
  const routes = new Set();
  if (enabled) {
    try {
      const list = await data('manifest.json');
      if (list.frames !== 180 || list.fps !== 144 || list.seconds !== 1.25) throw Error('Unexpected timing');
      for (const item of list.transitions) {
        if (Object.hasOwn(motionNames,item.id) && item.file === 'clips/'+item.id+'.mp4') routes.add(item.id);
      }
    } catch (error) { console.warn('动作清单不可用，使用 Live2D 曲线',error); }
  }
  let job = null;
  const display = {pose:'C', transition:'', player:'live2d', lastVideo:'', video:null, mix:0, face:'neutral'};
  function dispose() {
    if (!job) return;
    const {video, url, controller} = job;
    job=null;
    controller.abort();
    video.onerror=null;
    video.pause();
    video.removeAttribute('src');
    video.load();
    if (url) URL.revokeObjectURL(url);
    display.video=null;
    display.mix=0;
  }
  function start(code,seconds=1.25) {
    display.transition=code;
    display.player='motion';
    if (!routes.has(code)) return;
    const video=document.createElement('video');
    if (!video.canPlayType('video/mp4')) return;
    video.muted=true;
    video.defaultMuted=true;
    video.playsInline=true;
    video.preload='auto';
    const controller=new AbortController();
    const task=job={video, controller, stalled:0, last:0, broken:false};
    display.player='loading';
    const fail=()=>{if(job===task) task.broken=true;};
    video.onerror=fail;
    // The offline WebView2 host can be slow to seek mapped media files. Read
    // just the chosen short clip, expose it locally, then revoke it on handoff.
    fetch(ROOT+'clips/'+code+'.mp4',{signal:controller.signal}).then(response=>{
      if (!response.ok) throw Error(String(response.status));
      return response.blob();
    }).then(blob=>{
      if (job!==task) return;
      task.url=URL.createObjectURL(blob.slice(0,blob.size,'video/mp4'));
      video.src=task.url;
      video.defaultPlaybackRate=video.playbackRate=1.25/seconds;
      return video.play();
    }).catch(fail);
  }
  function step(dt) {
    if (!job) return null;
    const {video}=job;
    const time=video.currentTime;
    job.stalled=time>job.last ? 0 : job.stalled+dt;
    job.last=time;
    if (job.broken || job.stalled>1.3 || (video.readyState>=2 &&
         (video.videoWidth!==1244 || video.videoHeight!==1660 || Math.abs(video.duration-1.25)>.012))) {
      const progress=display.video ? Math.min(.999,time/1.25) : 0;
      console.warn('视频不可用，切回 Live2D 动作',display.transition);
      dispose();
      display.player='motion';
      return {fallback:progress};
    }
    if (video.readyState<2) return {progress:0};
    display.video=video;
    display.player='video';
    const progress=video.ended ? 1 : Math.min(time/1.25,1);
    display.mix=ease(Math.min(time,1.25-time)/.083);
    if (progress>=1) display.lastVideo=display.transition;
    return {progress};
  }
  function finish(id) {
    dispose();
    display.pose=id;
    display.transition='';
    display.player='live2d';
  }
  return {anchors:rig.poses,display,start,step,finish,dispose};
}
