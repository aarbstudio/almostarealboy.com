// Keeps the app shell and the still-locked files on the phone, so it opens without a signal. Never stores anything unlocked.
const C='studio-v1',SHELL=['./','preview.html','figtree.woff2','manifest.webmanifest','icon-192.png','../backlog/config.json'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x.startsWith('studio-')&&x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{const r=e.request,u=new URL(r.url);if(r.method!=='GET')return;
 const mine=u.origin===location.origin&&(u.pathname.startsWith('/studio/')||u.pathname==='/backlog/config.json'),live=u.href.startsWith('https://raw.githubusercontent.com/aarbstudio/almostarealboy.com/studio-data/');if(!mine&&!live)return;
 const save=async n=>{if(n.ok)await(await caches.open(C)).put(r.url.split('?')[0],n.clone());return n},old=()=>caches.match(r.url.split('?')[0]);
 e.respondWith(u.pathname.includes('/assets/')?old().then(o=>o||fetch(r).then(save)):fetch(r).then(save).catch(async()=>await old()||Response.error()))});
