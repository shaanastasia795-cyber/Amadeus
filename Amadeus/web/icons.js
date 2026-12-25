const paths = {
  camera:'M4 6h10a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2ZM16 10l6-3v10l-6-3',
  cameraOff:'M8.5 6H14a2 2 0 0 1 2 2v5M16 10l6-3v10l-4-2M15.5 17.5A2 2 0 0 1 14 18H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2H6M3 3l18 18',
  mic:'M15.5 5.5a3.5 3.5 0 0 0-7 0v6a3.5 3.5 0 0 0 7 0zM5 10.5v1a7 7 0 0 0 14 0v-1M12 18.5V22M9 22h6',
  micOff:'M9 5.5a3.5 3.5 0 0 1 6.7 1V11M8.5 8.5V12a3.5 3.5 0 0 0 5.8 2.6M5 10.5v1a7 7 0 0 0 11.7 5.2M19 10v1.5q0 1-.3 2M12 18.5V22M9 22h6M3 3l18 18',
  mute:'M11 4 5 9H2v6h3l6 5zM16 9l6 6m0-6-6 6',
  sound:'M11 4 5 9H2v6h3l6 5zM15 8a5.5 5.5 0 0 1 0 8M18 4a10 10 0 0 1 0 16',
  stop:'M6 6H18V18H6z',play:'M8 5l11 7L8 19z',
  replay:'M4 4v6h6M4 10a8.5 8.5 0 1 1 .9 6.2M11 9l4.5 3-4.5 3z',
  expand:'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  shrink:'M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5',
  chat:'M7 4h10a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4H9l-5 3v-5a4 4 0 0 1-1-2V8a4 4 0 0 1 4-4ZM7 10h10M7 14h6',
  book:'M12 6q-5-3-10-1v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  settings:'M9.5 4 10 2h4l.5 2L17 5.5l2-.5 2 3.5-1.5 1.7v3.6L21 15.5 19 19l-2-.5-2.5 1.4L14 22h-4l-.5-2.1L7 18.5 5 19l-2-3.5 1.5-1.7v-3.6L3 8.5 5 5l2 .5zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
  bell:'M5 11a7 7 0 0 1 14 0v3l2 3H3l2-3zM10 20q2 3 4 0M12 2v2',
  topic:'M21 11v4a4 4 0 0 1-4 4H9l-5 3v-5a4 4 0 0 1-1-2V8a4 4 0 0 1 4-4h5M18 2v6m-3-3h6M8 11h1m3 0h1m3 0h1',
  down:'m6 9 6 6 6-6',
  send:'M12 20V4m-7 7 7-7 7 7',
  plus:'M5 12h14M12 5v14',close:'M6 6l12 12M6 18 18 6',
  clock:'M3 12a9 9 0 1 0 2.4-6.1M3 3v5h5M12 7v5l3 2'
};
export function icon(el, name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
  for (const [k,v] of Object.entries({viewBox:'0 0 24 24','aria-hidden':'true',
    stroke:'currentColor', 'stroke-width':1.75, 'stroke-linecap':'round', 'stroke-linejoin':'round',
    fill:['play','stop'].includes(name)?'currentColor':'none'})) svg.setAttribute(k,v);
  path.setAttribute('d',paths[name]); svg.append(path); el.replaceChildren(svg);
}
for(const el of document.querySelectorAll('[data-icon]')) icon(el,el.dataset.icon);
