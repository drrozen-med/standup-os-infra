import { handle } from "./logic.js";

// logic.js talks to a tiny key-value interface (get(key, "json"), put(key, text)); here it is backed by one D1 table.
const d1kv = (db) => ({
  async get(key) {
    const row = await db.prepare("SELECT v FROM kv WHERE k = ?").bind(key).first();
    return row ? JSON.parse(row.v) : null;
  },
  async put(key, value) {
    await db.prepare("INSERT INTO kv (k, v, updated_at) VALUES (?, ?, datetime('now')) ON CONFLICT(k) DO UPDATE SET v = excluded.v, updated_at = excluded.updated_at").bind(key, value).run();
  },
});

export default { fetch: (request, env) => handle(request, { ...env, KV: d1kv(env.DB) }) };
