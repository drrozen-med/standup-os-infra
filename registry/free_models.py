#!/usr/bin/env python3
"""free_models.py - the single source of truth for free AI models, and the API on top of it.

Why: free models appear, disappear and rate-limit constantly, and our agents run on them. One register (registry/free-models.json,
rewritten by `probe` from the LIVE catalogs of Pi and opencode, never from memory) plus one small local API that agents ask
for "the next free model to try", and tell when one fails so everyone else skips it for a while.

  python3 registry/free_models.py probe [--smoke] [--ids a,b] [--all]   # rebuild the register from live catalogs (+ the fenced task test)
  python3 registry/free_models.py show [--harness pi|opencode]            # print the register
  python3 registry/free_models.py chain --harness pi                      # the ordered fallback chain right now
  python3 registry/free_models.py next --harness pi [--exclude a,b]       # the single next model to try
  python3 registry/free_models.py skill-list [--out FILE]                 # write the passing models for the free-models skill
  python3 registry/free_models.py serve [--port 8097]                     # the API on 127.0.0.1
  python3 registry/free_models.py publish                                 # push the register to the Cloudflare Worker (env FREE_MODELS_API_URL, FREE_MODELS_ADMIN_TOKEN)

API (local only, JSON):
  GET  /healthz
  GET  /v1/free-models?harness=&status=&min_context=&include_cooling=1
  GET  /v1/free-models/chain?harness=pi&exclude=a,b&min_context=262144
  GET  /v1/free-models/next?harness=pi&exclude=a,b&min_context=262144     -> {model, alternatives, command} or 404 {retry_after_s}
  GET  /v1/free-models/get?id=opencode-go/beam-free
  POST /v1/free-models/report   {"id","harness","ok":false,"error":"429 rate limit","retry_after_s":600}
  POST /v1/free-models/probe    (refreshes the register from the live catalogs in the background; no smoke tests)

"active" means: passed a real multi-step tool-using task (fix a bug, checked by running tests) within the last 14 days. A catalog listing,
a one-line reply or an old report does not count. Candidate models run ONLY inside the macOS sandbox runner of the free-models skill
(FREE_MODELS_RUNNER, default ~/.claude/skills/free-models/free-run). It runs opencode only, so Pi alone never makes a model active.

A model is a candidate only if: not removed, supports the harness, not in cooldown, not excluded, big enough. Order = rank, then
recent successes. Cooldowns come from agents' reports (rate limit = 30 min, two failures in 10 min = 15 min) and live in
~/.free-models/state.json, not in git. No paid model is ever in the register.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, threading, time, urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTER = Path(os.environ.get("FREE_MODELS_REGISTER") or HERE / "free-models.json")
HOME = Path(os.environ.get("FREE_MODELS_HOME") or Path.home() / ".free-models")
STATE = HOME / "state.json"
PI_BIN = os.environ.get("PI_BIN") or shutil.which("pi") or str(Path.home() / ".nvm/versions/node/v22.22.0/bin/pi")
OC_BIN = os.environ.get("OPENCODE_BIN") or shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
HARNESSES = ("pi", "opencode")
RUNNER = Path(os.environ.get("FREE_MODELS_RUNNER") or Path.home() / ".claude/skills/free-models/free-run")
SKILL_LIST = RUNNER.parent / "models.txt"      # what the free-models skill tries, in order
PASS_TTL_S = 14 * 86400          # free models change under the same name: an older pass is no longer proof
DEFAULT_PORT = 8097
RATE_RE = re.compile(r"429|rate.?limit|usage limit|quota|too many requests|retry(ing)? in", re.I)
LOCK = threading.RLock()
PROBING = threading.Lock()

# Curated knowledge the catalogs cannot give: quality order (rank, lower = try first), restrictions, notes.
SEED = {
    "opencode/deepseek-v4.1-flash-free": {"rank": 12, "restrictions": [], "notes": ""},
    "opencode/nemotron-3.5-super-vl-free": {"rank": 14, "restrictions": [], "notes": ""},
    "opencode/mimo-v2.6-flash-free": {"rank": 16, "restrictions": [], "notes": ""},
    "opencode-go/iceman-contributor-free": {"rank": 10, "restrictions": ["trains on request data: the workspace privacy setting must allow paid endpoints that train on request data"],
                                            "notes": "Strongest general free model we run on; 262K context."},
    "opencode-go/beam-free": {"rank": 20, "restrictions": ["blocked in some regions (Russia, China, Iran, Cuba and others)"], "notes": "1M context, sparse MoE; the Pi fallback."},
    "opencode-go/hy4-flash-free": {"rank": 30, "restrictions": [], "notes": "1M context, image understanding."},
    "opencode/nemotron-3.5-lightning-free": {"rank": 35, "restrictions": [], "notes": "Fast; good for mechanical tasks."},
    "opencode-go/hungerg-free": {"rank": 40, "restrictions": [], "notes": "1M context, images and video; free for a limited time."},
    "opencode/beam-free": {"rank": 45, "restrictions": [], "notes": "Zen route of Beam."},
    "opencode/iceman-free": {"rank": 46, "restrictions": [], "notes": "Zen route of Iceman."},
    "opencode-go/longcat-2.5-free": {"rank": 50, "restrictions": [], "notes": ""},
    "openrouter/nvidia/nemotron-3.5-lightning:free": {"rank": 60, "restrictions": [], "notes": "The only OpenRouter free model verified in Pi on 2026-11-24."},
}


# ---- small helpers ---------------------------------------------------------------------------------------------------------
def now():
    return int(time.time())


def iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts or now()))


def is_free(model_id):
    """True for ids that name a free tier: beam-free, ...:free, free/glm... (never matches 'freebuff' or 'carefree')."""
    return bool(re.search(r"(?<![a-z0-9])free(?![a-z0-9])", model_id.lower()))


def parse_tokens(text):
    t = str(text).strip().upper()
    m = re.fullmatch(r"([\d.]+)([KM]?)", t)
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "K": 1000, "M": 1000000}[m.group(2)])


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=1, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def load_register():
    if REGISTER.exists():
        return json.loads(REGISTER.read_text())
    return {"version": 1, "generated_at": None, "models": []}


def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text())
        except ValueError:
            pass
    return {"reports": [], "cooldown": {}}


# ---- live catalogs ---------------------------------------------------------------------------------------------------------
def pi_catalog():
    """-> {id: {provider, model, context, max_output, thinking, images}} for FREE models Pi can run."""
    r = subprocess.run([PI_BIN, "--list-models"], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 and "provider " not in r.stdout:
        raise RuntimeError(f"pi --list-models exited {r.returncode}")
    out, rows = {}, False
    for line in r.stdout.splitlines():
        if line.startswith("provider "):
            rows = True
            continue
        if not rows or not line.strip():
            continue
        cols = re.split(r"\s{2,}", line.strip())
        if len(cols) < 6:
            continue
        provider, model, ctx, mx, thinking, images = cols[:6]
        mid = f"{provider}/{model}"
        if is_free(mid):
            out[mid] = {"provider": provider, "model": model, "context": parse_tokens(ctx), "max_output": parse_tokens(mx),
                        "thinking": thinking == "yes", "images": images == "yes"}
    return out


def opencode_catalog():
    r = subprocess.run([OC_BIN, "models", "--standalone"], capture_output=True, text=True, timeout=180)
    if r.returncode != 0 and not r.stdout.strip():
        raise RuntimeError(f"opencode models exited {r.returncode}")
    out = {}
    for line in r.stdout.splitlines():
        mid = line.strip()
        if "/" in mid and is_free(mid):
            provider, model = mid.split("/", 1)
            out[mid] = {"provider": provider, "model": model}
    return out


def merge(reg, pi, oc, seen_pi=True, seen_oc=True, at=None):
    """Fold the live catalogs into the register: curated fields survive, facts are refreshed, vanished models become removed."""
    at = at or iso()
    by_id = {m["id"]: m for m in reg.get("models", [])}
    live = {}
    for mid, v in pi.items():
        live.setdefault(mid, {"harnesses": set(), **v})["harnesses"].add("pi")
        live[mid].update({k: v[k] for k in ("context", "max_output", "thinking", "images")})
    for mid, v in oc.items():
        live.setdefault(mid, {"harnesses": set(), "provider": v["provider"], "model": v["model"]})["harnesses"].add("opencode")
    for mid, v in live.items():
        e = by_id.get(mid)
        if not e:
            e = {"id": mid, "provider": v["provider"], "model": v["model"], "tier": "free", "context": None, "max_output": None,
                 "features": {"thinking": False, "images": False}, "restrictions": [], "notes": "", "rank": 100,
                 "status": "unverified", "first_seen": at, "verified": {}}
            by_id[mid] = e
        e.update(SEED.get(mid, {}))
        hs = set(v["harnesses"])
        if not seen_pi and "pi" in e.get("harnesses", []):
            hs.add("pi")          # the Pi catalog could not be read this time: do not forget what we knew
        if not seen_oc and "opencode" in e.get("harnesses", []):
            hs.add("opencode")
        e["harnesses"] = sorted(hs)
        if v.get("context"):
            e["context"], e["max_output"] = v["context"], v.get("max_output")
        if "thinking" in v:
            e["features"] = {"thinking": v["thinking"], "images": v["images"]}
        e["last_seen"] = at
        if e["status"] == "removed" and not e.get("deprecated"):
            e["status"] = "unverified"       # back in the catalog; a provider-deprecated model (HTTP 410) stays removed
    if seen_pi and seen_oc:  # only call a model removed when BOTH live catalogs were read successfully
        for mid, e in by_id.items():
            if mid not in live:
                e["status"] = "removed"
    for e in by_id.values():
        settle(e)
    reg["models"] = sorted(by_id.values(), key=lambda m: (m.get("rank", 100), m["id"]))
    reg["generated_at"] = at
    reg["version"] = 1
    return reg


# ---- task test -------------------------------------------------------------------------------------------------------------
# The same job as the free-models skill's check.py: a small repo with two real bugs; the model must read, run, edit and rerun.
TASK = "The tests in this folder fail. Run `python3 -m unittest`, fix the code in shop/ (do not change the tests), rerun until all pass, and report in two lines."
TASK_TESTS = """import unittest
from shop.money import to_cents
from shop.cart import total

class T(unittest.TestCase):
    def test_cents(self):
        self.assertEqual(to_cents('12.5'), 1250)
        self.assertEqual(to_cents('$1,200.05'), 120005)
        self.assertEqual(to_cents('0.29'), 29)
    def test_total(self):
        self.assertEqual(total([('1.00', 3)]), 300)
        self.assertEqual(total([('0.05', 1)], 10), 5)
"""
TASK_FILES = {
    ".gitignore": "__pycache__/\n",
    "shop/__init__.py": "",
    "shop/money.py": """def to_cents(text):
    \"\"\"'12.5' -> 1250, '$1,200.05' -> 120005\"\"\"
    return int(float(text.replace('$', '')) * 100)
""",
    "shop/cart.py": """from shop.money import to_cents

def total(items, discount_percent=0):
    \"\"\"items: list of (price_text, qty). Discount applies once to the whole cart, rounded half up. Returns cents.\"\"\"
    s = 0
    for price, qty in items:
        s += to_cents(price)
    return int(s - s * discount_percent / 100)
""",
    "test_shop.py": TASK_TESTS,
}
# cwd goes LAST on the path, so a file the model adds cannot stand in for the standard library
VERIFY = """python3 -I -c "import sys, unittest; sys.path.append('.'); r = unittest.main(module='test_shop', exit=False, argv=['t']).result; sys.exit(not (r.testsRun == 2 and r.wasSuccessful()))" """


def make_task_repo(root):
    """-> a throwaway worktree holding the broken project (the runner refuses a main checkout)."""
    repo, wt = root / "repo", root / "work"
    for name, text in TASK_FILES.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git = ["git", "-C", str(repo), "-c", "user.name=probe", "-c", "user.email=probe@localhost", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"], ["worktree", "add", "-q", str(wt)]):
        subprocess.run(git + args, check=True, capture_output=True, timeout=60)
    return wt


def smoke(model_id, timeout=240):
    """Run the task on one model inside the fence. "inconclusive" = this run says nothing about the model."""
    HOME.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def result(ok, detail, rate_limited=False, inconclusive=False):
        return {"test": "task", "ok": ok, "detail": detail, "rate_limited": rate_limited, "inconclusive": inconclusive or rate_limited,
                "latency_s": round(time.time() - t0, 1)}

    with tempfile.TemporaryDirectory(prefix="smoke-", dir=HOME) as tmp:
        wt = make_task_repo(Path(tmp).resolve())
        try:
            r = subprocess.run([str(RUNNER), "-m", model_id, "-t", str(timeout), str(wt), TASK], capture_output=True, text=True, timeout=timeout + 60)
            if r.returncode != 0:
                text = (r.stdout or "") + (r.stderr or "")
                detail = re.sub(r"\s+", " ", text.strip())[-160:]
                if "== " not in r.stdout:                      # the runner stopped before any model ran
                    return result(False, "runner: " + detail, inconclusive=True)
                if "provider.no-route" in text:                # no login inside the fence, or the provider is not serving it
                    return result(False, "not available inside the fence (no login, or not being served)", inconclusive=True)
                return result(False, detail, rate_limited=bool(RATE_RE.search(text)), inconclusive="timed out after" in text)
            test_file = wt / "test_shop.py"
            if test_file.is_symlink() or test_file.read_text() != TASK_TESTS:
                return result(False, "changed the tests")
            v = subprocess.run([str(RUNNER), "-t", "60", "--exec", str(wt), VERIFY], capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            return result(False, "timeout", inconclusive=True)
        return result(v.returncode == 0, "ok" if v.returncode == 0 else "tests still fail")


def settle(e, t=None):
    """Status from evidence only: a recent task pass = active, a task failure = degraded, anything else = unverified."""
    if e.get("status") == "removed":
        return
    t = t or now()
    proof = [x for x in e.get("verified", {}).values() if x.get("test") == "task" and not x.get("inconclusive")]

    def fresh(x):
        try:
            return t - datetime.strptime(x["at"], "%Y-%m-%dT%H:%M:%S%z").timestamp() <= PASS_TTL_S
        except (KeyError, ValueError):
            return False

    if any(x.get("ok") and fresh(x) for x in proof):
        e["status"] = "active"
    elif any(not x.get("ok") for x in proof):
        e["status"] = "degraded"
    else:
        e["status"] = "unverified"


def run_smoke(reg, ids=None, all_models=False):
    if not RUNNER.is_file():
        print(f"no fenced runner at {RUNNER}: task test skipped (models are never run unfenced)", file=sys.stderr)
        return reg
    for e in reg["models"]:
        if e["status"] == "removed" or "opencode" not in e["harnesses"]:
            continue
        if ids is not None and e["id"] not in ids:
            continue
        if ids is None and not all_models and e.get("rank", 100) >= 100:
            continue
        res = smoke(e["id"])
        old = e.setdefault("verified", {}).get("opencode", {})
        if not (res["inconclusive"] and old.get("test") == "task" and not old.get("inconclusive")):   # a timeout or a 429 does not erase real evidence
            e["verified"]["opencode"] = {"at": iso(), **res}
        print(f"  {e['id']} {'PASS' if res['ok'] else 'skip' if res['inconclusive'] else 'FAIL'} {res['latency_s']}s {res['detail'][:80]}", flush=True)
        if "ModelDeprecated" in res["detail"]:
            e["status"], e["deprecated"] = "removed", True          # the provider says the model is deprecated (HTTP 410): never offer it again
        settle(e)
    return reg


def write_skill_list(reg, state, path, limit=4):
    """Write the best opencode models with a current pass. No pass at all = keep the old list: a stale list beats an empty one."""
    ids = [e["id"] for e, _ in candidates(reg, state, "opencode", include_cooling=True, statuses=("active",))][:limit]
    if not ids:
        print(f"no model has a current pass: {path} left as it was", file=sys.stderr)
        return []
    head = f"# Free models that fixed a real bug inside the fence. Best first. Written by registry/free_models.py, {iso()[:10]}.\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(head + "".join(i + "\n" for i in ids))
    os.replace(tmp, path)
    return ids


def probe(do_smoke=False, ids=None, all_models=False):
    with LOCK:
        reg = load_register()
        pi, oc, ok_pi, ok_oc = {}, {}, True, True
        try:
            pi = pi_catalog()
        except Exception as e:  # keep the old facts if a catalog cannot be read
            ok_pi = False
            print("pi catalog failed:", e, file=sys.stderr)
        try:
            oc = opencode_catalog()
        except Exception as e:
            ok_oc = False
            print("opencode catalog failed:", e, file=sys.stderr)
        if not ok_pi and not ok_oc:
            sys.exit("both catalogs failed: register left untouched")
        reg = merge(reg, pi, oc, seen_pi=ok_pi and bool(pi), seen_oc=ok_oc and bool(oc))
        if do_smoke:
            reg = run_smoke(reg, ids, all_models)
        atomic_write(REGISTER, reg)
        return reg


# ---- selection, reports, cooldowns -----------------------------------------------------------------------------------------
def cooling(state, mid, harness, t=None):
    until = state.get("cooldown", {}).get(f"{mid}|{harness}", 0)
    return until if until > (t or now()) else 0


def report(mid, harness, ok, error="", retry_after_s=None, state=None):
    """An agent tells us how a call went. A rate limit (or retry_after_s) cools the model down for that harness; two failures within 10 minutes
    with no success in between do too; a success clears everything. Same rules as the Worker (registry/worker/src/logic.js)."""
    own = state is None
    with LOCK:
        st = load_state() if own else state
        t = now()
        st["reports"] = (st.get("reports", []) + [{"id": mid, "harness": harness, "ok": bool(ok), "error": str(error)[:200], "at": t}])[-500:]
        cd, fails, oks = st.setdefault("cooldown", {}), st.setdefault("fails", {}), st.setdefault("ok", {})
        for k in [k for k, u in cd.items() if u <= t]:
            del cd[k]
        key = f"{mid}|{harness}"
        if ok:
            cd.pop(key, None)
            fails.pop(key, None)
            oks[mid] = min(oks.get(mid, 0) + 1, 1000)
        else:
            fails[key] = [x for x in fails.get(key, []) if t - x <= 600] + [t]
            secs = 0
            if retry_after_s or RATE_RE.search(str(error)):
                secs = int(retry_after_s or 1800)
            elif len(fails[key]) >= 2:
                secs = 900
            if secs:
                cd[key] = t + secs
        if own:
            atomic_write(STATE, st)
        return {"cooling_until": cd.get(key, 0)}


def candidates(reg, state, harness, exclude=(), min_context=0, include_cooling=False, statuses=("active", "unverified", "degraded")):
    t = now()
    recent_ok = state.get("ok", {})
    out = []
    for e in reg.get("models", []):
        if harness and harness not in e.get("harnesses", []):
            continue
        if e["status"] == "removed" or e["status"] not in statuses or e["id"] in exclude:
            continue
        if min_context and (e.get("context") or 0) < min_context:
            continue
        c = cooling(state, e["id"], harness or "", t) if harness else 0
        if c and not include_cooling:
            continue
        status_order = {"active": 0, "unverified": 1, "degraded": 2}[e["status"]]
        out.append((status_order, e.get("rank", 100), -recent_ok.get(e["id"], 0), e["id"], e, c))
    out.sort(key=lambda x: x[:4])
    return [(x[4], x[5]) for x in out]


def command_hint(mid, harness):
    return (f"pi --model {mid}" if harness == "pi" else f"opencode --model {mid}") if harness else ""


def next_model(reg, state, harness, exclude=(), min_context=0):
    c = candidates(reg, state, harness, exclude, min_context)
    if not c:
        soon = [cd for _, cd in candidates(reg, state, harness, exclude, min_context, include_cooling=True) if cd]
        return None, (max(0, min(soon) - now()) if soon else None)
    e = c[0][0]
    return {"model": e["id"], "harness": harness, "status": e["status"], "context": e.get("context"), "command": command_hint(e["id"], harness),
            "restrictions": e.get("restrictions", []),
            "alternatives": [x[0]["id"] for x in c[1:4]]}, None


# ---- HTTP API --------------------------------------------------------------------------------------------------------------
def view(e, cd=0):
    d = {k: e.get(k) for k in ("id", "provider", "harnesses", "context", "max_output", "status", "rank", "restrictions", "notes", "verified", "last_seen")}
    d["cooling_until"] = cd or None
    return d


class Handler(BaseHTTPRequestHandler):
    server_version = "free-models/1"

    def log_message(self, *a):
        pass

    def send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def params(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        g = lambda k, d="": (q.get(k) or [d])[0]
        harness = g("harness")
        if harness and harness not in HARNESSES:
            return None, f"harness must be one of {HARNESSES}"
        ex = tuple(x for x in g("exclude").split(",") if x)
        try:
            mc = int(g("min_context", "0") or 0)
        except ValueError:
            return None, "min_context must be an integer"
        return {"harness": harness, "exclude": ex, "min_context": mc, "status": g("status"), "include_cooling": g("include_cooling") == "1", "id": g("id")}, None

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            reg = load_register()
            return self.send(200, {"ok": True, "models": len(reg.get("models", [])), "register_generated_at": reg.get("generated_at")})
        p, err = self.params()
        if err:
            return self.send(400, {"error": err})
        with LOCK:
            reg, st = load_register(), load_state()
        if path == "/v1/free-models":
            statuses = (p["status"],) if p["status"] else ("active", "unverified", "degraded", "removed")
            cs = candidates(reg, st, p["harness"], p["exclude"], p["min_context"], p["include_cooling"] or True, statuses)
            return self.send(200, {"models": [view(e, cd) for e, cd in cs], "count": len(cs)})
        if path == "/v1/free-models/chain":
            if not p["harness"]:
                return self.send(400, {"error": "harness is required"})
            cs = candidates(reg, st, p["harness"], p["exclude"], p["min_context"])
            return self.send(200, {"harness": p["harness"], "chain": [e["id"] for e, _ in cs]})
        if path == "/v1/free-models/next":
            if not p["harness"]:
                return self.send(400, {"error": "harness is required"})
            res, wait = next_model(reg, st, p["harness"], p["exclude"], p["min_context"])
            if res:
                return self.send(200, res)
            return self.send(404, {"error": "no free model available", "retry_after_s": wait})
        if path == "/v1/free-models/get":
            e = next((m for m in reg["models"] if m["id"] == p["id"]), None)
            return self.send(200, view(e, cooling(st, e["id"], p["harness"] or "pi"))) if e else self.send(404, {"error": "unknown model"})
        return self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        # A web page cannot send application/json cross-origin without a CORS preflight (which this server never answers), so requiring it
        # keeps a random page from posting to 127.0.0.1 and poisoning cooldowns.
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            return self.send(415, {"error": "Content-Type must be application/json"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 512 * 1024:
                return self.send(413, {"error": "body too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send(400, {"error": "body must be a JSON object"})
        if path == "/v1/free-models/report":
            mid, h = body.get("id"), body.get("harness")
            reg = load_register()
            if h not in HARNESSES or not any(m["id"] == mid for m in reg["models"]):
                return self.send(400, {"error": "id must be a registered model and harness pi or opencode"})
            retry = body.get("retry_after_s")
            if retry is not None:
                try:
                    retry = float(retry)
                except (TypeError, ValueError):
                    return self.send(400, {"error": "retry_after_s must be a number between 1 and 86400"})
                if not 0 < retry <= 86400:
                    return self.send(400, {"error": "retry_after_s must be a number between 1 and 86400"})
            return self.send(200, report(mid, h, bool(body.get("ok")), str(body.get("error", "")), retry))
        if path == "/v1/free-models/probe":
            if PROBING.acquire(blocking=False):
                def run():
                    try:
                        probe()
                    except SystemExit:
                        pass
                    finally:
                        PROBING.release()
                threading.Thread(target=run, daemon=True).start()
                return self.send(202, {"started": True})
            return self.send(409, {"error": "a probe is already running"})
        return self.send(404, {"error": "not found"})


def make_server(port=DEFAULT_PORT, host="127.0.0.1"):
    return ThreadingHTTPServer((host, port), Handler)


def publish():
    """Send the register to the Cloudflare Worker copy of the API. The Worker refuses anything that is not free-tier."""
    import urllib.request
    url, tok = os.environ.get("FREE_MODELS_API_URL", "").rstrip("/"), os.environ.get("FREE_MODELS_ADMIN_TOKEN", "")
    if not url or not tok:
        sys.exit("set FREE_MODELS_API_URL and FREE_MODELS_ADMIN_TOKEN (Doppler shared-marketing/prd)")
    reg = load_register()
    req = urllib.request.Request(url + "/v1/admin/register", json.dumps(reg).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {tok}", "User-Agent": "free-models-publish/1"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        print(r.read().decode())


# ---- CLI -------------------------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("--smoke", action="store_true"); p.add_argument("--ids", default=""); p.add_argument("--all", action="store_true")
    s = sub.add_parser("show"); s.add_argument("--harness", default="")
    c = sub.add_parser("chain"); c.add_argument("--harness", required=True, choices=HARNESSES)
    n = sub.add_parser("next"); n.add_argument("--harness", required=True, choices=HARNESSES); n.add_argument("--exclude", default=""); n.add_argument("--min-context", type=int, default=0)
    sv = sub.add_parser("serve"); sv.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub.add_parser("publish")
    sl = sub.add_parser("skill-list"); sl.add_argument("--out", type=Path, default=SKILL_LIST)
    a = ap.parse_args()
    if a.cmd == "probe":
        ids = [x for x in a.ids.split(",") if x] or None
        reg = probe(a.smoke, ids, a.all)
        print(f"register: {len(reg['models'])} models, generated {reg['generated_at']}")
    elif a.cmd == "show":
        reg, st = load_register(), load_state()
        for e, cd in candidates(reg, st, a.harness or None, include_cooling=True, statuses=("active", "unverified", "degraded", "removed")):
            print(f"{e['rank']:>4} {e['status']:<10} {','.join(e['harnesses']):<12} ctx {str(e.get('context') or '?'):>8}  {e['id']}{'  COOLING' if cd else ''}")
    elif a.cmd == "chain":
        reg, st = load_register(), load_state()
        print("\n".join(e["id"] for e, _ in candidates(reg, st, a.harness)))
    elif a.cmd == "next":
        res, wait = next_model(load_register(), load_state(), a.harness, tuple(x for x in a.exclude.split(",") if x), a.min_context)
        print(json.dumps(res or {"error": "no free model available", "retry_after_s": wait}, indent=1))
        sys.exit(0 if res else 1)
    elif a.cmd == "skill-list":
        ids = write_skill_list(load_register(), load_state(), a.out)
        print("\n".join(ids))
        sys.exit(0 if ids else 1)
    elif a.cmd == "publish":
        publish()
    elif a.cmd == "serve":
        srv = make_server(a.port)
        print(f"free-models API on http://127.0.0.1:{a.port}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
