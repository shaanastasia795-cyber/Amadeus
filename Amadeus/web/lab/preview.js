import { mountLab } from './mount.js';
const loading=document.querySelector('#loading');
mountLab(document.querySelector('#avatar'),true).then(()=>{
  loading.hidden=true;
}).catch(error=>{
  loading.textContent=error.message;
});
