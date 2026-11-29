#!/usr/bin/env python3
"""Mac CI runner watchdog: catch a runner that is alive but no longer polling.

The failure it exists for (sleepySounds_love, 2026-11-21, desk problem
mac-runner-shared-infra-2026-11-21): m4-mac-ss showed OFFLINE in GitHub while its
listener process was alive, because it had stopped polling at 19:24Z after
codeload timeouts. Nothing noticed for hours; a launchctl kickstart fixed it.

Signal used: the runner's own _diag/Runner_*.log mtime. A healthy listener writes
to it every few minutes even when idle (job renew / session refresh). A stale log
with a live process is exactly the silent hang. A stale log with no process is a
runner that is simply stopped, which is also worth a loud alert.

Second, independent check: GitHub's own view. `online` + a stale local log means
the hang has not surfaced in GitHub yet - alert early. `offline` means it already
has - alert and say so.

Recovery (seat-mac, 2026-11-23, co-pilot ticket): the watchdog now heals the
runner itself instead of only alerting. Root cause of the recurring hang is NOT
the runner: under fleet CPU storms (load 100-300, swap thrash) macOS DNS/TLS
requests from the .NET listener time out ("nodename nor servname", HTTP 100s
timeout, SocketException 89). The listener either exits with a retryable code
(RunnerService.js relaunches it after 5 s - self-heals in ~90 s) or stays alive
with a dead message pump (the 2026-11-21 silent hang - needs a kickstart).

So recovery is deliberately patient and job-safe:
  * a runner mid-job (GitHub busy, or a live Runner.Worker process) is NEVER
    restarted - a restart would kill a running check;
  * a fresh failure (< RUNNER_WATCH_GRACE_MIN, default 10 min) is left to the
    runner's own 5-second relaunch loop - alert only, no kick;
  * past the grace period, still bad, not busy: `launchctl kickstart -k` the
    unit (max one kick per runner per RUNNER_WATCH_KICK_COOLDOWN_MIN, default
    30, state in ~/.mac-runner-watchdog/state.json), then re-observe after
    RUNNER_WATCH_VERIFY_WAIT_SEC (default 45 s) and record the outcome;
  * the alert fires on the FIRST bad pass either way, and closes automatically
    when the runner is healthy again (ack by alert id, not key).
With StartInterval=120 the worst silent-hang downtime is ~12 min instead of
hours, and transient storm blips never bounce a runner needlessly.

  python3 mac-runner-watchdog.py            # one pass (auto-recover on)
  python3 mac-runner-watchdog.py --json     # machine-readable
  python3 mac-runner-watchdog.py --dry-run  # report, raise/kick nothing
  python3 mac-runner-watchdog.py --no-recover  # old alert-only behaviour

Env additionally: RUNNER_WATCH_GRACE_MIN, RUNNER_WATCH_KICK_COOLDOWN_MIN,
RUNNER_WATCH_VERIFY_WAIT_SEC.

Calibration (measured 2026-11-22 on this Mac): an IDLE but healthy listener can go
51 minutes between log lines, so staleness alone is NOT proof of a hang. The
reported incident left a much sharper fingerprint in the same log:

    ERR  BrokerServer] System.Net.Sockets.SocketException (89): Operation canceled
    WARN BrokerServer] Back off 7.975 seconds before next retry. 4 attempt left.

So a runner is BAD when GitHub says offline, when its listener process is gone,
when the log is very stale (default 90m, well past the observed idle gap), or when
broker socket errors are the newest thing it wrote and nothing recovered after.

Env: RUNNER_WATCH_STALE_MIN (default 90), RUNNER_WATCH_DIRS (colon-separated
runner roots; default ~/actions-runner-*), CCC_NAV_URL.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

NAV = os.path.expanduser("~/projects/standup-os/ccc-navigator/nav.py")
STALE_MIN = float(os.environ.get("RUNNER_WATCH_STALE_MIN") or 90)
BROKER_TAIL_LINES = 40          # how far back a broker failure still counts as "the newest thing it said"
GRACE_MIN = float(os.environ.get("RUNNER_WATCH_GRACE_MIN") or 10)
KICK_COOLDOWN_MIN = float(os.environ.get("RUNNER_WATCH_KICK_COOLDOWN_MIN") or 30)
VERIFY_WAIT_SEC = float(os.environ.get("RUNNER_WATCH_VERIFY_WAIT_SEC") or 45)
STATE_PATH = Path(os.path.expanduser("~/.mac-runner-watchdog/state.json"))
# repo slug per runner dir suffix, for GitHub's own view of the runner
REPO_OF = {"airline": "airline", "ss": "sleepySounds_love", "vera": "vera", "vera2": "vera", "rr": "run-residency"}
UNIT_OF = {
    "airline": "actions.runner.drrozen-med-airline.m4-mac-airline",
    "ss": "actions.runner.drrozen-med-sleepySounds_love.m4-mac-ss",
    "vera": "actions.runner.drrozen-med-vera.m4-mac-vera",
    "vera2": "actions.runner.drrozen-med-vera.m4-mac-vera-2",
    "rr": "actions.runner.drrozen-med-run-residency.m4-mac-rr",
}


def runner_dirs():
    env = os.environ.get("RUNNER_WATCH_DIRS")
    if env:
        return [Path(p).expanduser() for p in env.split(":") if p]
    return sorted(Path(p) for p in glob.glob(os.path.expanduser("~/actions-runner-*")) if Path(p).is_dir())


def newest_mtime(pattern):
    hits = glob.glob(pattern)
    return max((os.path.getmtime(h) for h in hits), default=0.0)


def listener_alive(root: Path):
    """A Runner.Listener process whose cwd/binary lives in this runner root."""
    try:
        out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return str(root) + "/bin/Runner.Listener" in out


def worker_alive(root: Path):
    """A live Runner.Worker = a job is executing here even if GitHub lags saying busy.
    Kickstarting mid-job would kill the check, so this is a hard never-restart gate."""
    try:
        out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return str(root) + "/bin/Runner.Worker" in out


def load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def save_state(st):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(st, indent=1))


def audit(entry):
    """Append to the seat-mac housekeeping audit trail (hard rule: every action logged)."""
    entry = dict(entry, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), seat="mac-runner-watchdog")
    try:
        p = Path(os.path.expanduser("~/.housekeeping/audit.log"))
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def recover(r, state, now=None):
    """Job-safe auto-recovery for one BAD runner. Returns an action dict or None.

    Order of gates (all must pass before a kickstart):
      unit known -> not GitHub-busy -> no live Worker -> failure older than the
      grace window (runner's own 5 s relaunch loop gets first chance) ->
      kick cooldown elapsed. Then kickstart -k, wait, re-observe, record.
    """
    now = now or time.time()
    suffix = r["suffix"]
    if not r.get("unit"):
        return {"runner": r["runner"], "action": "skip", "why": "no unit mapping"}
    if r.get("gh_busy"):
        return {"runner": r["runner"], "action": "skip", "why": "busy on a job (GitHub)"}
    root = Path(os.path.expanduser("~/actions-runner-" + suffix))
    if worker_alive(root):
        return {"runner": r["runner"], "action": "skip", "why": "live Runner.Worker - job in flight"}
    # failure age: freshest evidence we have (broker fingerprint age or log staleness)
    age = r.get("broker_age_min")
    if age is None:
        age = r.get("log_age_min")
    if age is not None and age < GRACE_MIN:
        return {"runner": r["runner"], "action": "wait", "why": f"failure {age}m old < {GRACE_MIN:.0f}m grace - runner self-relaunch gets first chance"}
    last = (state.get(suffix) or {}).get("last_kick_ts", 0)
    if now - last < KICK_COOLDOWN_MIN * 60:
        return {"runner": r["runner"], "action": "cooldown", "why": f"kicked {(now-last)/60:.0f}m ago < {KICK_COOLDOWN_MIN:.0f}m cooldown"}
    cmd = ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{r['unit']}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        ok = p.returncode == 0
        err = (p.stderr or "").strip()[:200]
    except (OSError, subprocess.SubprocessError) as e:
        ok, err = False, str(e)[:200]
    state[suffix] = {"last_kick_ts": now, "reason": r.get("why", "")[:300]}
    save_state(state)
    audit({"action": "runner-kickstart", "runner": r["runner"], "unit": r["unit"],
           "ok": ok, "error": err, "reason": r.get("why", "")[:300]})
    result = {"runner": r["runner"], "action": "kickstart", "ok": ok, "error": err}
    if ok:
        time.sleep(VERIFY_WAIT_SEC)
        # re-observe just this runner (cheap: no gh call storm)
        log_at = newest_mtime(str(root / "_diag" / "Runner_*.log"))
        alive = listener_alive(root)
        broker, _ = broker_failure(root)
        healed = bool(alive) and not broker and (time.time() - log_at) / 60 < GRACE_MIN
        result["verified"] = healed
        result["post"] = {"listener_alive": alive, "broker_failure": broker,
                          "log_age_min": round((time.time() - log_at) / 60, 1)}
        audit({"action": "runner-kickstart-verify", "runner": r["runner"], "healed": healed, **result["post"]})
    return result


def broker_failure(root: Path):
    """(found, last_line_age_min) when broker socket errors are among the newest lines.

    This is the fingerprint of the 2026-11-21 hang: the message pump dies with a
    SocketException and only backoff warnings follow, while the process lives on.
    """
    hits = sorted(glob.glob(str(root / "_diag" / "Runner_*.log")), key=os.path.getmtime)
    if not hits:
        return False, None
    f = hits[-1]
    try:
        lines = open(f, errors="replace").read().splitlines()[-BROKER_TAIL_LINES:]
    except OSError:
        return False, None
    bad = [l for l in lines if "BrokerServer" in l and ("ERR" in l or "Back off" in l)]
    if not bad:
        return False, None
    # anything healthy written AFTER the last broker error means it recovered
    idx = max(i for i, l in enumerate(lines) if l in bad)
    after = [l for l in lines[idx + 1:] if "BrokerServer" not in l and ("INFO" in l or "JobDispatcher" in l)]
    if after:
        return False, None
    return True, round((time.time() - os.path.getmtime(f)) / 60, 1)


def gh_status(repo):
    if not repo:
        return {}
    try:
        out = subprocess.run(["gh", "api", f"repos/drrozen-med/{repo}/actions/runners"],
                             capture_output=True, text=True, timeout=45).stdout
        return {r["name"]: r for r in (json.loads(out).get("runners") or []) if str(r.get("name", "")).startswith("m4")}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def nav(*args, timeout=120):
    env = dict(os.environ, NAV_ACTOR="mac-runner-watchdog")
    try:
        r = subprocess.run([sys.executable, NAV, *args], capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def observe(now=None):
    now = now or time.time()
    rows = []
    for root in runner_dirs():
        suffix = root.name.replace("actions-runner-", "")
        log_at = newest_mtime(str(root / "_diag" / "Runner_*.log"))
        worker_at = newest_mtime(str(root / "_diag" / "Worker_*.log"))
        age = (now - log_at) / 60 if log_at else None
        alive = listener_alive(root)
        broker, broker_age = broker_failure(root)
        rows.append({
            "runner": root.name, "suffix": suffix, "repo": REPO_OF.get(suffix),
            "unit": UNIT_OF.get(suffix), "log_age_min": round(age, 1) if age is not None else None,
            "worker_age_min": round((now - worker_at) / 60, 1) if worker_at else None,
            "listener_alive": alive,
            "stale": age is None or age > STALE_MIN,
            "broker_failure": broker, "broker_age_min": broker_age,
        })
    # one GitHub call per distinct repo, then attach each runner's own view
    by_repo = {}
    for r in rows:
        if r["repo"] and r["repo"] not in by_repo:
            by_repo[r["repo"]] = gh_status(r["repo"])
    for r in rows:
        mine = [v for k, v in (by_repo.get(r["repo"]) or {}).items()
                if k.endswith(r["suffix"].replace("vera2", "vera-2")) or k == "m4-mac-" + r["suffix"]]
        r["gh"] = mine[0] if len(mine) == 1 else None
        r["gh_status"] = (r["gh"] or {}).get("status")
        r["gh_busy"] = (r["gh"] or {}).get("busy")
    return rows


def verdict(r):
    """(bad, why) - bad only when the runner cannot be trusted to take a job."""
    if r["log_age_min"] is None:
        return True, "no runner log at all"
    if r["gh_busy"]:
        # a long job legitimately stops the renew lines; do not cry wolf mid-check
        return False, "busy on a job (GitHub)"
    if r["gh_status"] == "offline":
        return True, f"GitHub OFFLINE, log stale {r['log_age_min']}m, listener alive={r['listener_alive']}"
    if r["listener_alive"] is False:
        return True, "listener process is gone (GitHub still says online)"
    if r["broker_failure"]:
        return True, (f"broker socket failure is the newest log line ({r['broker_age_min']}m ago) "
                      f"with no recovery after - the 2026-11-21 hang fingerprint")
    if r["stale"]:
        return True, f"log stale {r['log_age_min']}m (> {STALE_MIN:.0f}m), listener alive={r['listener_alive']}"
    return False, f"polling (log {r['log_age_min']}m old, within the observed idle gap)"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-recover", action="store_true", help="alert only, never kickstart (old behaviour)")
    args = ap.parse_args(argv)

    rows = observe()
    raised, cleared, recovered = [], [], []
    state = load_state()
    for r in rows:
        bad, why = verdict(r)
        r["bad"], r["why"] = bad, why
        key = f"mac-runner-hang-{r['suffix']}"
        if args.dry_run:
            continue
        if bad:
            if not args.no_recover:
                act = recover(r, state)
                if act:
                    recovered.append(act)
            fix = f"launchctl kickstart -k gui/$(id -u)/{r['unit']}" if r["unit"] else "restart the runner unit"
            repo = REPO_OF.get(r["suffix"])
            link = ["--url", f"https://github.com/drrozen-med/{repo}/settings/actions/runners"] if repo else []   # the Open button jumps to the runner's page
            code, out = nav("alert", "raise", "--key", key, *link, "--title",
                            f"Mac CI runner {r['runner']} is not polling",
                            "--body", f"{why}. Fix: {fix}. Then re-run the affected CI. "
                                      f"SPM cache check: mkdir -p ~/Library/Caches/org.swift.swiftpm/artifacts")
            raised.append({"runner": r["runner"], "ok": code == 0, "out": out[:160]})
        else:
            # close a previously raised alert for this runner once it is healthy
            # `nav alert ack` takes an alert ID (not the key, and has no --note): look the open alert up by key first.
            # Acking by key never matched, so a healed runner's alert stayed open forever.
            code, out = nav("alerts")
            try:
                opened = json.loads(out).get("open", [])
            except (ValueError, AttributeError):
                opened = []
            for a in [x for x in opened if x.get("key") == key]:
                code, out = nav("alert", "ack", a["id"])
                if code == 0:
                    cleared.append(r["runner"])
    out = {"ok": True, "stale_min": STALE_MIN, "runners": rows, "raised": raised, "cleared": cleared,
           "recovered": recovered, "dry_run": args.dry_run}
    if args.json:
        print(json.dumps(out, indent=1))
    else:
        for r in rows:
            print(("BAD  " if r["bad"] else "ok   ") + f"{r['runner']:26} {r['why']}")
        if raised:
            print("raised: " + ", ".join(x["runner"] for x in raised))
        if cleared:
            print("cleared: " + ", ".join(cleared))
        for x in recovered:
            print(f"recovery {x['runner']}: {x['action']}" +
                  (f" ok={x.get('ok')} verified={x.get('verified')}" if x["action"] == "kickstart" else f" ({x.get('why')})"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
