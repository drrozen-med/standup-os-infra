# Free model register and API

One source of truth for the free AI models our agents run on. `free-models.json` is rewritten by `probe` from the **live**
catalogs of Pi and opencode (never from memory), `free_models.py serve` puts a small local API on top, and agents use the
API to pick the next free model and to report failures so everyone else skips a rate-limited model for a while.

No paid model is ever listed: a model is in the register only if its id names a free tier (`...-free`, `...:free`, `free/...`).

## Deployed (Cloudflare Worker)

The API runs as a Cloudflare Worker, so every agent on every machine can reach it: **`https://free-models-registry.nursebridge-admin.workers.dev`**
(account nursebridge.app, code in `registry/worker/`, storage = one D1 table with two rows: the register and the state).

- Agents authenticate with `Authorization: Bearer $FREE_MODELS_API_TOKEN`; the register is published with `FREE_MODELS_ADMIN_TOKEN`. Both, and
  `FREE_MODELS_API_URL`, are in Doppler `shared-marketing/prd`. `/healthz` is open.
- The Worker cannot run the probe (it needs the local Pi and opencode CLIs), so `probe` runs on the Mac every 6 hours and then `publish` pushes the
  register to the Worker. The Worker refuses anything that is not free-tier.
- Consumption: one D1 read per request for the register and one for the state, one write only when an agent reports. Free plan limits are 100k
  requests/day and 100k D1 rows written/day; a handful of agents use a tiny fraction. (KV was tried first and dropped: this account's free KV write quota
  was already used up for the day.)
- `python3 -m pytest registry/test_free_models.py` (local API) and `node --test registry/worker/test/logic.test.mjs` (Worker, 5 tests).

## What "active" means

A model must finish a real multi-step job: read a small broken project, run its tests, edit the code and rerun until they pass. The probe
checks the result itself. A one-line reply, a catalog listing, an agent's success report or a pass older than 14 days does not count.
Candidates run only inside the macOS sandbox runner of the `free-models` skill (`~/.claude/skills/free-models/free-run`, or
`FREE_MODELS_RUNNER`); without it the test is skipped. The fence has no logins, so models that need one (`opencode-go/...`, `openrouter/...`)
and Pi-only models cannot be proven this way and stay `unverified`. The 6-hourly probe does not run the test. A weekly job (Sunday 10:00) runs `probe --smoke --all`, writes the 4 best passing models\nto the skill's `models.txt` (`skill-list`; left as it was if nothing passes) and publishes.

## Run

```bash
python3 registry/free_models.py probe             # refresh the register from the live catalogs (about 2 s)
python3 registry/free_models.py probe --smoke     # ... and run the task test on the ranked opencode models (fenced, slow, uses free quota)
python3 registry/free_models.py show              # print it
python3 registry/free_models.py serve             # API on http://127.0.0.1:8097
python3 registry/free_models.py chain --harness pi
python3 registry/free_models.py next --harness pi --exclude opencode-go/beam-free
python3 -m pytest registry/test_free_models.py    
```

`registry/install-launchd.sh [--with-local-server]` installs the 6-hourly probe-and-publish job for this checkout (it fills in the repo path and the Pi/opencode locations); the local server job is optional because the Worker is the shared API.

## API (the local server and the Worker share it; the Worker needs `Authorization: Bearer $FREE_MODELS_API_TOKEN` on everything except `/healthz`)

| Call | Meaning |
|---|---|
| `GET /healthz` | alive, model count, when the register was generated |
| `GET /v1/free-models?harness=pi&status=active&min_context=262144` | the register, filtered; each row shows `cooling_until` (the Worker always includes cooling models here) |
| `GET /v1/free-models/chain?harness=pi&exclude=a,b&min_context=N` | the ordered fallback chain right now (cooling and removed models left out) |
| `GET /v1/free-models/next?harness=pi&exclude=a,b&min_context=N` | the single next model: `{model, command, alternatives, restrictions}`; `404 {retry_after_s}` when every model is cooling |
| `GET /v1/free-models/get?id=opencode-go/beam-free` | one model |
| `POST /v1/free-models/report` `{"id","harness","ok":false,"error":"429 ...","retry_after_s":600}` | tell the API how a call went |
| `POST /v1/free-models/probe` | local server only: refresh from the live catalogs in the background (409 while one is running) |

Order = status (active, then unverified, then degraded), then `rank` (lower first, curated in `SEED`), then recent successes.
Cooldowns: a rate-limit error (429, usage limit, quota) = 30 min, or `retry_after_s` (1 to 86400 s); two failures within 10 minutes with no success in between = 15 min;
a success clears it. Per model and per harness. The local server keeps them in `~/.free-models/state.json`, the Worker in D1, so the two do not share cooldowns.
The Worker accepts a published register only if every model is `tier: free`, has a free-looking id and known harnesses (max 500 models, 512 KB).

## Fallback logic in an agent (pattern)

```python
import json, urllib.request
import os
API = os.environ.get("FREE_MODELS_API_URL", "http://127.0.0.1:8097")          # the Worker, or the local server
H = {"Authorization": "Bearer " + os.environ.get("FREE_MODELS_API_TOKEN", ""), "User-Agent": "free-models-client/1"}
def get(p): return json.load(urllib.request.urlopen(urllib.request.Request(API + p, headers=H), timeout=5))
def post(p, b): return json.load(urllib.request.urlopen(urllib.request.Request(API + p, json.dumps(b).encode(), {**H, "Content-Type": "application/json"}), timeout=5))

tried = []
while True:
    try:
        pick = get(f"/v1/free-models/next?harness=pi&min_context=200000&exclude={','.join(tried)}")
    except urllib.error.HTTPError as e:          # 404: every free model is cooling
        wait = json.load(e).get("retry_after_s") or 600
        break                                     # sleep `wait`, then try again; never fall back to a paid model
    ok, err = run_agent_turn(model=pick["model"])   # your call
    post("/v1/free-models/report", {"id": pick["model"], "harness": "pi", "ok": ok, "error": err})
    if ok: break
    tried.append(pick["model"])
```

## Fields

`id` (`provider/model`), `harnesses` (`pi`, `opencode`), `context`, `max_output`, `features`, `restrictions` (for example Iceman trains on request
data), `notes`, `rank`, `status` (`active` passed the task test in the last 14 days, `unverified` no current proof, `degraded` failed the task test,
`removed` gone from both catalogs), `verified` (per harness: when, ok, detail, latency), `first_seen`, `last_seen`.

## What this replaces

The scattered lists (`docs/free-models.md` on the run-residency feature branches, `FREE_MODEL_AUDIT.md` in boardsBridge, the old
`OPENCODE_FREE_MODELS_REGISTER.md`, `~/.outsourcerer/models.json`, hard-coded chains in the supervisor). Add or re-rank a model by editing
`SEED` in `free_models.py` (rank, restrictions, notes) and re-running `probe`; do not keep another list.
