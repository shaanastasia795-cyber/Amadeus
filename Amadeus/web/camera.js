import {icon} from './icons.js';

const release=stream=>stream?.getTracks().forEach(track=>track.stop());

// Make one short-lived JPEG at send time, with a second pass for noisy frames.
function jpeg(video){
  const canvas=document.createElement('canvas');
  try{
    for(const [edge,quality] of [[960,.82],[640,.7]]){
      const scale=Math.min(1,edge/Math.max(video.videoWidth,video.videoHeight));
      canvas.width=Math.round(video.videoWidth*scale);
      canvas.height=Math.round(video.videoHeight*scale);
      canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
      const data=canvas.toDataURL('image/jpeg',quality);
      if(data.startsWith('data:image/jpeg;base64,') && data.length<=480*1024)return data;
    }
  }finally{canvas.width=0;}
  return null;
}

export function createCamera({brain,canStart,toast}){
  const id=name=>document.getElementById(name);
  const button=id('camera'), consent=id('cameraConsent'), preview=id('cameraPreview');
  const video=id('cameraVideo'), status=id('cameraStatus');
  const provider=()=>brain()?.configured ? brain().provider : null;
  let target, session;

  function stop(){
    if(consent.open)consent.close();
    if(!session)return;
    const {stream}=session;
    session=null;
    release(stream);
    video.srcObject=null;
    preview.hidden=true;
    preview.classList.remove('live');
    status.textContent='';
    icon(button,'cameraOff');
    button.setAttribute('aria-pressed','false');
    button.title='开启摄像头，发言时附图';
  }

  function allowed(){
    return !!target && target===provider() && canStart() && !document.hidden && document.hasFocus();
  }
  button.onclick=()=>{
    if(session)return stop();
    if(!canStart())return toast('请连接本地服务并回到当前对话，再开启摄像头。');
    target=provider();
    if(!target)return toast('请先在设置中连接支持图片输入的对话模型。');
    if(!navigator.mediaDevices?.getUserMedia)return toast('当前环境无法使用摄像头，请检查系统权限。');
    try{id('cameraHost').textContent=new URL(brain().base).host;}
    catch{return toast('无法确认图片接收方，请检查对话服务地址。');}
    id('cameraModel').textContent=brain().model;
    consent.showModal();
  };
  id('cameraCancel').onclick=()=>consent.close();
  id('cameraClose').onclick=()=>{stop();button.focus({preventScroll:true});};
  id('cameraStart').onclick=async()=>{
    if(!consent.open)return;
    consent.close();
    if(!allowed())return toast('对话状态已改变，请重新开启摄像头。');
    const current=session={ready:false};
    function fail(message){
      if(session===current){stop();toast(message);}
    }
    icon(button,'camera');
    button.setAttribute('aria-pressed','true');
    button.title='关闭摄像头';
    preview.hidden=false;
    status.textContent='等待授权';
    try{
      const stream=await navigator.mediaDevices.getUserMedia({
        audio:false, video:{width:{ideal:960},height:{ideal:720},facingMode:'user'}
      });
      // A dismissed permission prompt may still resolve after a new session starts.
      if(current!==session)return release(stream);
      current.stream=stream;
      if(!allowed())return stop();
      const [track]=stream.getVideoTracks();
      const lost=()=>fail('摄像头已断开，请检查设备和权限后重新开启。');
      track.addEventListener('ended',lost);
      track.addEventListener('mute',lost);
      status.textContent='正在开启';
      video.srcObject=stream;
      await video.play();
      if(current!==session)return;
      if(!allowed())return stop();
      if(track.readyState!=='live'||track.muted)return lost();
      current.ready=true;
      preview.classList.add('live');
      status.textContent='发言时附图';
    }catch(error){
      fail(error.name==='NotAllowedError'?'未获摄像头权限，请检查系统和应用的相机权限。':
        error.name==='NotFoundError'?'没有找到摄像头，请连接设备后重试。':
        '无法开启摄像头，请检查设备是否被占用。');
    }
  };

  function snapshot(){
    if(!session?.ready)return null;
    if(!allowed()){stop();return null;}
    const [track]=session.stream.getVideoTracks();
    if(track?.readyState==='live' && track.enabled && !track.muted && video.readyState>=2){
      try{
        const data=jpeg(video);
        if(data)return data;
      }catch{/* Continue this message without an image. */}
    }
    stop();
    toast('未能读取摄像头画面，本次仅发送文字。');
    return null;
  }
  window.addEventListener('pagehide',stop);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
  // A system permission sheet can temporarily steal focus while awaiting getUserMedia.
  window.addEventListener('blur',()=>{if(session?.stream)stop();});
  return {snapshot,stop,get active(){return !!session?.ready;},get starting(){return !!session && !session.ready;}};
}
