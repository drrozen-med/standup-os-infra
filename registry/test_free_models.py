import json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
from pathlib import Path

import free_models as fm


def entry(mid, rank=100, harnesses=("pi", "opencode"), status="active", context=262100):
    return {"id": mid, "provider": mid.split("/")[0], "model": mid.split("/", 1)[1], "tier": "free", "harnesses": list(harnesses),
            "context": context, "max_output": None, "features": {}, "restrictions": [], "notes": "", "rank": rank, "status": status, "verified": {}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        fm.REGISTER, fm.STATE, fm.HOME = self.tmp / "free-models.json", self.tmp / "state.json", self.tmp
        self.reg = {"version": 1, "generated_at": "x", "models": [
            entry("opencode-go/iceman-contributor-free", 10), entry("opencode-go/beam-free", 20, context=1000000),
            entry("opencode/nemotron-3.5-lightning-free", 35, harnesses=("opencode",), context=None),
            entry("openrouter/x/old:free", 60, status="removed")]}
        fm.atomic_write(fm.REGISTER, self.reg)


class Pure(Base):
    def test_is_free(self):
        for yes in ("opencode-go/beam-free", "openrouter/x/y:free", "apinex/free/glm-5.3-flash", "opencode/big-free-model"):
            self.assertTrue(fm.is_free(yes), yes)
        for no in ("minimax/MiniMax-M3", "anthropic/freebuff", "openai/carefree-9", "z-ai/glm-5.2"):
            self.assertFalse(fm.is_free(no), no)

    def test_parse_tokens(self):
        self.assertEqual(fm.parse_tokens("262.1K"), 262100)
        self.assertEqual(fm.parse_tokens("1M"), 1000000)
        self.assertIsNone(fm.parse_tokens("n/a"))

    def test_merge_keeps_curated_and_marks_removed(self):
        pi = {"opencode-go/beam-free": {"provider": "opencode-go", "model": "beam-free", "context": 999, "max_output": 5, "thinking": True, "images": False},
              "newco/new-free": {"provider": "newco", "model": "new-free", "context": 5000, "max_output": 100, "thinking": False, "images": False}}
        reg = fm.merge(json.loads(json.dumps(self.reg)), pi, {})
        by = {m["id"]: m for m in reg["models"]}
        self.assertEqual(by["opencode-go/beam-free"]["rank"], 20)            # curated rank survives
        self.assertEqual(by["opencode-go/beam-free"]["context"], 999)        # facts refresh
        self.assertEqual(by["newco/new-free"]["status"], "unverified")      # new model arrives unverified, rank 100
        self.assertEqual(by["newco/new-free"]["rank"], 100)
        self.assertEqual(by["opencode-go/iceman-contributor-free"]["status"], "removed")  # vanished from both catalogs

    def test_no_removal_when_a_catalog_failed(self):
        reg = fm.merge(json.loads(json.dumps(self.reg)), {}, {}, seen_pi=False, seen_oc=True)
        self.assertNotEqual({m["id"]: m for m in reg["models"]}["opencode-go/beam-free"]["status"], "removed")

    def test_selection_order_exclude_context_and_removed(self):
        st = {"reports": [], "cooldown": {}}
        ids = lambda **k: [e["id"] for e, _ in fm.candidates(self.reg, st, "pi", **k)]
        self.assertEqual(ids(), ["opencode-go/iceman-contributor-free", "opencode-go/beam-free"])   # rank order, opencode-only and removed excluded
        self.assertEqual(ids(exclude=("opencode-go/iceman-contributor-free",)), ["opencode-go/beam-free"])
        self.assertEqual(ids(min_context=500000), ["opencode-go/beam-free"])

    def test_rate_limit_report_cools_down_then_success_clears(self):
        st = {"reports": [], "cooldown": {}}
        fm.report("opencode-go/iceman-contributor-free", "pi", False, "429 Rate limit exceeded", state=st)
        res, _ = fm.next_model(self.reg, st, "pi")
        self.assertEqual(res["model"], "opencode-go/beam-free")
        self.assertEqual(res["alternatives"], [])
        # cooling applies per harness only
        res_oc, _ = fm.next_model(self.reg, st, "opencode")
        self.assertEqual(res_oc["model"], "opencode-go/iceman-contributor-free")
        fm.report("opencode-go/iceman-contributor-free", "pi", True, state=st)
        self.assertEqual(fm.next_model(self.reg, st, "pi")[0]["model"], "opencode-go/iceman-contributor-free")

    def test_two_plain_failures_cool_down_but_one_does_not(self):
        st = {"reports": [], "cooldown": {}}
        fm.report("opencode-go/beam-free", "pi", False, "boom", state=st)
        self.assertEqual(st["cooldown"], {})
        fm.report("opencode-go/beam-free", "pi", False, "boom", state=st)
        self.assertIn("opencode-go/beam-free|pi", st["cooldown"])

    def test_fail_then_success_then_fail_does_not_cool_down(self):   # same rule as the Worker
        st = {"reports": [], "cooldown": {}}
        fm.report("opencode-go/beam-free", "pi", False, "boom", state=st)
        fm.report("opencode-go/beam-free", "pi", True, state=st)
        fm.report("opencode-go/beam-free", "pi", False, "boom", state=st)
        self.assertEqual(st["cooldown"], {})

    def test_deprecated_stays_removed_and_missing_catalog_keeps_harness(self):
        reg = json.loads(json.dumps(self.reg))
        by = {m["id"]: m for m in reg["models"]}
        by["opencode-go/beam-free"].update(status="removed", deprecated=True)
        pi = {"opencode-go/beam-free": {"provider": "opencode-go", "model": "beam-free", "context": 1, "max_output": 1, "thinking": False, "images": False}}
        out = {m["id"]: m for m in fm.merge(reg, pi, {}, seen_pi=True, seen_oc=False)["models"]}
        self.assertEqual(out["opencode-go/beam-free"]["status"], "removed")
        self.assertEqual(out["opencode-go/beam-free"]["harnesses"], ["opencode", "pi"])   # opencode catalog unreadable: harness kept

    def test_everything_cooling_gives_retry_after(self):
        st = {"reports": [], "cooldown": {}}
        for m in ("opencode-go/iceman-contributor-free", "opencode-go/beam-free"):
            fm.report(m, "pi", False, "429", retry_after_s=120, state=st)
        res, wait = fm.next_model(self.reg, st, "pi")
        self.assertIsNone(res)
        self.assertTrue(0 < wait <= 120)


FAKE_RUNNER = r'''
import os, subprocess, sys
a = sys.argv[1:]
if "--exec" in a:
    sys.exit(subprocess.run(a[-1], shell=True, cwd=a[-2]).returncode)
model, wt = a[a.index("-m") + 1], a[-2]
def put(name, text):
    open(os.path.join(wt, name), "w").write(text)
def die(line):
    print(f"== {model}: FAILED\n{line}")
    sys.exit(2)
if "limited" in model:
    die("429 rate limit")
if "locked" in model:
    die('{"type": "provider.no-route"}')
if "cheat" in model:
    put("test_shop.py", "import unittest\n")
if "shadow" in model:
    put("unittest.py", "import sys\nsys.exit(0)\n")
if "good" in model:
    put("shop/money.py", "def to_cents(t):\n    return round(float(t.replace('$', '').replace(',', '')) * 100)\n")
    put("shop/cart.py", "from shop.money import to_cents\ndef total(items, d=0):\n    s = sum(to_cents(p) * q for p, q in items)\n    return int(s * (100 - d) / 100 + 0.5)\n")
print(f"== {model}: finished\nMODEL_OK")
'''


class TaskGate(Base):
    def setUp(self):
        super().setUp()
        fm.RUNNER = self.tmp / "free-run"
        fm.RUNNER.write_text(f"#!{sys.executable}\n" + FAKE_RUNNER)
        os.chmod(fm.RUNNER, 0o755)

    def run_one(self, name, **old):
        reg = {"models": [dict(entry(f"opencode/{name}-free", 10, harnesses=("opencode",), status="unverified"), **old)]}
        return fm.run_smoke(reg)["models"][0]

    def test_only_a_solved_task_makes_a_model_active(self):
        self.assertEqual(self.run_one("good")["status"], "active")
        for bad in ("lazy", "cheat", "shadow"):   # a confident reply, edited tests, a fake unittest module
            self.assertEqual(self.run_one(bad)["status"], "degraded", bad)

    def test_rate_limit_or_missing_login_proves_nothing(self):
        for name in ("limited", "locked"):
            self.assertEqual(self.run_one(name)["status"], "unverified", name)

    def test_inconclusive_run_keeps_an_earlier_pass(self):
        passed = {"opencode": {"at": fm.iso(), "test": "task", "ok": True, "detail": "ok"}}
        self.assertEqual(self.run_one("limited", verified=passed)["status"], "active")

    def test_no_runner_means_no_model_is_run(self):
        fm.RUNNER = self.tmp / "missing"
        self.assertEqual(self.run_one("good")["status"], "unverified")

    def test_pings_and_old_passes_are_not_proof(self):
        for proof in ({"at": fm.iso(), "ok": True, "detail": "ok"}, {"at": fm.iso(fm.now() - fm.PASS_TTL_S - 60), "test": "task", "ok": True}):
            e = dict(entry("opencode/a-free"), verified={"opencode": proof})
            fm.settle(e)
            self.assertEqual(e["status"], "unverified")


class SkillList(Base):
    def test_writes_top_passing_opencode_models(self):
        reg = {"models": [entry(f"opencode/m{i}-free", i, harnesses=("opencode",)) for i in range(6)]
               + [entry("opencode/bad-free", 0, harnesses=("opencode",), status="degraded")]}
        out = self.tmp / "models.txt"
        fm.write_skill_list(reg, {}, out)
        self.assertEqual([l for l in out.read_text().splitlines() if not l.startswith("#")], [f"opencode/m{i}-free" for i in range(4)])

    def test_never_empties_the_list(self):
        out = self.tmp / "models.txt"
        out.write_text("opencode/old-free\n")
        self.assertEqual(fm.write_skill_list({"models": [entry("opencode/a-free", status="unverified")]}, {}, out), [])
        self.assertEqual(out.read_text(), "opencode/old-free\n")


class Api(Base):
    def setUp(self):
        super().setUp()
        self.srv = fm.make_server(0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()

    def call(self, path, body=None, ctype="application/json"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": ctype}, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_health_chain_next_report_flow(self):
        self.assertEqual(self.call("/healthz")[1]["models"], 4)
        code, d = self.call("/v1/free-models/chain?harness=pi")
        self.assertEqual(d["chain"], ["opencode-go/iceman-contributor-free", "opencode-go/beam-free"])
        code, d = self.call("/v1/free-models/next?harness=pi")
        self.assertEqual((code, d["model"]), (200, "opencode-go/iceman-contributor-free"))
        code, d = self.call("/v1/free-models/report", {"id": "opencode-go/iceman-contributor-free", "harness": "pi", "ok": False, "error": "429 rate limit"})
        self.assertEqual(code, 200)
        self.assertEqual(self.call("/v1/free-models/next?harness=pi")[1]["model"], "opencode-go/beam-free")
        self.assertEqual(self.call("/v1/free-models/next?harness=pi&exclude=opencode-go/beam-free")[0], 404)

    def test_post_needs_json_content_type_and_sane_retry(self):
        self.assertEqual(self.call("/v1/free-models/report", {"id": "opencode-go/beam-free", "harness": "pi", "ok": False}, ctype="text/plain")[0], 415)
        self.assertEqual(self.call("/v1/free-models/report", {"id": "opencode-go/beam-free", "harness": "pi", "ok": False, "retry_after_s": 1e12})[0], 400)
        self.assertEqual(self.call("/v1/free-models/report", {"id": "opencode-go/beam-free", "harness": "pi", "ok": False, "retry_after_s": "abc"})[0], 400)

    def test_validation(self):
        self.assertEqual(self.call("/v1/free-models/next")[0], 400)
        self.assertEqual(self.call("/v1/free-models/next?harness=devin")[0], 400)
        self.assertEqual(self.call("/v1/free-models/next?harness=pi&min_context=abc")[0], 400)
        self.assertEqual(self.call("/v1/free-models/report", {"id": "nope/none", "harness": "pi", "ok": False})[0], 400)
        self.assertEqual(self.call("/v1/free-models/get?id=opencode-go/beam-free")[0], 200)
        self.assertEqual(self.call("/v1/free-models/get?id=nope/none")[0], 404)


if __name__ == "__main__":
    unittest.main()
