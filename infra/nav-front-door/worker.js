// Front door for the navigator link. Passes everything through to the tunnel; when the Mac is
// asleep, offline or reconnecting (Cloudflare 502/530/1033, or an origin error), shows a calm
// "reconnecting" page that retries on its own and drops into the real page the moment it is back.
const PAGE = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Reconnecting</title>
<style>:root{color-scheme:light dark}body{font:18px/1.5 system-ui;display:grid;place-items:center;min-height:100vh;margin:0;padding:24px;text-align:center}
.d{width:14px;height:14px;border-radius:50%;background:#e8a317;margin:0 auto 18px;animation:p 1.2s infinite}@keyframes p{50%{opacity:.25}}
small{opacity:.65}</style>
<div><div class=d></div><h2>Your Mac is reconnecting</h2>
<p>It is asleep or out of mobile cover. This page opens by itself when it is back.</p>
<small id=s>Checking every 8 seconds</small></div>
<script>setInterval(async()=>{try{const r=await fetch(location.href,{cache:'no-store',headers:{'x-probe':'1'}});
if(r.status<500){location.reload()}}catch(e){}},8000)</script>`;

export default {
  async fetch(request) {
    let res;
    try { res = await fetch(request); } catch (e) { res = null; }
    const down = !res || [502, 503, 504, 520, 521, 522, 523, 524, 530].includes(res.status);
    if (!down) return res;
    if (request.headers.get("x-probe")) return new Response("down", { status: 503 });
    return new Response(PAGE, { status: 503, headers: { "content-type": "text/html;charset=utf-8", "cache-control": "no-store", "retry-after": "10" } });
  },
};
