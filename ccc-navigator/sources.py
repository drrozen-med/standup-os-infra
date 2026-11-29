from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path


# Cache for outsourcerer jobs: per folder by (mtime,size) of status file
_outsourcerer_cache: dict[str, tuple[tuple[float, int], dict | None]] = {}


def outsourcerer_jobs(jobs_dir="~/.outsourcerer/jobs", max_age_days=7):
    root = Path(jobs_dir).expanduser()
    if not root.is_dir():
        return [], {"found": False, "dir": str(root)}

    out = []
    cutoff = time.time() - max_age_days * 86400

    for job_dir in root.iterdir():
        if not job_dir.is_dir():
            continue
        status_file = job_dir / "status"
        if not status_file.exists():
            continue
        try:
            st = status_file.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        sig = (st.st_mtime, st.st_size)
        key = str(status_file)
        hit = _outsourcerer_cache.get(key)
        if hit and hit[0] == sig:
            if hit[1]:
                out.append(hit[1])
            continue

        row = _read_outsourcerer_job(job_dir, status_file, st)
        _outsourcerer_cache[key] = (sig, row)
        if row:
            out.append(row)

    return out, {"found": True, "dir": str(root), "count": len(out)}


def _read_outsourcerer_job(job_dir: Path, status_file: Path, st):
    job_id = job_dir.name
    try:
        status = status_file.read_text().strip().splitlines()[0].strip()
    except OSError:
        status = ""

    meta = {}
    meta_file = job_dir / "meta.json"
    try:
        meta = json.loads(meta_file.read_text())
    except Exception:
        meta = {}

    last_text_full = ""
    last_file = job_dir / "last.txt"
    try:
        last_text_full = last_file.read_text(errors="replace")
    except Exception:
        last_text_full = ""

    last_text = last_text_full[-400:] if len(last_text_full) > 400 else last_text_full

    cwd = meta.get("cwd") or ""
    provider = meta.get("provider") or ""
    model = meta.get("model") or ""
    verb = meta.get("verb") or ""

    prompt = meta.get("prompt") or meta.get("task") or meta.get("message") or ""
    # meta.json has no prompt; the job's own one-line summary ("OSRC::DONE#id <summary>") is the best title
    summary = next((ln.split(" ", 1)[1] for ln in last_text_full.splitlines()
                    if ln.startswith("OSRC::") and " " in ln), "")
    what = (prompt or summary or (f"{verb} in {Path(cwd).name}" if cwd else verb))[:60]
    display_name = f"{model or provider}: {what}"
    flag = {"failed": "FAILED", "wedged": "STUCK", "timeout": "TIMED OUT", "blocked": "BLOCKED",
            "permission-blocked": "BLOCKED", "interrupted": "INTERRUPTED"}.get(status)
    if flag:
        display_name = f"{flag} · {display_name}"

    is_live = status in ("launching", "running")

    row = {
        "session_id": job_id,
        "engine": "outsourcerer",
        "source": "outsourcerer",
        "session_cwd": cwd,
        "folder_path": cwd,
        "jsonl_path": str(job_dir / "out.log"),
        "display_name": display_name,
        "name_overridden": False,
        "first_message": prompt or "",
        "modified": st.st_mtime,
        "is_live": is_live,
        "live": is_live,
        "job_status": status,
        "last_text": last_text,
    }
    return row


# Orca CLI agents
_orca_cli_lock = threading.Lock()
_orca_cli_cache = {
    "at": 0.0,
    "val": ([], {"found": False}),
}
_orca_cli_refreshing = False

_ORCA_WORKING = {"running", "working", "active", "busy", "in_progress", "executing", "streaming"}
# Input-needed (the agent is waiting on the user) vs background blocked/paused are different.
_ORCA_NEEDS_INPUT = {"waiting", "needs_input", "needs-you", "needs_you", "human_input", "approval", "input", "question", "awaiting_input", "awaiting_approval"}
_ORCA_BLOCKED = {"blocked", "paused", "suspended_wait", "rate_limited"}
_ORCA_DONE = {"done", "completed", "finished", "success", "failed", "error", "stopped", "exited", "cancelled", "canceled", "closed", "terminated"}
_ORCA_IDLE = {"idle", "ready", "resting", "sleeping", "inactive", "suspended"}


def _orca_cli_run_json(args, timeout=15):
    proc = subprocess.run(
        ["orca"] + args + ["--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace") or f"orca failed with {proc.returncode}")
    try:
        data = json.loads(proc.stdout or "{}")
    except Exception as e:
        raise RuntimeError(f"bad json from orca: {e}")
    if isinstance(data, dict) and data.get("ok") is False:
        raise RuntimeError(data.get("error") or "orca returned an error")
    if isinstance(data, dict) and "result" in data:
        return data.get("result") or {}
    return data


def orca_cli_agents(ttl=10):
    global _orca_cli_refreshing
    if os.environ.get("CCC_NAV_ORCA_CLI") == "0":
        return [], {"found": False, "disabled": True}

    with _orca_cli_lock:
        now = time.time()
        if (_orca_cli_cache["at"] > 0 and now - _orca_cli_cache["at"] < ttl) or _orca_cli_refreshing:
            return _orca_cli_cache["val"]
        _orca_cli_refreshing = True
    t = threading.Thread(target=_orca_cli_refresh, daemon=True)
    t.start()
    if _orca_cli_cache["at"] == 0:
        t.join(5)
    return _orca_cli_cache["val"]


def _orca_norm_state(value):
    s = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return s


def _orca_tab_leaf(obj):
    """Canonical tabId:leafId identity from an Orca agent/terminal record."""
    if not isinstance(obj, dict):
        return ""
    tab = obj.get("tabId")
    if tab is None:
        tab = obj.get("tab_id")
    leaf = obj.get("leafId")
    if leaf is None:
        leaf = obj.get("leaf_id")
    if tab is None or leaf is None or str(tab) == "" or str(leaf) == "":
        return ""
    return f"{tab}:{leaf}"


def _orca_agent_proven_state(agent):
    """Return 'working', 'waiting' (input needed), or 'blocked' only when proven; else None.

    Never infers state from unknown values, mere presence, generic activity, or connected terminals.
    'waiting' means the user must provide input/approval. 'blocked' means background blocked/paused
    (not the same as waiting for user input).
    """
    if not isinstance(agent, dict):
        return None
    # Most specific/authoritative signals first.
    main_agent = agent.get("mainAgent") or {}
    if isinstance(main_agent, dict):
        ms = _orca_norm_state(main_agent.get("state"))
        if ms in _ORCA_NEEDS_INPUT:
            return "waiting"
        if ms in _ORCA_BLOCKED:
            return "blocked"
        if ms in _ORCA_WORKING:
            return "working"
        if ms in _ORCA_DONE or ms in _ORCA_IDLE:
            return None
    prog = agent.get("programStatus") or {}
    if isinstance(prog, dict):
        ps = _orca_norm_state(prog.get("state"))
        if ps in _ORCA_NEEDS_INPUT:
            return "waiting"
        if ps in _ORCA_BLOCKED:
            return "blocked"
        if ps in _ORCA_WORKING:
            return "working"
        if ps in _ORCA_DONE or ps in _ORCA_IDLE:
            return None
    state = _orca_norm_state(agent.get("state"))
    if state in _ORCA_NEEDS_INPUT:
        return "waiting"
    if state in _ORCA_BLOCKED:
        return "blocked"
    if state in _ORCA_WORKING:
        return "working"
    if state in _ORCA_DONE or state in _ORCA_IDLE:
        return None
    # Interrupted is ambiguous; only trust as blocked when explicitly marked blocked/paused.
    if agent.get("interrupted") is True and state in _ORCA_BLOCKED:
        return "blocked"
    return None


def _orca_terminal_proven_state(terminal):
    """Return 'working', 'waiting' (input needed), or 'blocked' only when proven; else None.

    Never infers working solely from connected terminals or lastOutputAt.
    """
    if not isinstance(terminal, dict):
        return None
    state = _orca_norm_state(terminal.get("state") or terminal.get("status"))
    if state in _ORCA_NEEDS_INPUT:
        return "waiting"
    if state in _ORCA_BLOCKED:
        return "blocked"
    if state in _ORCA_WORKING:
        return "working"
    if state in _ORCA_DONE or state in _ORCA_IDLE:
        return None
    # Explicit waiting indicators in preview/title can be trustworthy enough for a terminal
    # that is asking for user input/approval.
    title = str(terminal.get("title") or "")
    preview = str(terminal.get("preview") or "")
    lower = (title + "\n" + preview).lower()
    if ("waiting for your" in lower or "needs your input" in lower or "awaiting your" in lower
            or "approval required" in lower or "do you want to proceed" in lower or "[y/n]" in lower):
        return "waiting"
    # A clearly idle/ready shell title is not working.
    if _orca_norm_state(title) in _ORCA_IDLE or ("ready" in title.lower() and "devin" in title.lower()):
        return None
    # connected + lastOutputAt alone is NOT proof of working.
    return None


def _infer_orca_state(agent=None, terminal=None):
    # Back-compat wrapper: returns proven state or 'unknown'.
    if agent is not None:
        return _orca_agent_proven_state(agent) or "unknown"
    if terminal is not None:
        return _orca_terminal_proven_state(terminal) or "unknown"
    return "unknown"


def _orca_state_fields(state):
    """Map Orca proven state to Navigator-facing fields.

    working/waiting(blocked on user input) are live attention states.
    blocked means background blocked/paused (proven, but not 'needs your input' and not active work).
    """
    proven = state in ("working", "waiting", "blocked")
    is_live = state in ("working", "waiting")
    return {
        "_orca_state": state if proven else "unknown",
        "_orca_proven": proven,
        "is_live": is_live,
        "live": is_live,
    }


def _orca_identities(record):
    ids = set()
    if not isinstance(record, dict):
        return ids
    tl = _orca_tab_leaf(record)
    if tl:
        ids.add("tl:" + tl)
    for key in ("orca_pane_key", "paneKey", "orca_terminal_handle", "handle", "ptyId"):
        v = record.get(key)
        if v:
            ids.add(key.lower() + ":" + str(v))
    # session_id can carry tab/leaf info for terminals; keep as secondary identity.
    sid = str(record.get("session_id") or "")
    if sid.startswith("orcat:") and sid.count(":") >= 2:
        ids.add("sid:" + sid)
    return ids


def _orca_cli_refresh():
    global _orca_cli_refreshing
    try:
        rows = []
        now = time.time()
        agent_identities = set()
        # Get agents from worktree ps
        try:
            ps_res = _orca_cli_run_json(["worktree", "ps", "--agent-wait"], timeout=15)
            worktrees = ps_res.get("worktrees") or []
            for wt in worktrees:
                if not isinstance(wt, dict):
                    continue
                wt_path = wt.get("path") or ""
                agents = wt.get("agents") or []
                for agent in agents:
                    if not isinstance(agent, dict):
                        continue
                    state = _orca_agent_proven_state(agent)
                    if state not in ("working", "waiting", "blocked"):
                        continue  # show only proven working, input-needed, or blocked agents
                    pane_key = agent.get("paneKey") or agent.get("pane_key") or ""
                    tab_leaf = _orca_tab_leaf(agent)
                    agent_type = agent.get("agentType") or agent.get("agent_type") or ""
                    conv_name = (agent.get("conversationName") or agent.get("displayName")
                                 or agent.get("taskTitle") or agent.get("name") or "")
                    prompt = agent.get("prompt") or ""
                    name = (str(conv_name).strip() or str(prompt).strip()[:60]
                            or (f"{agent_type} agent" if agent_type else "Orca agent")).strip()
                    # Stable identity: prefer paneKey, then tab:leaf, then explicit agent id.
                    aid = (agent.get("agentId") or agent.get("agent_id") or agent.get("id") or "")
                    sid_core = pane_key or (f"tl:{tab_leaf}" if tab_leaf else "") or (f"aid:{aid}" if aid else "")
                    if not sid_core:
                        sid_core = f"{wt_path}:{agent_type}:{name[:40]}"
                    session_id = f"orcap:{sid_core}"
                    updated = (agent.get("updatedAt") or agent.get("stateStartedAt")
                               or agent.get("lastActivityAt") or wt.get("lastActivityAt") or (now * 1000))
                    try:
                        modified = float(updated) / 1000.0 if float(updated) > 1e11 else float(updated)
                    except Exception:
                        modified = now
                    fields = _orca_state_fields(state)
                    row = {
                        "session_id": session_id,
                        "engine": "orca",
                        "source": "orca-cli",
                        "session_cwd": wt_path,
                        "folder_path": wt_path,
                        "git_branch": wt.get("branch") or "",
                        "display_name": name,
                        "name_overridden": False,
                        "first_message": prompt or name,
                        "modified": modified,
                        "orca_worktree_id": wt.get("worktreeId") or wt.get("worktree_id"),
                        "orca_pane_key": pane_key,
                        "orca_agent_type": agent_type,
                    }
                    if tab_leaf:
                        parts = tab_leaf.split(":", 1)
                        row["orca_tab_id"] = parts[0]
                        row["orca_leaf_id"] = parts[1] if len(parts) > 1 else ""
                        row["orca_tab_leaf"] = tab_leaf
                    row.update(fields)
                    rows.append(row)
                    agent_identities.update(_orca_identities(row))
                    # also index raw agent identity forms for terminal dedup
                    if tab_leaf:
                        agent_identities.add("tl:" + tab_leaf)
                    if pane_key:
                        agent_identities.add("panekey:" + pane_key)
        except Exception:
            # degrade gracefully if unavailable
            pass

        # Get terminals - show only proven working/waiting, dedup against known agents by tabId:leafId.
        try:
            term_res = _orca_cli_run_json(["terminal", "list"], timeout=10)
            terminals = term_res.get("terminals") or []
            existing_ids = set(r["session_id"] for r in rows)
            for term in terminals:
                if not isinstance(term, dict):
                    continue
                if term.get("orphaned"):
                    continue
                wt_path = term.get("worktreePath") or term.get("worktree_path") or ""
                if not wt_path:
                    continue
                state = _orca_terminal_proven_state(term)
                if state not in ("working", "waiting", "blocked"):
                    continue
                tab_leaf = _orca_tab_leaf(term)
                handle = term.get("handle") or term.get("ptyId") or term.get("pty_id") or ""
                # Deduplicate against known agents by tabId:leafId and robust identities.
                term_ids = set()
                if tab_leaf:
                    term_ids.add("tl:" + tab_leaf)
                if handle:
                    term_ids.add("handle:" + str(handle))
                    term_ids.add("orca_terminal_handle:" + str(handle))
                if term.get("paneKey"):
                    term_ids.add("panekey:" + str(term.get("paneKey")))
                if agent_identities & term_ids:
                    continue
                sid_core = handle or (f"tl:{tab_leaf}" if tab_leaf else wt_path)
                if tab_leaf and handle:
                    sid = f"orcat:{handle}:{tab_leaf.replace(':', '_')}"
                elif tab_leaf:
                    sid = f"orcat:{sid_core}:{tab_leaf.replace(':', '_')}"
                else:
                    sid = f"orcat:{sid_core}"
                if sid in existing_ids:
                    continue
                title = str(term.get("title") or "").strip()
                agent_id = str(term.get("agentIdentity") or term.get("agent_identity") or "").strip()
                # Avoid generic spinning titles when a better identity exists.
                generic = {"", "terminal", "shell", "zsh", "bash", "fish", "working", "loading", "spinner"}
                if title.lower() in generic and agent_id:
                    title = agent_id
                name = title or agent_id or f"Orca terminal in {Path(wt_path).name or wt_path}"
                last_out = term.get("lastOutputAt") or term.get("last_output_at")
                modified = now
                if last_out is not None:
                    try:
                        lo = float(last_out)
                        modified = lo / 1000.0 if lo > 1e11 else lo
                    except Exception:
                        pass
                fields = _orca_state_fields(state)
                row = {
                    "session_id": sid,
                    "engine": "orca",
                    "source": "orca-cli-terminal",
                    "session_cwd": wt_path,
                    "folder_path": wt_path,
                    "git_branch": term.get("branch") or "",
                    "display_name": name,
                    "name_overridden": False,
                    "first_message": name,
                    "modified": modified,
                    "orca_terminal_handle": handle,
                }
                if tab_leaf:
                    parts = tab_leaf.split(":", 1)
                    row["orca_tab_id"] = parts[0]
                    row["orca_leaf_id"] = parts[1] if len(parts) > 1 else ""
                    row["orca_tab_leaf"] = tab_leaf
                row.update(fields)
                existing_ids.add(sid)
                rows.append(row)
        except Exception:
            pass

        meta = {"found": True, "count": len(rows)}
        with _orca_cli_lock:
            _orca_cli_cache["at"] = time.time()
            _orca_cli_cache["val"] = (rows, meta)
            _orca_cli_refreshing = False
    except Exception as e:
        with _orca_cli_lock:
            _orca_cli_cache["at"] = time.time()
            _orca_cli_refreshing = False
            if _orca_cli_cache["val"][0]:
                meta = dict(_orca_cli_cache["val"][1])
                meta["error"] = str(e)
                _orca_cli_cache["val"] = (_orca_cli_cache["val"][0], meta)
            else:
                _orca_cli_cache["val"] = ([], {"found": False, "error": str(e)})


# VM251 agents
_vm251_cache_lock = threading.Lock()
_vm251_cache = {
    "at": 0.0,
    "val": ([], {"found": False}),
}


def vm251_agents(host="187.124.181.251", ttl=180):
    if os.environ.get("CCC_NAV_VM251") == "0":
        return [], {"found": False, "disabled": True}

    with _vm251_cache_lock:
        now = time.time()
        if (_vm251_cache["at"] > 0 and now - _vm251_cache["at"] < ttl) or _vm251_cache.get("refreshing"):
            return _vm251_cache["val"]
        _vm251_cache["refreshing"] = True  # one ssh at a time, however often the tree is built
    t = threading.Thread(target=_vm251_refresh, args=(host,), daemon=True)
    t.start()
    if _vm251_cache["at"] == 0:  # first ever call: wait briefly
        t.join(2)
    return _vm251_cache["val"]


def _vm251_refresh(host):
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, "cat", "agent-status.json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode(errors="replace"))
        data = json.loads(proc.stdout)
        rows = []
        generated_at = data.get("generated_at") or time.time()
        fresh = time.time() - float(generated_at) < 600  # the cron job stopped if older than 10 min
        containers = data.get("containers") or []
        for c in containers:
            cname = c.get("name") or ""
            agents = c.get("agents") or []
            for a in agents:
                pid = a.get("pid")
                cmd = a.get("cmd") or ""
                session_id = f"251:{cname}:{pid}"
                row = {
                    "session_id": session_id,
                    "engine": "vm251",
                    "source": "vm251",
                    "session_cwd": f"/vm251/{cname}",
                    "folder_path": f"/vm251/{cname}",
                    "display_name": f"{cname}: {cmd[:60]}",
                    "modified": generated_at,
                    "is_live": fresh,
                    "live": fresh,
                }
                rows.append(row)
        age_s = time.time() - float(generated_at)
        meta = {"found": True, "age_s": age_s}
        with _vm251_cache_lock:
            _vm251_cache["at"] = time.time()
            _vm251_cache["val"] = (rows, meta)
            _vm251_cache["refreshing"] = False
    except Exception as e:
        with _vm251_cache_lock:
            _vm251_cache["at"] = time.time()
            _vm251_cache["refreshing"] = False
            # return cached/empty without raising
            if _vm251_cache["val"][0]:  # has cached rows
                meta = dict(_vm251_cache["val"][1])
                meta["error"] = str(e)
                _vm251_cache["val"] = (_vm251_cache["val"][0], meta)
            else:
                _vm251_cache["val"] = ([], {"found": False, "error": str(e)})
