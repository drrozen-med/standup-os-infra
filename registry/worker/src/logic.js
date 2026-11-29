// Free-model registry API as a Cloudflare Worker. Same behaviour as registry/free_models.py (the local API).
// Storage: one KV key "register" (the register, published by `free_models.py publish`) and one key "state" (cooldowns + counters).
// Consumption: one KV read per request for the register and one for the state; one KV write only when an agent reports a failure or a success
// that clears a cooldown. Free plan limits: 100k requests/day, 100k KV reads/day, 1k KV writes/day: far above what a handful of agents need.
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

function authorised(request, secret) {
  const h = request.headers.get("authorization") || "";
  return !!secret && h === `Bearer ${secret}`;
}

export async function handle(request, env, now) {
  const url = new URL(request.url);
  const path = url.pathname;
  if (path === "/healthz") {
    const reg = (await env.KV.get("register", "json")) || { models: [] };
    return json(200, { ok: true, models: (reg.models || []).length, register_generated_at: reg.generated_at || null });
  }
  const isAdmin = path === "/v1/admin/register";
  if (!authorised(request, isAdmin ? env.ADMIN_TOKEN : env.API_TOKEN)) return json(401, { error: "missing or wrong bearer token" });

  if (isAdmin) {
    if (request.method !== "POST") return json(405, { error: "POST the register JSON" });
    let reg;
    try { reg = await request.json(); } catch { return json(400, { error: "body must be JSON" }); }
    if (!reg || !Array.isArray(reg.models) || !reg.models.length || reg.models.some((m) => !m.id || !Array.isArray(m.harnesses))) return json(400, { error: "register needs a non-empty models array with id and harnesses" });
    if (reg.models.some((m) => m.tier && m.tier !== "free")) return json(400, { error: "only free-tier models may be published" });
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
    let body;
    try { body = await request.json(); } catch { return json(400, { error: "body must be JSON" }); }
    if (!HARNESSES.includes(body.harness) || !(reg.models || []).some((m) => m.id === body.id)) return json(400, { error: "id must be a registered model and harness pi or opencode" });
    const res = applyReport(state, body.id, body.harness, !!body.ok, body.error || "", body.retry_after_s || null, t);
    try { await env.KV.put("state", JSON.stringify(state)); } catch { /* KV allows one write per second per key: a lost report is retried by the next one */ }
    return json(200, res);
  }
  return json(404, { error: "not found" });
}
