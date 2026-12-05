/* 맛삐 서비스 워커 — 한 번 연 뒤에는 인터넷이 끊겨도 화면·데이터·한글 서식이 열리게 함.
   화면·데이터(html·json)는 인터넷 우선(새 내용이 있으면 바로 반영), 소리·아이콘·글꼴은 저장본 우선. */
const V='matppi-2026-12-05a';
const CORE=["./", "index.html", "data.json", "menu.json", "oth.json", "hwpx/tpl.json", "manifest.webmanifest", "icons/icon-192.png", "icons/icon-512.png","img/m3d/mood_smile.webp","img/m3d/mood_happy.webp","img/m3d/mood_wow.webp","img/m3d/mood_sad.webp","img/m3d/skin_base.webp","img/m3d/skin_work.webp","img/m3d/skin_trip.webp","img/m3d/skin_gimbap.webp","img/m3d/skin_katsu.webp","img/m3d/skin_bibim.webp","img/m3d/skin_cheong.webp"];
const VOICE=["voice/accept.mp3", "voice/dislike.mp3", "voice/done.mp3", "voice/draw.mp3", "voice/hello.mp3", "voice/nag.mp3", "voice/quest.mp3", "voice/rankup.mp3", "voice/skin.mp3", "voice/survey.mp3", "voice/tclean.mp3", "voice/tdoc.mp3", "voice/tmin.mp3", "voice/tpaste.mp3", "voice/tpick.mp3", "voice/tplan.mp3", "voice/trep.mp3", "voice/trip.mp3", "voice/tsettle.mp3", "voice/vote.mp3", "voice/w0.mp3", "voice/w1.mp3", "voice/w10.mp3", "voice/w11.mp3", "voice/w2.mp3", "voice/w3.mp3", "voice/w4.mp3", "voice/w5.mp3", "voice/w6.mp3", "voice/w7.mp3", "voice/w8.mp3", "voice/w9.mp3", "voice/wheel.mp3"];
self.addEventListener('install',e=>{e.waitUntil(caches.open(V).then(c=>c.addAll(CORE).then(()=>c.addAll(VOICE).catch(()=>{}))).then(()=>self.skipWaiting()));});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==V).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));});
self.addEventListener('fetch',e=>{
  const r=e.request;if(r.method!=='GET')return;
  const u=new URL(r.url),same=u.origin===self.location.origin,font=/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname);
  if(!same&&!font)return;
  const fresh=same&&(r.mode==='navigate'||u.pathname.includes('/api/')||/\.(html|json|webmanifest)$/.test(u.pathname)||u.pathname.endsWith('/'));
  if(fresh){e.respondWith(fetch(r).then(res=>{if(res.ok){const cp=res.clone();caches.open(V).then(c=>c.put(r,cp));}return res;}).catch(()=>caches.match(r,{ignoreSearch:true}).then(m=>m||caches.match('index.html'))));return;}
  e.respondWith(caches.match(r).then(m=>m||fetch(r).then(res=>{if(res.ok||res.type==='opaque'){const cp=res.clone();caches.open(V).then(c=>c.put(r,cp));}return res;})));
});
