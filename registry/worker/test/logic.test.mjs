import test from "node:test";
import assert from "node:assert/strict";
import { handle, candidates, nextModel, applyReport } from "../src/logic.js";

const e = (id, rank, harnesses = ["pi", "opencode"], status = "active", context = 262100) => ({ id, provider: id.split("/")[0], harnesses, context, rank, status, tier: "free", restrictions: [] });
const reg = { generated_at: "x", models: [e("opencode-go/iceman-contributor-free", 10), e("opencode-go/beam-free", 20, ["pi", "opencode"], "active", 1000000),
  e("opencode/nemotron-3.5-lightning-free", 35, ["opencode"], "active", null), e("openrouter/x/old:free", 60, ["pi"], "removed")] };
const fakeKV = (init = {}) => { const m = { ...init }; return { get: async (k) => (k in m ? JSON.parse(m[k]) : null), put: async (k, v) => { m[k] = v; }, m }; };
const env = (kv) => ({ KV: kv, API_TOKEN: "agent", ADMIN_TOKEN: "admin" });
const call = (kv, path, { method = "GET", body, token = "agent" } = {}) =>
  handle(new Request("https://x" + path, { method, headers: { authorization: `Bearer ${token}` }, body: body ? JSON.stringify(body) : undefined }), env(kv), 1000);

test("rank order, harness filter, exclude, min_context, removed", () => {
  const ids = (o) => candidates(reg, {}, "pi", o).map(([x]) => x.id);
  assert.deepEqual(ids({}), ["opencode-go/iceman-contributor-free", "opencode-go/beam-free"]);
  assert.deepEqual(ids({ exclude: ["opencode-go/iceman-contributor-free"] }), ["opencode-go/beam-free"]);
  assert.deepEqual(ids({ minContext: 500000 }), ["opencode-go/beam-free"]);
});

test("rate limit cools down per harness, success clears", () => {
  const st = {};
  applyReport(st, "opencode-go/iceman-contributor-free", "pi", false, "429 Rate limit", null, 1000);
  assert.equal(nextModel(reg, st, "pi", { now: 1000 })[0].model, "opencode-go/beam-free");
  assert.equal(nextModel(reg, st, "opencode", { now: 1000 })[0].model, "opencode-go/iceman-contributor-free");
  applyReport(st, "opencode-go/iceman-contributor-free", "pi", true, "", null, 1001);
  assert.equal(nextModel(reg, st, "pi", { now: 1001 })[0].model, "opencode-go/iceman-contributor-free");
});

test("two plain failures cool down, one does not; all cooling gives retry_after", () => {
  const st = {};
  applyReport(st, "opencode-go/beam-free", "pi", false, "boom", null, 1000);
  assert.deepEqual(st.cooldown, {});
  applyReport(st, "opencode-go/beam-free", "pi", false, "boom", null, 1010);
  assert.ok(st.cooldown["opencode-go/beam-free|pi"] > 1010);
  for (const m of ["opencode-go/iceman-contributor-free", "opencode-go/beam-free"]) applyReport(st, m, "pi", false, "429", 120, 1000);
  const [res, wait] = nextModel(reg, st, "pi", { now: 1000 });
  assert.equal(res, null);
  assert.ok(wait > 0 && wait <= 120);
});

test("API: auth, next, report, validation, publish", async () => {
  const kv = fakeKV({ register: JSON.stringify(reg) });
  assert.equal((await call(kv, "/v1/free-models/next?harness=pi", { token: "nope" })).status, 401);
  assert.equal((await (await handle(new Request("https://x/healthz"), env(kv), 1000)).json()).models, 4);
  assert.equal((await (await call(kv, "/v1/free-models/next?harness=pi")).json()).model, "opencode-go/iceman-contributor-free");
  assert.equal((await call(kv, "/v1/free-models/report", { method: "POST", body: { id: "opencode-go/iceman-contributor-free", harness: "pi", ok: false, error: "429" } })).status, 200);
  assert.equal((await (await call(kv, "/v1/free-models/next?harness=pi")).json()).model, "opencode-go/beam-free");
  assert.equal((await call(kv, "/v1/free-models/next?harness=pi&exclude=opencode-go/beam-free")).status, 404);
  assert.equal((await call(kv, "/v1/free-models/next")).status, 400);
  assert.equal((await call(kv, "/v1/free-models/next?harness=devin")).status, 400);
  assert.equal((await call(kv, "/v1/free-models/report", { method: "POST", body: { id: "nope/none", harness: "pi", ok: false } })).status, 400);
  // publishing needs the admin token, validates, and refuses non-free
  assert.equal((await call(kv, "/v1/admin/register", { method: "POST", body: reg })).status, 401);
  assert.equal((await call(kv, "/v1/admin/register", { method: "POST", token: "admin", body: { models: [] } })).status, 400);
  const paid = { models: [{ ...e("x/paid", 1), tier: "paid" }] };
  assert.equal((await call(kv, "/v1/admin/register", { method: "POST", token: "admin", body: paid })).status, 400);
  assert.equal((await call(kv, "/v1/admin/register", { method: "POST", token: "admin", body: reg })).status, 200);
});
