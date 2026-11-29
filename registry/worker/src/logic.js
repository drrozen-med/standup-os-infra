// Free-model registry API as a Cloudflare Worker. Same behaviour as registry/free_models.py (the local API).
// Storage: one row "register" (the register, published by `free_models.py publish`) and one key "state" (cooldowns + counters), in D1 behind a tiny get/put interface (index.js).
// Consumption: one read for the register and one for the state per request; one write only when an agent reports. Free plan limits: 100k requests/day,
// 5M D1 rows read/day, 100k rows written/day: far above what a handful of agents need.
export const HARNESSES = ["pi", "opencode"];
const RATE_RE = /429|rate.?limit|usage limit|quota|too many requests|retry(ing)? in/i;
const STATUS_ORDER = { active: 0, unverified: 1, degraded: 2 };
const json = (code, body) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });

export function candidates(reg, state, harness, { exclude = [], minContext = 0, includeCooling = false, statuses = ["active", "unverified", "degraded"], now } = {}) {
  const t = now ?? Math.floor(Date.now() / 1000);
  const out = [];
  for (const e of reg.models || []) {
    if (harness && !(e.harnesses || []).includes(harness)) continue;
    if (e.status === "removed" || !statuses.includes(e.status) || exclude.includes(e.id)) continue;
    if (minContext && (e.context || 0) < minContext) continue;
    const until = harness ? ((state.cooldown || {})[`${e.id}|${harness}`] || 0) : 0;
    const cd = until > t ? until : 0;
    if (cd && !includeCooling) continue;
    out.push({ e, cd, k: [STATUS_ORDER[e.status] ?? 3, e.rank ?? 100, -((state.ok || {})[e.id] || 0), e.id] });
  }
  out.sort((a, b) => { for (let i = 0; i < 4; i++) { if (a.k[i] < b.k[i]) return -1; if (a.k[i] > b.k[i]) return 1; } return 0; });
  return out.map(({ e, cd }) => [e, cd]);
}

export function nextModel(reg, state, harness, opts = {}) {
  const c = candidates(reg, state, harness, opts);
  const t = opts.now ?? Math.floor(Date.now() / 1000);
  if (!c.length) {
    const soon = candidates(reg, state, harness, { ...opts, includeCooling: true }).map(([, cd]) => cd).filter(Boolean);
    return [null, soon.length ? Math.max(0, Math.min(...soon) - t) : null];
  }
  const [e] = c[0];
  return [{ model: e.id, harness, status: e.status, context: e.context ?? null,
            command: harness === "pi" ? `pi --model ${e.id}` : `opencode --model ${e.id}`,
            restrictions: e.restrictions || [], alternatives: c.slice(1, 4).map(([x]) => x.id) }, null];
}

export function applyReport(state, id, harness, ok, error = "", retryAfterS = null, now) {
  const t = now ?? Math.floor(Date.now() / 1000);
  state.cooldown ||= {}; state.fails ||= {}; state.ok ||= {};
  for (const [k, u] of Object.entries(state.cooldown)) if (u <= t) delete state.cooldown[k];
  const key = `${id}|${harness}`;
  if (ok) {
    delete state.cooldown[key]; delete state.fails[key];
    state.ok[id] = Math.min((state.ok[id] || 0) + 1, 1000);
  } else {
    state.fails[key] = [...(state.fails[key] || []).filter((x) => t - x <= 600), t];
    let secs = 0;
    if (retryAfterS || RATE_RE.test(String(error))) secs = Number(retryAfterS || 1800);
    else if (state.fails[key].length >= 2) secs = 900;
    if (secs) state.cooldown[key] = t + secs;
  }
  return { cooling_until: state.cooldown[key] || 0 };
}

const view = (e, cd = 0) => ({ id: e.id, provider: e.provider, harnesses: e.harnesses, context: e.context, max_output: e.max_output, status: e.status,
  rank: e.rank, restrictions: e.restrictions, notes: e.notes, verified: e.verified, last_seen: e.last_seen, cooling_until: cd || null });

const FREE_ID = /(?:^|[^a-z0-9])free(?:$|[^a-z0-9])/i;   // same rule as is_free() in free_models.py
const MAX_MODELS = 500, MAX_BODY = 512 * 1024, MAX_RETRY_S = 86400;

async function sha(text) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
}

async function authorised(request, secret) {   // constant-time: compare SHA-256 digests byte by byte without early exit
  const h = request.headers.get("authorization") || "";
  if (!secret) return false;
  const [a, b] = [await sha(h), await sha(`Bearer ${secret}`)];
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function readJson(request) {
  const text = await request.text();
  if (text.length > MAX_BODY) return [null, "body too large"];
  try { const v = JSON.parse(text); return v && typeof v === "object" && !Array.isArray(v) ? [v, null] : [null, "body must be a JSON object"]; } catch { return [null, "body must be JSON"]; }
}

export function validateRegister(reg) {
  if (!Array.isArray(reg.models) || !reg.models.length) return "register needs a non-empty models array";
  if (reg.models.length > MAX_MODELS) return `at most ${MAX_MODELS} models`;
  for (const m of reg.models) {
    if (!m || typeof m !== "object" || typeof m.id !== "string" || !m.id || m.id.length > 200 || !Array.isArray(m.harnesses) || m.harnesses.some((h) => !HARNESSES.includes(h))) return "every model needs a string id and harnesses from pi, opencode";
    if (m.tier !== "free" || !FREE_ID.test(m.id)) return `only free-tier models may be published (${String(m.id).slice(0, 60)})`;
  }
  return null;
}

export async function handle(request, env, now) {
  const url = new URL(request.url);
  const path = url.pathname;
  if (path === "/healthz") {
    const reg = (await env.KV.get("register", "json")) || { models: [] };
    return json(200, { ok: true, models: (reg.models || []).length, register_generated_at: reg.generated_at || null });
  }
  const isAdmin = path === "/v1/admin/register";
  if (!(await authorised(request, isAdmin ? env.ADMIN_TOKEN : env.API_TOKEN))) return json(401, { error: "missing or wrong bearer token" });

  if (isAdmin) {
    if (request.method !== "POST") return json(405, { error: "POST the register JSON" });
    const [reg, why] = await readJson(request);
    if (why) return json(400, { error: why });
    const bad = validateRegister(reg);
    if (bad) return json(400, { error: bad });
    try { await env.KV.put("register", JSON.stringify(reg)); } catch (err) { return json(502, { error: "KV write failed", detail: String(err && err.message || err).slice(0, 200) }); }
    return json(200, { stored: reg.models.length, generated_at: reg.generated_at || null });
  }

  const q = url.searchParams;
  const harness = q.get("harness") || "";
  if (harness && !HARNESSES.includes(harness)) return json(400, { error: `harness must be one of ${HARNESSES}` });
  const exclude = (q.get("exclude") || "").split(",").filter(Boolean);
  const minContext = Number(q.get("min_context") || 0);
  if (!Number.isInteger(minContext) || minContext < 0) return json(400, { error: "min_context must be an integer" });
  const reg = (await env.KV.get("register", "json")) || { models: [] };
  const state = (await env.KV.get("state", "json")) || {};
  const t = now ?? Math.floor(Date.now() / 1000);
  const base = { exclude, minContext, now: t };

  if (request.method === "GET" && path === "/v1/free-models") {
    const st = q.get("status");
    const cs = candidates(reg, state, harness, { ...base, includeCooling: true, statuses: st ? [st] : ["active", "unverified", "degraded", "removed"] });
    return json(200, { models: cs.map(([e, cd]) => view(e, cd)), count: cs.length });
  }
  if (request.method === "GET" && path === "/v1/free-models/chain") {
    if (!harness) return json(400, { error: "harness is required" });
    return json(200, { harness, chain: candidates(reg, state, harness, base).map(([e]) => e.id) });
  }
  if (request.method === "GET" && path === "/v1/free-models/next") {
    if (!harness) return json(400, { error: "harness is required" });
    const [res, wait] = nextModel(reg, state, harness, base);
    return res ? json(200, res) : json(404, { error: "no free model available", retry_after_s: wait });
  }
  if (request.method === "GET" && path === "/v1/free-models/get") {
    const e = (reg.models || []).find((m) => m.id === q.get("id"));
    if (!e) return json(404, { error: "unknown model" });
    return json(200, view(e, ((state.cooldown || {})[`${e.id}|${harness || "pi"}`] || 0) > t ? state.cooldown[`${e.id}|${harness || "pi"}`] : 0));
  }
  if (request.method === "POST" && path === "/v1/free-models/report") {
    const [body, why] = await readJson(request);
    if (why) return json(400, { error: why });
    if (!HARNESSES.includes(body.harness) || !(reg.models || []).some((m) => m.id === body.id)) return json(400, { error: "id must be a registered model and harness pi or opencode" });
    let retry = null;
    if (body.retry_after_s !== undefined && body.retry_after_s !== null) {
      retry = Number(body.retry_after_s);
      if (!Number.isFinite(retry) || retry <= 0 || retry > MAX_RETRY_S) return json(400, { error: `retry_after_s must be a number between 1 and ${MAX_RETRY_S}` });
    }
    const res = applyReport(state, body.id, body.harness, !!body.ok, String(body.error || ""), retry, t);
    try { await env.KV.put("state", JSON.stringify(state)); } catch { /* a lost report is corrected by the next one */ }
    return json(200, res);
  }
  return json(404, { error: "not found" });
}
