"""Verdict + fingerprint tests for the mac runner watchdog (desk problem
mac-runner-shared-infra-2026-11-21). No network, no launchctl, no alerts."""
import importlib.util
import os
import tempfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "mac_runner_watchdog", os.path.join(os.path.dirname(__file__), "mac-runner-watchdog.py"))
W = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(W)

BASE = {"log_age_min": 5.0, "stale": False, "gh_busy": False, "gh_status": "online",
        "listener_alive": True, "broker_failure": False, "broker_age_min": None}


def v(**over):
    return W.verdict(dict(BASE, **over))


def test_healthy_idle_runner_is_not_bad():
    # an idle listener can legitimately be 51 min between log lines
    bad, why = v(log_age_min=51.0)
    assert bad is False and "polling" in why


def test_github_offline_is_bad():
    bad, why = v(gh_status="offline", stale=True, log_age_min=120)
    assert bad is True and "OFFLINE" in why


def test_busy_long_job_never_cries_wolf():
    bad, why = v(gh_busy=True, stale=True, log_age_min=200, broker_failure=True)
    assert bad is False and "busy" in why


def test_broker_fingerprint_is_bad_even_when_log_is_fresh():
    bad, why = v(broker_failure=True, broker_age_min=3, log_age_min=3)
    assert bad is True and "broker" in why


def test_listener_gone_is_bad_even_when_github_says_online():
    bad, why = v(listener_alive=False)
    assert bad is True and "listener" in why


def test_very_stale_log_is_bad():
    bad, _ = v(stale=True, log_age_min=200)
    assert bad is True


def test_missing_log_is_bad():
    bad, why = v(log_age_min=None)
    assert bad is True and "no runner log" in why


INCIDENT = ("[2026-11-22 05:47:25Z ERR  BrokerServer] System.Net.Sockets.SocketException (89): "
            "Operation canceled\n"
            "[2026-11-22 05:47:25Z WARN BrokerServer] Back off 7.975 seconds before next retry. "
            "4 attempt left.\n")
RECOVERY = ("[2026-11-22 06:28:54Z INFO GitHubActionsService] AAD Correlation ID for this token "
            "request: Unknown\n")


def _root_with_log(t, text):
    d = Path(t) / "_diag"
    d.mkdir(parents=True, exist_ok=True)
    (d / "Runner_test.log").write_text(text)
    return Path(t)


def test_fingerprint_detects_the_real_incident():
    with tempfile.TemporaryDirectory() as t:
        assert W.broker_failure(_root_with_log(t, INCIDENT))[0] is True


def test_fingerprint_clears_after_a_recovery_line():
    with tempfile.TemporaryDirectory() as t:
        assert W.broker_failure(_root_with_log(t, INCIDENT + RECOVERY))[0] is False


def test_fingerprint_quiet_on_healthy_log():
    with tempfile.TemporaryDirectory() as t:
        assert W.broker_failure(_root_with_log(t, RECOVERY))[0] is False


def test_fingerprint_quiet_with_no_logs():
    with tempfile.TemporaryDirectory() as t:
        assert W.broker_failure(Path(t)) == (False, None)


# ---- auto-recovery gates (seat-mac 2026-11-23) ----
import time as _time

BAD_ROW = {"runner": "actions-runner-rr", "suffix": "rr", "unit": "actions.runner.test.rr",
           "gh_busy": False, "broker_failure": True, "broker_age_min": 25.0,
           "log_age_min": 25.0, "why": "broker socket failure"}


def _no_worker(monkeypatch):
    monkeypatch.setattr(W, "worker_alive", lambda root: False)


def test_recovery_skips_busy_runner(monkeypatch):
    _no_worker(monkeypatch)
    act = W.recover(dict(BAD_ROW, gh_busy=True), {})
    assert act["action"] == "skip" and "busy" in act["why"]


def test_recovery_skips_live_worker(monkeypatch):
    monkeypatch.setattr(W, "worker_alive", lambda root: True)
    act = W.recover(dict(BAD_ROW), {})
    assert act["action"] == "skip" and "Worker" in act["why"]


def test_recovery_waits_out_grace_window(monkeypatch):
    _no_worker(monkeypatch)
    act = W.recover(dict(BAD_ROW, broker_age_min=3.0), {})
    assert act["action"] == "wait"


def test_recovery_respects_kick_cooldown(monkeypatch):
    _no_worker(monkeypatch)
    now = _time.time()
    state = {"rr": {"last_kick_ts": now - 60}}
    act = W.recover(dict(BAD_ROW), state, now=now)
    assert act["action"] == "cooldown"


def test_recovery_kicks_when_gates_pass(monkeypatch, tmp_path):
    _no_worker(monkeypatch)
    monkeypatch.setattr(W, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(W, "VERIFY_WAIT_SEC", 0)
    monkeypatch.setattr(W, "listener_alive", lambda root: True)
    monkeypatch.setattr(W, "broker_failure", lambda root: (False, None))
    monkeypatch.setattr(W, "newest_mtime", lambda pat: _time.time())
    monkeypatch.setattr(W, "audit", lambda entry: None)
    calls = []

    class P:
        returncode = 0
        stderr = ""

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return P()

    monkeypatch.setattr(W.subprocess, "run", fake_run)
    now = _time.time()
    state = {}
    act = W.recover(dict(BAD_ROW), state, now=now)
    assert act["action"] == "kickstart" and act["ok"] is True and act["verified"] is True
    assert calls and calls[0][:3] == ["launchctl", "kickstart", "-k"]
    assert state["rr"]["last_kick_ts"] == now


def test_recovery_never_kicks_without_unit(monkeypatch):
    _no_worker(monkeypatch)
    act = W.recover(dict(BAD_ROW, unit=None), {})
    assert act["action"] == "skip" and "unit" in act["why"]
