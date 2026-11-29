#!/usr/bin/env python3
"""CCC Navigator: a Repo -> Group -> Session sidebar for Claude Command Center.

Reads sessions from a running Claude Command Center (all engines it ingests:
Claude, Codex, Devin, Cursor, ...), plus Pi sessions straight from disk, and
serves a small browser UI that groups them by *main* git repo (worktrees fold
into their parent), then by group, then session. Groups come from, in order:
your manual assignment, the Orca workspace the session ran in, else
"Ungrouped". Nicknames and groups live in this tool's own state file; CCC's
data is never modified.

    python3 navigator.py                    # http://127.0.0.1:8095, CCC on :8090
    python3 navigator.py --ccc http://localhost:9001 --port 8096

Stdlib only. Binds to 127.0.0.1.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import os
import activity
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import http.client
import shutil
import sqlite3
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import changes
import decisions
import devin_delivery
import orca
import opencode_run
import presence
import pi_run
import remote
import actions
import alerts
import briefs
import nav
import refs
import sources
import voice

HERE = Path(__file__).resolve().parent
HOME = str(Path.home())
WINDOWS = {"now": 3600, "1d": 86400, "7d": 7 * 86400, "all": None}
# The co-pilot choices Uri can flip between from the menu: Pi on his MiniMax
# subscription, or Pi on a free model.
COPILOT_MODELS = (("minimax/MiniMax-M3", "Pi · MiniMax M3 (subscription)"),
                  ("opencode-go/iceman-contributor-free", "Pi · opencode-go (free)"))
UNGROUPED = ""
HIDE_LOG_MAX = 30
# Auto-resurface lifts a tombstone whose subject is live again. Kill switch in
# case it ever misfires: CCC_NAV_RESURFACE=0.
RESURFACE = os.environ.get("CCC_NAV_RESURFACE", "1").strip().lower() not in ("0", "false", "no", "off")
# Claude desktop throws away each scratch workspace in its own folder, named after
# the project it was opened for with the slashes flattened to dashes. None of them
# is a repo, so they all fold into this single pseudo-repo.
CLAUDE_SCRATCH_MARKER = "Application Support/Claude/scratch-workspaces"
CLAUDE_SCRATCH_KEY = "folder:claude-scratch"
CLAUDE_SCRATCH_NAME = "Claude scratch"


# ---------------------------------------------------------------- state

class State:
    """Nicknames, manual groups and assignments. One JSON file, atomic writes.

    {"nicknames": {key: name},
     "groups":    {repo_key: [group, ...]},
     "assign":    {key: {"repo": repo_key, "group": name}},
     "moved":     {key: repo_key},   # session filed under another project than its folder
     "desktop_map": {desktop group name: repo_key},   # unmapped desktop groups are their own project
     "owners":    {repo_key: session key}}   # each project's AI owner (docs/owners.md)
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = self._load()

    def _load(self):
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            d = {}
        default_view = {
            "win": "1d",
            "star": False,
            "live": False,
            "needs": False,
            "query": "",
            "show_mine": False,
            "display": {"orca": True, "wt": False, "eng": True, "ago": True, "cnt": True, "livec": True, "status": False, "osrc": False},
            "ov": True,
        }
        view = dict(d.get("view") or {})
        # merge defaults for missing keys
        for k, v in default_view.items():
            if k not in view:
                view[k] = v
            elif k == "display" and isinstance(view.get("display"), dict):
                disp = dict(default_view["display"])
                disp.update(view.get("display") or {})
                view["display"] = disp
            elif k == "display":
                view["display"] = dict(default_view["display"])
        if view.get("win") not in ("now", "1d", "7d", "all"):
            view["win"] = "1d"
        if not isinstance(view.get("query"), str):
            view["query"] = ""
        if len(view.get("query") or "") > 200:
            view["query"] = view["query"][:200]
        for b in ("star", "live", "needs", "show_mine", "ov"):
            if not isinstance(view.get(b), bool):
                view[b] = bool(view.get(b))
        return {
            "nicknames": dict(d.get("nicknames") or {}),
            "groups": {k: list(v) for k, v in (d.get("groups") or {}).items()},
            "assign": dict(d.get("assign") or {}),
            "moved": dict(d.get("moved") or {}),
            "desktop_map": dict(d.get("desktop_map") or {}),
            "hidden": dict(d.get("hidden") or {}),
            "pinned": dict(d.get("pinned") or {}),
            "icons": dict(d.get("icons") or {}),
            "repo_names": dict(d.get("repo_names") or {}),
            "notes": {k: list(v) for k, v in (d.get("notes") or {}).items()},
            "triage": dict(d.get("triage") or {}),
            "copilot": str(d.get("copilot") or ""),   # session key of Uri's main assistant
            "owners": {str(k): str(v) for k, v in (d.get("owners") or {}).items() if k and v},
            "hide_log": list(d.get("hide_log") or [])[-HIDE_LOG_MAX:],
            "repo_order": list(d.get("repo_order") or []),
            "group_order": {k: list(v) for k, v in (d.get("group_order") or {}).items()},
            "view": view,
        }

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # this file is the user's curation (hides, stars, names): keep the previous
        # version plus one snapshot per day, so a bad write is never the only copy
        try:
            if self.path.exists():
                bdir = self.path.parent / "backups"
                bdir.mkdir(exist_ok=True)
                shutil.copy2(self.path, self.path.with_suffix(".json.bak"))
                snap = bdir / ("state-%s.json" % time.strftime("%Y%m%d"))
                if not snap.exists():
                    shutil.copy2(self.path, snap)
                    for old in sorted(bdir.glob("state-*.json"))[:-30]:
                        old.unlink()
        except OSError:
            pass
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True))
        os.replace(tmp, self.path)

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data))

    def set_nickname(self, key, name):
        with self.lock:
            name = (name or "").strip()[:120]
            if name:
                self.data["nicknames"][key] = name
            else:
                self.data["nicknames"].pop(key, None)
            self._save()

    def assign(self, key, repo, group):
        with self.lock:
            group = (group or "").strip()[:60]
            if group:
                self.data["assign"][key] = {"repo": repo, "group": group}
                groups = self.data["groups"].setdefault(repo, [])
                if group not in groups:
                    groups.append(group)
            else:
                self.data["assign"].pop(key, None)
            self._save()

    def move_to_project(self, keys, repo):
        """File sessions under another project (repo key); an empty repo puts them back by folder."""
        with self.lock:
            for key in keys:
                if repo:
                    self.data["moved"][key] = repo
                else:
                    self.data["moved"].pop(key, None)
                a = self.data["assign"].get(key)
                if a and a.get("repo") != repo:
                    self.data["assign"].pop(key, None)
            self._save()
        return len(keys)

    def set_copilot(self, key):
        with self.lock:
            before = self.data["copilot"]
            self.data["copilot"] = (key or "").strip()[:200]
            engine = self.data["copilot"].split(":", 1)[0].lower()
            if engine:                       # remember the last co-pilot per engine, so the menu can offer both
                self.data.setdefault("copilot_by_engine", {})[engine] = self.data["copilot"]
            self._save()
        return before

    def set_owner(self, repo, key):
        """Register (or with an empty key, clear) a project's owner session. -> the previous key or None."""
        repo, key = str(repo or "").strip()[:500], str(key or "").strip()[:200]
        with self.lock:
            before = self.data["owners"].get(repo)
            if key:
                self.data["owners"][repo] = key
            else:
                self.data["owners"].pop(repo, None)
            self._save()
        return before

    def map_desktop_group(self, group, repo):
        """File a Claude desktop sidebar group's sessions under a project; an empty repo unmaps it."""
        group = (group or "").strip()[:80]
        with self.lock:
            before = self.data["desktop_map"].get(group)
            if repo:
                self.data["desktop_map"][group] = repo
            else:
                self.data["desktop_map"].pop(group, None)
            self._save()
        return before

    def set_repo_name(self, key, name):
        with self.lock:
            name = (name or "").strip()[:80]
            if name:
                self.data["repo_names"][key] = name
            else:
                self.data["repo_names"].pop(key, None)
            self._save()

    def set_icon(self, key, icon):
        with self.lock:
            icon = (icon or "").strip()[:8]
            if icon:
                self.data["icons"][key] = icon
            else:
                self.data["icons"].pop(key, None)
            self._save()

    def add_note(self, key, text, by="you"):
        with self.lock:
            text = (text or "").strip()[:4000]
            if not key or not text:
                return None
            note = {"ts": time.time(), "text": text, "by": (by or "you")[:40]}
            self.data["notes"].setdefault(key, []).append(note)
            self._save()
            return note

    def remove_note(self, key, index):
        with self.lock:
            notes = self.data["notes"].get(key) or []
            if not 0 <= index < len(notes):
                return False
            notes.pop(index)
            if not notes:
                self.data["notes"].pop(key, None)
            self._save()
            return True

    def set_triage(self, entries):
        """entries: {key: {"label", "reason", "by"}}. A label set by the owner
        ("by": "you") is never overwritten by the sorter; label "" clears it."""
        with self.lock:
            changed = 0
            for key, e in entries.items():
                cur = self.data["triage"].get(key) or {}
                by = (e.get("by") or "sorter")[:40]
                if by != "you" and cur.get("by") == "you":
                    continue
                label = (e.get("label") or "").strip()[:30]
                if not label:
                    changed += key in self.data["triage"]
                    self.data["triage"].pop(key, None)
                    continue
                new = {"label": label, "reason": (e.get("reason") or "").strip()[:300], "by": by,
                       "ts": cur.get("ts") if cur.get("label") == label and cur.get("by") == by else time.time()}
                if cur != new:
                    self.data["triage"][key] = new
                    changed += 1
            if changed:
                self._save()
            return changed

    def set_pinned(self, key, pinned):
        with self.lock:
            if pinned:
                self.data["pinned"][key] = True
            else:
                self.data["pinned"].pop(key, None)
            self._save()

    def set_repo_order(self, keys):
        with self.lock:
            out = []
            seen = set()
            for k in keys or []:
                k = str(k or "").strip()
                if not k or k in seen:
                    continue
                out.append(k)
                seen.add(k)
                if len(out) >= 500:
                    break
            self.data["repo_order"] = out
            self._save()

    def set_group_order(self, repo, names):
        with self.lock:
            repo = str(repo or "").strip()
            out = []
            seen = set()
            for n in names or []:
                n = str(n or "").strip()
                if not n or n in seen:
                    continue
                out.append(n)
                seen.add(n)
                if len(out) >= 500:
                    break
            if repo:
                self.data["group_order"][repo] = out
            self._save()

    def set_hidden(self, keys, hidden, label=""):
        """Hide or unhide keys. Every hide is logged so it can be undone later; returns the log id."""
        with self.lock:
            for key in keys:
                if hidden:
                    self.data["hidden"][key] = True
                else:
                    self.data["hidden"].pop(key, None)
            entry_id = None
            if hidden and keys:
                entry_id = hashlib.sha1(("%s%s" % (time.time(), keys)).encode()).hexdigest()[:10]
                self.data["hide_log"].append({"id": entry_id, "ts": time.time(), "keys": list(keys),
                                              "label": (label or "")[:120]})
                self.data["hide_log"] = self.data["hide_log"][-HIDE_LOG_MAX:]
            self._save()
            return entry_id

    def undo_hide(self, entry_id):
        """Unhide everything one logged hide hid. None when the id is unknown or already undone."""
        with self.lock:
            entry = next((e for e in self.data["hide_log"] if e.get("id") == entry_id and not e.get("undone")), None)
            if not entry:
                return None
            for key in entry["keys"]:
                self.data["hidden"].pop(key, None)
            entry["undone"] = time.time()
            self._save()
            return entry

    def get_view(self):
        with self.lock:
            v = self.data.get("view") or {}
            # return copy
            import copy

            return copy.deepcopy(v)

    def set_view(self, partial):
        if not isinstance(partial, dict):
            raise ValueError("view update must be a JSON object")
        with self.lock:
            default_view = {
                "win": "1d",
                "star": False,
                "live": False,
                "needs": False,
                "query": "",
                "show_mine": False,
                "display": {"orca": True, "wt": False, "eng": True, "ago": True, "cnt": True, "livec": True, "status": False, "osrc": False},
                "ov": True,
                "mute_needs": False,
            }
            cur = dict(self.data.get("view") or {})
            for k, v in default_view.items():
                if k not in cur:
                    cur[k] = v
                elif k == "display" and isinstance(cur.get("display"), dict):
                    disp = dict(default_view["display"])
                    disp.update(cur.get("display") or {})
                    cur["display"] = disp
                elif k == "display":
                    cur["display"] = dict(default_view["display"])
            if isinstance(partial, dict):
                for k, v in partial.items():
                    if k == "win":
                        if v not in ("now", "1d", "7d", "all"):
                            raise ValueError("win must be one of now, 1d, 7d, all")
                        cur["win"] = v
                    elif k == "query":
                        if not isinstance(v, str):
                            raise ValueError("query must be a string")
                        if len(v) > 200:
                            raise ValueError("query must be at most 200 characters")
                        cur["query"] = v
                    elif k in ("star", "live", "needs", "show_mine", "ov", "mute_needs"):
                        cur[k] = bool(v)
                    elif k == "display" and isinstance(v, dict):
                        disp = dict(cur.get("display") or default_view["display"])
                        for dk, dv in v.items():
                            if dk in default_view["display"]:
                                disp[dk] = bool(dv)
                        cur["display"] = disp
                    # unknown keys ignored
            # normalize
            if cur.get("win") not in ("now", "1d", "7d", "all"):
                cur["win"] = "1d"
            if not isinstance(cur.get("query"), str):
                cur["query"] = ""
            if len(cur.get("query") or "") > 200:
                cur["query"] = cur["query"][:200]
            for b in ("star", "live", "needs", "show_mine", "ov", "mute_needs"):
                cur[b] = bool(cur.get(b))
            if not isinstance(cur.get("display"), dict):
                cur["display"] = dict(default_view["display"])
            else:
                disp = dict(default_view["display"])
                disp.update(cur.get("display") or {})
                cur["display"] = disp
            self.data["view"] = cur
            self._save()
            import copy

            return copy.deepcopy(cur)

    def add_group(self, repo, name):
        with self.lock:
            name = (name or "").strip()[:60]
            groups = self.data["groups"].setdefault(repo, [])
            if name and name not in groups:
                groups.append(name)
            self._save()

    def rename_group(self, repo, old, new):
        with self.lock:
            new = (new or "").strip()[:60]
            groups = self.data["groups"].setdefault(repo, [])
            if not new or old not in groups:
                return
            groups[groups.index(old)] = new
            if groups.count(new) > 1:
                groups.remove(new)
            for a in self.data["assign"].values():
                if a.get("repo") == repo and a.get("group") == old:
                    a["group"] = new
            gorder = self.data.get("group_order") or {}
            if repo in gorder:
                lst = list(gorder.get(repo) or [])
                try:
                    i = lst.index(old)
                    lst[i] = new
                    out = []
                    seen = set()
                    for n in lst:
                        n2 = str(n or "").strip()
                        if not n2 or n2 in seen:
                            continue
                        out.append(n2)
                        seen.add(n2)
                    if out:
                        gorder[repo] = out
                    else:
                        gorder.pop(repo, None)
                except ValueError:
                    pass
            self.data["group_order"] = gorder
            self._save()

    def remove_group(self, repo, name):
        with self.lock:
            groups = self.data["groups"].setdefault(repo, [])
            if name in groups:
                groups.remove(name)
            for k in [k for k, a in self.data["assign"].items()
                      if a.get("repo") == repo and a.get("group") == name]:
                del self.data["assign"][k]
            gorder = self.data.get("group_order") or {}
            if repo in gorder:
                lst = [n for n in (gorder.get(repo) or []) if str(n) != str(name)]
                if lst:
                    gorder[repo] = lst
                else:
                    gorder.pop(repo, None)
            self.data["group_order"] = gorder
            self._save()


def selected_codex_row(key, rows, db=None):
    """Recover the selected Codex chat when CCC's cached list has not indexed it."""
    engine, _, sid = str(key or "").partition(":")
    if engine != "codex" or not re.fullmatch(r"[0-9a-fA-F-]{36}", sid):
        return None
    if any(r.get("engine") == "codex" and r.get("session_id") == sid for r in rows):
        return None
    path = Path(db or Path.home() / ".codex" / "state_5.sqlite")
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.5) as con:
            row = con.execute("SELECT cwd, title, rollout_path, updated_at, archived FROM threads WHERE id = ?", (sid,)).fetchone()
        if not row or row[4] or not Path(row[2]).is_file():
            return None
        return {"session_id": sid, "engine": "codex", "source": "codex", "session_cwd": row[0],
                "folder_path": row[0], "display_name": row[1], "jsonl_path": row[2], "modified": row[3]}
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return None


def codex_copilot_transcript(key):
    """Read the selected chat's user-visible text without depending on CCC."""
    row = selected_codex_row(key, [])
    if not row:
        return None
    events = []
    try:
        with open(row["jsonl_path"], encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "response_item":
                    continue
                payload = entry.get("payload") or {}
                if payload.get("type") != "message":
                    continue
                role = payload.get("role")
                if role not in ("user", "assistant"):
                    continue
                if role == "assistant" and payload.get("phase") not in ("commentary", "final_answer"):
                    continue
                content = payload.get("content") or []
                text = "\n".join(str(x.get("text") or "") for x in content
                                   if isinstance(x, dict) and x.get("type") in ("input_text", "output_text"))
                if role == "user" and text.startswith("# AGENTS.md instructions") and "</environment_context>" in text:
                    text = text.split("</environment_context>", 1)[1].strip()
                if not text.strip() or (role == "user" and text.lstrip().startswith((
                        "<environment_context", "<user_instructions", "<codex_internal_context", "<external_"))):
                    continue
                if role == "user":
                    events.append({"type": "user_text", "text": text})
                else:
                    events.append({"type": "assistant", "blocks": [{"kind": "text", "text": text}]})
        return {"events": events}
    except OSError:
        return None


CODEX_QUEUE_DB = "~/.codex/queue_1.sqlite"


def codex_queue_pending(sid, db=None):
    """How many messages sit unread in Codex's queue for this thread (None if unreadable)."""
    path = Path(db or CODEX_QUEUE_DB).expanduser()
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=2)
        try:
            return con.execute("select count(*) from queued_items where thread_id=?", (sid,)).fetchone()[0]
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return None


CODEX_QUEUE_STALE_S = 300   # an unread row older than this means no Codex app is reading the thread


def codex_queue_stale(sid, db=None, now=None):
    """True when Codex's queue holds a row for this thread that nobody has read for CODEX_QUEUE_STALE_S."""
    path = Path(db or CODEX_QUEUE_DB).expanduser()
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=2)
        try:
            oldest = con.execute("select min(created_at_ms) from queued_items where thread_id=?", (sid,)).fetchone()[0]
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return False
    return oldest is not None and ((now or time.time()) - oldest / 1000.0) > CODEX_QUEUE_STALE_S


CODEX_APP_CLI = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"


def codex_clis():
    """Every codex program that could queue the message, best first, each once: the one on PATH, the usual folders,
    then the copy the Codex desktop app carries. An npm install can be left broken by an interrupted update (its
    platform package missing: every call exits 1 at once) while the app's own copy keeps working."""
    out = []
    first = shutil.which("codex")
    if first:
        out.append(first)
    for c in (str(Path.home() / ".local/bin/codex"), "/opt/homebrew/bin/codex", CODEX_APP_CLI):
        if c not in out and Path(c).is_file() and os.access(c, os.X_OK):
            out.append(c)
    return out


def queue_codex_message(sid, text):
    """Queue into Codex desktop's existing thread without resuming a competing process."""
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", sid) or not text.strip():
        return {"ok": False, "error": "Invalid session or empty message"}
    clis = codex_clis()
    if not clis:
        return {"ok": False, "error": "Codex CLI is unavailable"}
    try:
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join((str(Path.home() / ".local/bin"), "/opt/homebrew/bin", env.get("PATH", "")))
        for cli in clis:    # a program that exits at once with an error did not queue anything: try the next one
            result = subprocess.run([cli, "queue", "--thread", sid, "--message", text],
                                    capture_output=True, text=True, timeout=90, env=env)
            if not result.returncode:
                break
        else:
            return {"ok": False, "error": "Could not queue the message in Codex"}
        out = {"ok": True, "queued": True}
        pending = codex_queue_pending(sid)
        if pending is not None:
            out["pending"] = pending
            if pending > 1:   # Codex is not picking the queue up: say so instead of "Sent"
                out["warning"] = "%d messages are waiting and Codex has not read them. It may be out of usage or not open on this thread." % pending
        return out
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Delivery is unconfirmed; check the chat before retrying"}
    except OSError:
        return {"ok": False, "error": "Could not queue the message in Codex"}


# ---------------------------------------------------------------- sources

class CCCSource:
    """GET /api/conversations?all=1 from a running CCC, cached briefly."""

    def __init__(self, base, ttl=30.0, cache_file="~/.ccc-navigator/ccc-cache.json"):
        self.base = base.rstrip("/").replace("//localhost", "//127.0.0.1")  # skip the ::1 attempt
        self.ttl = ttl
        self.cache_file = Path(cache_file).expanduser()
        self._lock = threading.Lock()
        self._at = 0.0
        self._good = None  # (rows, fetched_at) from the last successful fetch
        try:
            d = json.loads(self.cache_file.read_text())
            self._good = (d["rows"], d["at"])
        except Exception:
            pass
        self._busy = False
        self._val = ([], {"ok": False, "error": "not fetched yet"})

    def rows(self):
        """Never blocks a request on CCC: serve the last value, refresh in the background."""
        with self._lock:
            stale = time.time() - self._at >= self.ttl and not self._busy
            if stale:
                self._busy = True
        if stale:
            th = threading.Thread(target=self._refresh, daemon=True)
            th.start()
            if self._at == 0.0:  # first ever call: wait briefly so the first paint has data
                th.join(8)
        return self._val

    def _refresh(self):
        t0 = time.time()
        try:
            url = self.base + "/api/conversations?all=1&compact=1"
            with urllib.request.urlopen(url, timeout=6) as r:
                d = json.load(r)
            rows = use_newest_copy(d.get("conversations") or [])
            meta = {"ok": True, "ms": round((time.time() - t0) * 1000), "count": len(rows)}
            self._good = (rows, time.time())
            try:
                self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                self.cache_file.write_text(json.dumps({"rows": rows, "at": self._good[1]}))
            except OSError:
                pass
        except Exception as e:  # CCC down: serve the last good snapshot, then Pi/Orca data
            if self._good:
                rows = self._good[0]
                meta = {"ok": False, "stale": True, "age": round(time.time() - self._good[1]),
                        "count": len(rows), "error": str(e)}
            else:
                rows, meta = [], {"ok": False, "error": str(e)}
        with self._lock:
            # a failed fetch costs the connect timeout, so back off: retry after 2x ttl
            self._val, self._at = (rows, meta), time.time() + (0 if meta["ok"] else self.ttl)
            self._busy = False


CLAUDE_PROJECTS = os.environ.get("CCC_NAV_CLAUDE_PROJECTS", "~/.claude/projects")
_copies = {"at": 0.0, "val": {}}


def transcript_copies(root=CLAUDE_PROJECTS, ttl=30.0):
    """Claude session id -> its .jsonl paths, newest first, for sessions whose log sits in more than
    one project folder. Claude copies the log when a session moves folders; CCC keeps reading, and
    resuming, whichever copy it finds first, often the old one. Rescanned at most every `ttl` s."""
    if time.time() - _copies["at"] < ttl and root == CLAUDE_PROJECTS:
        return _copies["val"]
    seen: dict[str, list[str]] = {}
    try:
        dirs = [d for d in os.scandir(Path(root).expanduser()) if d.is_dir()]
    except OSError:
        dirs = []
    for d in dirs:
        try:
            for f in os.scandir(d.path):
                if f.name.endswith(".jsonl"):
                    seen.setdefault(f.name[:-6], []).append(f.path)
        except OSError:
            continue
    out = {}
    for sid, paths in seen.items():
        if len(paths) > 1:
            def mt(p):
                try:
                    return os.stat(p).st_mtime
                except OSError:
                    return 0.0
            out[sid] = sorted(paths, key=mt, reverse=True)
    if root == CLAUDE_PROJECTS:
        _copies.update(at=time.time(), val=out)
    return out


CCC_SERVER_GLOB = os.environ.get("CCC_NAV_CCC_SERVER", "/opt/homebrew/Cellar/ccc/*/libexec/server.py")
_patched = {"at": 0.0, "val": False}


def ccc_patched(pattern=CCC_SERVER_GLOB, ttl=300.0):
    """True when the installed CCC reads and resumes a moved session's newest copy
    (ccc-patches/newest_copy.py applied to its newest version). Rechecked every `ttl` s."""
    if time.time() - _patched["at"] < ttl and pattern == CCC_SERVER_GLOB:
        return _patched["val"]
    import glob
    files = sorted(glob.glob(pattern), key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p)])
    try:
        val = bool(files) and "# standup-os patch: newest copy" in Path(files[-1]).read_text(errors="replace")
    except OSError:
        val = False
    if pattern == CCC_SERVER_GLOB:
        _patched.update(at=time.time(), val=val)
    return val


def use_newest_copy(rows, copies=None):
    """Point each Claude row at the newest copy of its log (CCC's own pick kept as ccc_jsonl_path)."""
    copies = transcript_copies() if copies is None else copies
    out = []
    for r in rows:
        paths = copies.get(str(r.get("session_id") or "")) if (r.get("engine") or "claude") == "claude" else None
        if paths and r.get("jsonl_path") and r["jsonl_path"] != paths[0]:
            r = dict(r, jsonl_path=paths[0], ccc_jsonl_path=r["jsonl_path"])
        out.append(r)
    return out


DESKTOP_DIR = os.environ.get("CCC_NAV_DESKTOP_DIR", "~/Library/Application Support/Claude/claude-code-sessions")
DESKTOP_CONFIG = os.environ.get("CCC_NAV_DESKTOP_CONFIG", "~/Library/Application Support/Claude/claude_desktop_config.json")
DESKTOP_PREFIX = "desktop:"   # project key for a desktop group with no project mapped to it
TITLER_STATE = os.environ.get("CCC_NAV_TITLER_STATE", "~/.ccc-navigator/titler.json")
_desktop_cache: dict[str, tuple[float, dict]] = {}


def desktop_titles(root=DESKTOP_DIR):
    """Session titles from the Claude desktop app (Code tab): CLI session id -> title.
    Read-only; each record file is re-read only when its mtime changes."""
    out = {}
    for f in Path(root).expanduser().glob("*/*/local_*.json"):
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        hit = _desktop_cache.get(str(f))
        if not hit or hit[0] != m:
            try:
                d = json.loads(f.read_text())
                rec = {"sid": str(d.get("cliSessionId") or ""), "title": clean(d.get("title"), 140),
                       "archived": bool(d.get("isArchived")),
                       "lid": str(d.get("sessionId") or f.stem),
                       "bridge": str((d.get("bridgeSessionIds") or [""])[-1] or "")}
            except (OSError, ValueError, AttributeError, TypeError):
                rec = {"sid": "", "title": "", "archived": False, "lid": "", "bridge": ""}
            _desktop_cache[str(f)] = hit = (m, rec)
        if hit[1]["sid"] and hit[1]["title"]:
            out[hit[1]["sid"]] = hit[1]["title"]
    return out


def desktop_archived(root=DESKTOP_DIR):
    """CLI session ids that Uri archived in the Claude desktop app. Read-only."""
    desktop_titles(root)
    return {r["sid"] for _, r in _desktop_cache.values() if r.get("archived") and r.get("sid")}


BRIDGE_RE = re.compile(r"^session_[0-9A-Za-z]{10,40}$")
LOCAL_RE = re.compile(r"^local_[0-9a-fA-F-]{8,40}$")


def desktop_links(sid, root=DESKTOP_DIR):
    """Links that open a Claude desktop session: on claude.ai (phone, needs Remote Control on) and in the Mac app."""
    desktop_titles(root)
    rec = next((r for _, r in _desktop_cache.values() if r.get("sid") == sid), None)
    if not rec:
        return {}
    out = {"title": rec.get("title") or ""}
    if BRIDGE_RE.match(rec.get("bridge") or ""):
        out["url"] = "https://claude.ai/code/" + rec["bridge"]
    if LOCAL_RE.match(rec.get("lid") or ""):
        out["mac_url"] = "claude://claude.ai/epitaxy/" + rec["lid"]
    return out


CODEX_THREAD_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
ORCA_BIN = "/usr/local/bin/orca"


def codex_originator(path):
    """Who started a Codex thread, from its rollout's first line: "Codex Desktop" (the app) or a CLI name."""
    try:
        with open(Path(path).expanduser(), encoding="utf-8", errors="replace") as fh:
            m = re.search(r'"originator"\s*:\s*"([^"]*)"', fh.read(8192))
        return m.group(1) if m else ""
    except (OSError, TypeError):
        return ""


def open_in_targets(key, orca_workspace=None, remote=False, transcript=None):
    """The one app a session runs in, as [{id, label, url?, note?}] (empty when none can show it).
    A Claude session the Claude app knows opens there; a Codex thread the Codex app started opens there
    (codex:// deep link); anything else in an Orca worktree was run from an Orca terminal, so Orca (no deep
    link: launch-only, the workspace name as a note). Away from the Mac only the claude.ai link is useful."""
    engine, _, sid = str(key or "").partition(":")
    if engine == "claude" and sid:
        links = desktop_links(sid)
        if links.get("mac_url") or links.get("url"):
            link = links.get("url") if remote else links.get("mac_url")
            return [{"id": "claude", "label": "Claude", "url": link}] if link else []
    if engine == "codex" and CODEX_THREAD_RE.match(sid) and not remote:
        made_by = codex_originator(transcript) if transcript else ""
        if "desktop" in made_by.lower() or (not made_by and not orca_workspace):
            return [{"id": "codex", "label": "Codex", "url": "codex://threads/" + sid}]
    if orca_workspace and not remote:
        return [{"id": "orca", "label": "Orca", "note": str(orca_workspace)[:80]}]
    return []


def _orca_run(args, binary=ORCA_BIN, timeout=25):
    exe = binary if os.path.exists(binary) else shutil.which("orca")
    if not exe:
        return None, "Orca is not installed on this Mac"
    try:
        r = subprocess.run([exe] + list(args), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "Could not run Orca: " + str(e)[:80]
    if r.returncode != 0:
        return None, (r.stderr or r.stdout or "Orca refused").strip()[:120]
    return r.stdout, None


def pick_orca_terminal(terminals, engine="", hint=""):
    """Which of a worktree's terminals runs this session: same agent first, then the one whose screen shares
    the most long words with what the Navigator shows for the session, then the most recently active."""
    terms = [t for t in terminals or [] if t.get("handle") and not t.get("orphaned")]
    same = [t for t in terms if engine and t.get("agentIdentity") == engine]
    pool = same or [t for t in terms if t.get("agentIdentity")] or terms
    words = {w for w in re.findall(r"\w{5,}", (hint or "").lower())}

    def score(t):
        seen = set(re.findall(r"\w{5,}", str(t.get("preview") or "").lower()))
        return (len(words & seen), int(t.get("lastOutputAt") or 0))
    return max(pool, key=score) if pool else None


def open_orca(path=None, engine="", hint="", binary=ORCA_BIN):
    """Bring Orca forward and, when the session's worktree is known, switch to the terminal that runs it.
    -> {ok, how: terminal|app, note?, error?}"""
    try:
        subprocess.run(["open", "-a", "Orca"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if path:
        out, err = _orca_run(["terminal", "list", "--worktree", "path:" + str(path), "--json"], binary)
        if not err:
            try:
                data = json.loads(out)
                res = data.get("result", data)
                terms = res.get("terminals") if isinstance(res, dict) else res
            except (ValueError, AttributeError):
                terms = None
            term = pick_orca_terminal(terms, engine, hint)
            if term:
                _, err = _orca_run(["terminal", "switch", "--terminal", term["handle"], "--json"], binary)
                if not err:
                    return {"ok": True, "how": "terminal", "note": str(term.get("title") or "")[:60]}
    out, err = _orca_run(["open"], binary)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "how": "app", "note": "Orca is open, but its terminal for this session was not found"}


def desktop_groups(root=DESKTOP_DIR, config=DESKTOP_CONFIG):
    """Sidebar groups from the Claude desktop app: CLI session id -> group name. Read-only."""
    try:
        prefs = json.loads(Path(config).expanduser().read_text())["preferences"]["epitaxyPrefs"]
        scopes = prefs.get("dframe-group-scopes") or {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    by_lid = {}
    for scope in scopes.values() if isinstance(scopes, dict) else []:
        try:
            names = {g["id"]: str(g["name"]).strip() for g in scope.get("groups") or []}
            for k, gid in (scope.get("assignments") or {}).items():
                if names.get(gid) and str(k).startswith("code:"):
                    by_lid[str(k)[5:]] = names[gid][:80]
        except (KeyError, TypeError, AttributeError):
            continue
    if not by_lid:
        return {}
    desktop_titles(root)     # fills the record cache (local id -> CLI id)
    return {rec["sid"]: by_lid[rec["lid"]] for _, rec in _desktop_cache.values()
            if rec.get("sid") and rec.get("lid") in by_lid}


def titler_titles(path=TITLER_STATE):
    """Titles the background titler set, so a desktop title can replace them (a user's own rename is kept)."""
    try:
        d = json.loads(Path(path).expanduser().read_text())
        return {k: v.get("title") for k, v in d.items() if isinstance(v, dict) and v.get("title")}
    except (OSError, ValueError, AttributeError):
        return {}


_pi_cache: dict[str, tuple[tuple[float, int], dict | None]] = {}


def pi_sessions(pi_dir):
    """Pi sessions: <dir>/--<cwd>--/<ts>_<uuid>.jsonl (header has id + cwd;
    `session_info` entries carry the /name). Cached per file by (mtime, size)."""
    root = Path(pi_dir).expanduser()
    if not root.is_dir():
        return [], {"found": False, "dir": str(root)}
    out = []
    for f in root.glob("*/*.jsonl"):
        try:
            st = f.stat()
        except OSError:
            continue
        sig = (st.st_mtime, st.st_size)
        hit = _pi_cache.get(str(f))
        if hit and hit[0] == sig:
            if hit[1]:
                out.append(hit[1])
            continue
        row = _read_pi(f, st)
        _pi_cache[str(f)] = (sig, row)
        if row:
            out.append(row)
    return out, {"found": True, "dir": str(root), "count": len(out)}


def _read_pi(f: Path, st):
    sid, cwd, name, first = f.stem, None, None, None
    try:
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                t = o.get("type")
                if t == "session":
                    sid, cwd = o.get("id") or sid, o.get("cwd") or cwd
                elif t == "session_info" and o.get("name"):
                    name = o["name"]
                elif t == "message" and first is None:
                    m = o.get("message") or {}
                    if m.get("role") == "user":
                        c = m.get("content")
                        if isinstance(c, list):
                            c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
                        first = (c or "").strip()
    except OSError:
        return None
    if not cwd:
        cwd = "/" + f.parent.name.strip("-").replace("-", "/")  # lossy fallback
    return {
        "session_id": sid, "engine": "pi", "source": "pi",
        "session_cwd": cwd, "folder_path": cwd, "jsonl_path": str(f),
        "display_name": name, "name_overridden": bool(name),
        "first_message": first or "", "modified": st.st_mtime,
        "is_live": (time.time() - st.st_mtime) < 120,
        "live": (time.time() - st.st_mtime) < 120,
    }


def load_file_caches(path):
    """Refill the per-file caches (transcript activity, Pi headers, desktop records) from the last run, so a
    restart does not re-read ~2,000 transcripts (2026-11-02: the first tree after a restart took 112 s).
    Every entry keeps its file's signature, so a file that changed since is simply read again."""
    try:
        d = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return 0
    if not isinstance(d, dict) or d.get("v") != 1:
        return 0
    now, n = time.time(), 0
    try:
        for p, (sig, res) in (d.get("activity") or {}).items():
            activity._cache.setdefault(p, (tuple(sig), res))
            n += 1
        for p, (sig, row) in (d.get("pi") or {}).items():
            if row:   # "live" was true when the row was read; recompute it for now
                live = now - float(row.get("modified") or 0) < 120
                row = dict(row, is_live=live, live=live)
            _pi_cache.setdefault(p, (tuple(sig), row))
            n += 1
        for p, (m, rec) in (d.get("desktop") or {}).items():
            _desktop_cache.setdefault(p, (m, rec))
            n += 1
    except (TypeError, ValueError, AttributeError):
        pass
    return n


def save_file_caches(path):
    """Write the per-file caches next to the state file (atomically: a crash mid-write keeps the old copy)."""
    d = {"v": 1, "activity": dict(activity._cache), "pi": dict(_pi_cache), "desktop": dict(_desktop_cache)}
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(d, default=str))
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError, RuntimeError):
        pass


def _pi_file_for_sid(pi_dir, sid):
    """Look up the Pi jsonl for a session id, reusing the Pi cache."""
    try:
        for row in (pi_sessions(pi_dir)[0] or []):
            if row and str(row.get("session_id")) == str(sid):
                jp = row.get("jsonl_path")
                if jp:
                    pp = Path(jp)
                    if pp.is_file():
                        return pp
    except Exception:
        pass
    # fallback: scan headers directly
    root = Path(str(pi_dir)).expanduser()
    if root.is_dir():
        for f in root.glob("*/*.jsonl"):
            try:
                with f.open(encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        try:
                            o = json.loads(line)
                        except ValueError:
                            continue
                        if o.get("type") == "session" and str(o.get("id")) == str(sid):
                            return f
            except OSError:
                continue
    return None


def _pi_content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                if p.get("type") in ("text", "thinking", "output_text"):
                    parts.append(str(p.get("text") or p.get("thinking") or ""))
                elif "text" in p:
                    parts.append(str(p.get("text") or ""))
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(x for x in parts if x)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("thinking") or "")
    return "" if content is None else str(content)


def _pi_content_images(content):
    out = []
    if isinstance(content, list):
        for p in content:
            if isinstance(p, dict) and p.get("type") in ("image", "image_url"):
                out.append(p)
    return out


def pi_transcript(*args, **kwargs):
    """Parse a Pi jsonl into the event shape static/chat.js expects.

    Accepts pi_dir and sid in either positional order or as keywords
    (pi_dir=, sid= / session_id= / id=).
    """
    pi_dir = kwargs.get("pi_dir", kwargs.get("dir", kwargs.get("pi_dir_path")))
    sid = kwargs.get("sid", kwargs.get("session_id", kwargs.get("id")))
    for a in args:
        pa = None
        if isinstance(a, (str, Path)):
            try:
                pa = Path(a).expanduser()
            except Exception:
                pa = None
        if pi_dir is None and pa is not None and pa.is_dir():
            pi_dir = a
        elif sid is None:
            sid = a
    if pi_dir is None:
        pi_dir = os.path.join(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent"), "sessions")
    if sid is None:
        return {"events": [], "engine": "pi", "session_id": None}

    path = _pi_file_for_sid(pi_dir, sid)
    if not path or not path.is_file():
        return {"events": [], "engine": "pi", "session_id": sid, "error": "not found"}

    events = []
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                t = o.get("type")
                if t != "message":
                    # keep session_info as a lightweight system note? skip to match chat shape
                    continue
                m = o.get("message") or {}
                role = m.get("role")
                content = m.get("content")
                ts = m.get("timestamp") or o.get("timestamp")
                if role == "user":
                    events.append({
                        "type": "user_text",
                        "text": _pi_content_text(content),
                        "images": _pi_content_images(content),
                        "timestamp": ts,
                    })
                elif role == "assistant":
                    blocks = []
                    if isinstance(content, list):
                        for part in content:
                            if not isinstance(part, dict):
                                if isinstance(part, str) and part.strip():
                                    blocks.append({"kind": "text", "text": part})
                                continue
                            ptype = part.get("type")
                            if ptype == "text":
                                if part.get("text"):
                                    blocks.append({"kind": "text", "text": part.get("text")})
                            elif ptype == "thinking":
                                txt = part.get("thinking") or part.get("text") or ""
                                if txt:
                                    blocks.append({"kind": "thinking", "text": txt})
                            elif ptype in ("toolCall", "tool_call", "tool_use"):
                                name = (part.get("name") or part.get("toolName")
                                        or part.get("tool_name") or "Tool")
                                args = (part.get("arguments") or part.get("input")
                                        or part.get("args") or {})
                                if isinstance(args, str):
                                    detail = args
                                else:
                                    try:
                                        detail = json.dumps(args)
                                    except Exception:
                                        detail = str(args)
                                blocks.append({"kind": "tool_use", "name": name, "detail": detail})
                            elif ptype == "text" and part.get("text"):
                                blocks.append({"kind": "text", "text": part.get("text")})
                    elif isinstance(content, str) and content.strip():
                        blocks.append({"kind": "text", "text": content})
                    if blocks:
                        ev = {"type": "assistant", "blocks": blocks}
                        if ts is not None:
                            ev["timestamp"] = ts
                        events.append(ev)
                elif role in ("toolResult", "tool_result"):
                    events.append({
                        "type": "tool_result",
                        "text": _pi_content_text(content),
                        "timestamp": ts,
                    })
    except OSError:
        return {"events": [], "engine": "pi", "session_id": sid, "error": "read error"}

    # cap very large files: last 400 messages/events
    if len(events) > 400:
        events = events[-400:]
    return {"events": events, "engine": "pi", "session_id": sid}


# aliases for callers/tests that use a different name
read_pi_transcript = pi_transcript
get_pi_transcript = pi_transcript
pi_conversation = pi_transcript
pi_transcript_events = pi_transcript


# ---------------------------------------------------------------- repo resolution

_repo_cache: dict[str, tuple[float, tuple]] = {}
_REPO_TTL = 60.0


def resolve_repo(path):
    """Working folder -> (main_repo_path | None, method, worktree_name | None).

    method is "git" (read from .git / commondir, no subprocess), "heuristic"
    (folder gone: known worktree path patterns) or "none"."""
    if not path:
        return None, "none", None
    if isinstance(path, str) and path.startswith("/vm251/"):
        return "/vm251", "vm251", None
    hit = _repo_cache.get(path)
    if hit and time.time() - hit[0] < _REPO_TTL:
        return hit[1]
    res = _resolve_git(Path(path)) or _resolve_pattern(path) or (None, "none", None)
    _repo_cache[path] = (time.time(), res)
    return res


def _resolve_git(p: Path):
    try:
        if not p.exists():
            return None
        top = g = None
        for d in [p, *p.parents]:
            if (d / ".git").exists():
                top, g = d, d / ".git"
                break
            if str(d) == HOME:
                break
        if g is None:
            return None
        if g.is_dir():
            return str(top), "git", None
        txt = g.read_text(errors="replace").strip()
        if not txt.startswith("gitdir:"):
            return None
        gitdir = Path(txt.split(":", 1)[1].strip())
        if not gitdir.is_absolute():
            gitdir = (top / gitdir).resolve()
        common = gitdir
        if (gitdir / "commondir").is_file():
            common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
        main = common.parent if common.name == ".git" else common
        return str(main), "git", top.name
    except OSError:
        return None


def _resolve_pattern(path):
    for marker in ("/.claude/worktrees/", "/.worktrees/", "/worktrees/"):
        if marker in path:
            main, rest = path.split(marker, 1)
            return main, "heuristic", rest.split("/", 1)[0]
    head, base = os.path.split(path.rstrip("/"))
    if "-wt-" in base:
        main, wt = base.split("-wt-", 1)
        return os.path.join(head, main), "heuristic", wt
    if os.path.basename(head).endswith("-wt"):  # ~/projects/<repo>-wt/<package>
        return head[:-3], "heuristic", base
    return None


def claude_scratch_root(path):
    """Scratch-workspace root for a cwd, or None if it isn't one.

    A Claude desktop scratch workspace is
    <home>/Library/Application Support/Claude/scratch-workspaces/<dash-mangled
    name>, one folder per session and never a git repo. Return the root they
    share so callers can group them under a single name."""
    path = str(path or "")
    i = path.find(CLAUDE_SCRATCH_MARKER)
    return None if i < 0 else (path[:i] + CLAUDE_SCRATCH_MARKER).rstrip("/")


# ---------------------------------------------------------------- classification

_origin_cache: dict[str, str | None] = {}


def transcript_origin(row):
    """How a session was launched, from its transcript head.

    CCC's list API reports every Claude row as source=interactive, so read
    Claude's `entrypoint` (cli / sdk-cli / ...) or Codex's session_meta
    `source` (cli / exec / vscode). The head never changes: cache by path."""
    p = row.get("jsonl_path") or row.get("rollout_path")
    if not p:
        return None
    if p in _origin_cache:
        return _origin_cache[p]
    origin = None
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i > 8:
                    break
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if o.get("entrypoint"):
                    origin = str(o["entrypoint"])
                    break
                if o.get("type") == "session_meta":
                    s = (o.get("payload") or {}).get("source")
                    origin = "codex-" + (s if isinstance(s, str) else "other")
                    break
    except OSError:
        return None
    _origin_cache[p] = origin
    return origin


def is_scratch(r):
    paths = f"{r.get('folder_path') or ''} {r.get('session_cwd') or ''}"
    return ("/command-center/scratch" in paths
            or "-claude-command-center-scratch" in str(r.get("slug") or "")
            or r.get("folder_label") == "scratch")


def is_headless(r, origin):
    src = str(r.get("source") or "").lower()
    o = str(origin or "").lower()
    return src in ("sdk-cli", "exec") or o.startswith("sdk") or o == "codex-exec"


def prompt_key(r):
    t = re.sub(r"\s+", " ", str(r.get("first_message") or "")).strip().lower()
    return t[:80] if len(t) >= 20 else ""


def mtime_of(r):
    v = float(r.get("modified") or r.get("mtime") or 0)
    return v / 1000 if v > 1e11 else v


_TRANSCRIPT_TAIL = 256 * 1024
_TRANSCRIPT_MAX = 2 * 1024 * 1024
_transcript_cache: dict[str, tuple[tuple[int, int], dict | None]] = {}


def _event_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) / 1000 if value > 1e11 else float(value)
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _meaningful_event(o):
    """The state-relevant part of a Claude, Pi, or simple Codex JSONL event."""
    message = o.get("message") if isinstance(o.get("message"), dict) else {}
    payload = o.get("payload") if isinstance(o.get("payload"), dict) else {}
    outer = o.get("type")
    role = outer if outer in ("user", "assistant") else (message.get("role") if outer in (None, "message") else None)
    content = message.get("content")
    timestamp = o.get("timestamp") or message.get("timestamp")
    if role not in ("user", "assistant") and payload.get("type") == "message":
        role = payload.get("role")
        content = payload.get("content")
        timestamp = timestamp or payload.get("timestamp")
    if role not in ("user", "assistant"):
        return None
    if content is None:
        content = o.get("content")
    blocks = content if isinstance(content, list) else []
    last = blocks[-1] if blocks and isinstance(blocks[-1], dict) else {}
    kind = str(last.get("type") or ("text" if isinstance(content, str) else ""))
    kind = {"output_text": "text", "input_text": "text", "function_call": "tool_use",
            "reasoning": "thinking"}.get(kind, kind)
    texts = [str(p.get("text") or "") for p in blocks
             if isinstance(p, dict) and p.get("type") in ("text", "output_text")]
    text = str(content) if isinstance(content, str) else "\n".join(texts)
    tool = ""
    if kind == "tool_use" and isinstance(last, dict):
        tool = last.get("name") or ""
    return {"role": role, "kind": kind, "text": text, "tool": tool,
            "mtime": _event_time(timestamp)}


def _read_transcript_activity(path, st):
    size = st.st_size
    limit = min(_TRANSCRIPT_TAIL, size)
    while True:
        start = max(0, size - limit)
        with open(path, "rb") as fh:
            fh.seek(start)
            lines = fh.read(limit).decode("utf-8", errors="replace").splitlines()
        if start:
            lines = lines[1:]  # the tail normally starts midway through a JSON line
        for line in reversed(lines):
            try:
                event = _meaningful_event(json.loads(line))
            except (ValueError, TypeError, AttributeError):
                continue
            if event:
                return event
        if start == 0 or limit >= _TRANSCRIPT_MAX:
            return None
        limit = min(limit * 2, _TRANSCRIPT_MAX, size)


def transcript_activity(path):
    """Last real user/assistant transcript event, cached by file signature."""
    act = activity.read_activity(path)          # kept for callers of the old shape
    if act:
        last = act.get('last') or {}
        return {'mtime': act.get('mtime'), 'role': last.get('role'), 'kind': last.get('kind'),
                'tool': last.get('tool'), 'text': act.get('final_text') or ''}
    return None
    if not path:
        return None
    path = str(Path(path).expanduser())
    try:
        st = os.stat(path)
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    hit = _transcript_cache.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        event = _read_transcript_activity(path, st)
    except OSError:
        event = None
    _transcript_cache[path] = (sig, event)
    return event


def transcript_mtime(path):
    """Timestamp of the last real user/assistant event, or None."""
    event = transcript_activity(path)
    return event.get("mtime") if event else None


def clean(text, n=90):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t[:n] + ("…" if len(t) > n else "")


_version_cache = {"sig": None, "v": ""}


def app_version():
    """Short hash of the files the browser runs; changes whenever a new version is deployed."""
    files = [HERE / "static" / n for n in ("index.html", "chat.js", "chat.css")]
    sig = tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in files)
    if sig != _version_cache["sig"]:
        h = hashlib.sha1()
        for f in files:
            if f.exists():
                h.update(f.read_bytes())
        _version_cache.update(sig=sig, v=h.hexdigest()[:10])
    return _version_cache["v"]


def static_asset(name):
    """Resolve one file under static/ as (bytes, content-type), or None.

    Only the basename is ever used and only if the file exists, so a request
    for /__nav/../../etc/passwd can never leave the folder.
    """
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    f = HERE / "static" / name
    if not f.is_file():
        return None
    ctype = {"css": "text/css; charset=utf-8",
             "js": "application/javascript; charset=utf-8",
             "svg": "image/svg+xml", "png": "image/png",
             "webmanifest": "application/manifest+json"}.get(name.rsplit(".", 1)[-1], "text/plain; charset=utf-8")
    return f.read_bytes(), ctype


def short(path):
    return path.replace(HOME, "~", 1) if path else ""


# ---------------------------------------------------------------- tree

def is_running(r):
    """CCC flags every resumable Devin CLI session as live (no process behind it).
    Trust the flag for other engines, a real pid, or recent activity."""
    if not r.get("is_live"):
        return False
    return (str(r.get("engine")) != "devin" or bool(r.get("spawn_pid"))
            or time.time() - mtime_of(r) < 600)


ASK_RE = activity.ASK_RE



def session_state(r, event=None, now=None, dismissed_ts=None):
    """Thin wrapper using activity.state."""
    return activity.state(r, event, now or time.time(), running=is_running(r), dismissed_ts=dismissed_ts)[0]
    # fallback old
    now = now or time.time()
    if r.get("needs_approval") or r.get("question_waiting"):
        return "needs-you"
    if r.get("source") == "outsourcerer" and r.get("job_status") in ("launching", "running"):
        return "working"
    mtime = event.get("mtime") if event and event.get("mtime") is not None else mtime_of(r)
    age = now - mtime
    if event and event.get("role") == "assistant" and event.get("kind") == "tool_use" and event.get("tool") in ("AskUserQuestion", "ExitPlanMode") and age < 3 * 86400:
        return "needs-you"
    if is_running(r) and (r.get("pending_tool") or r.get("tool_pending") or r.get("pending_tool_use")):
        return "working"
    if event and age < 15 * 60:
        if event.get("role") == "user" or (event.get("role") == "assistant"
                                           and event.get("kind") in ("tool_use", "thinking")):
            return "working"
    if (event and event.get("role") == "assistant" and event.get("kind") == "text"
            and age < 3 * 86400 and ASK_RE.search(event.get("text") or "")):
        return "needs-you"
    return "resting" if age <= 86400 else "dormant"


def build_tree(rows, state, window, orca_ws, ccc_base, batch_min=3, now=None, show_hidden=False,
               desktop=None, auto_titles=None, desktop_group=None, always=None, archived_sids=None):
    """always: a session key, or a set of them, never filtered out or hidden (the co-pilot, project owners). desktop_group: CLI session id -> Claude desktop sidebar group. Placement order:
    an explicit move, then the desktop group (its mapped project, or its own), then the folder."""
    now = now or time.time()
    cutoff = now - WINDOWS[window] if WINDOWS.get(window) else 0
    always = {always} if isinstance(always, str) else set(always or ())

    def is_always(r):
        return bool(always) and "%s:%s" % (r.get("engine") or "claude", r.get("session_id")) in always

    def transcript_path(r):
        return r.get("jsonl_path") or r.get("rollout_path")

    def candidate(r):
        if mtime_of(r) >= cutoff or is_running(r) or is_always(r):
            return True
        path = transcript_path(r)
        try:
            return bool(path) and os.stat(Path(path).expanduser()).st_mtime >= cutoff
        except OSError:
            return False

    # Stat everything if necessary, but only read transcripts that can be in the window.
    candidates = [r for r in rows if candidate(r)]
    activities = {id(r): activity.read_activity(transcript_path(r)) for r in candidates if transcript_path(r)}

    def true_mtime(r):
        event = activities.get(id(r))
        return event.get("mtime") if event and event.get("mtime") is not None else mtime_of(r)

    inwin = [r for r in candidates if true_mtime(r) >= cutoff or is_always(r)]

    hidden = collections.Counter()
    keep, origins = [], {}
    for r in inwin:
        if is_always(r):
            keep.append(r)
            origins[id(r)] = transcript_origin(r)
        elif r.get("trashed") or r.get("archived") or str(r.get("session_id") or "") in (archived_sids or ()):
            hidden["Archived or trashed"] += 1
        elif is_scratch(r):
            hidden["CCC's own title-generation runs"] += 1
        else:
            keep.append(r)
            origins[id(r)] = transcript_origin(r)

    pk_count = collections.Counter(prompt_key(r) for r in keep if prompt_key(r))
    singles, batches = [], collections.defaultdict(list)
    for r in keep:
        pk = prompt_key(r)
        if is_always(r):
            singles.append(r)
        elif pk and pk_count[pk] >= batch_min:
            batches[pk].append(r)
        elif is_headless(r, origins[id(r)]):
            hidden["Headless runs (claude -p, codex exec)"] += 1
        else:
            singles.append(r)

    nick = state["nicknames"]
    assign = state["assign"]
    moved = state.get("moved") or {}
    dmap = state.get("desktop_map") or {}
    method_ct = collections.Counter()
    unresolved = collections.Counter()
    repos = {}

    def dgroup(r):
        return (desktop_group or {}).get(str(r.get("session_id") or "")) if str(r.get("engine") or "claude") == "claude" else None

    def place(r, item_key=None):
        cwd = r.get("session_cwd") or r.get("folder_path") or ""
        dg = dgroup(r) if item_key not in moved else None
        if item_key in moved or dg:
            key = moved[item_key] if item_key in moved else dmap.get(dg) or DESKTOP_PREFIX + dg
            name = key.split(":", 1)[1] if ":" in key and not key.startswith("/") else Path(key).name
            method_ct["moved" if item_key in moved else "desktop-group"] += 1
            repo = repos.setdefault(key, {"key": key, "name": state.get("repo_names", {}).get(key) or name,
                                          "orig_name": name, "path": short(key) if key.startswith("/") else "",
                                          "items": []})
            return repo, cwd, None, None
        scratch = claude_scratch_root(cwd)
        ws = orca.workspace_for(orca_ws, cwd, r.get("git_branch") or r.get("branch") or "")
        main, method, wt = resolve_repo(cwd)
        if scratch:
            main, method, wt = CLAUDE_SCRATCH_KEY, "claude-scratch", None
        elif not main and ws and ws.get("repo_path"):
            main, method, wt = ws["repo_path"], "orca", Path(ws["path"]).name
        if not main and str(r.get("engine")) == "devin":
            label = r.get("folder_label") or r.get("folder_label_chip") or "Devin"
            main, method = "devin:" + label, "devin"
        method_ct[method] += 1
        if main == CLAUDE_SCRATCH_KEY:
            key, name, path = CLAUDE_SCRATCH_KEY, CLAUDE_SCRATCH_NAME, short(scratch)
        elif main == "/vm251":
            key, name, path = "/vm251", "Server .251", "/vm251"
        elif main:
            key, name, path = main, (main[6:] if main.startswith("devin:") else Path(main).name), short(main)
        else:
            unresolved[short(cwd) or "(no folder)"] += 1
            # last path component: CCC's folder_label is often a dash-mangled path
            label = Path(cwd).name or r.get("folder_label") or "unknown"
            key, name, path = "folder:" + label, label, short(cwd)
        repo = repos.setdefault(key, {"key": key, "name": state.get("repo_names", {}).get(key) or name,
                                      "orig_name": name, "path": path, "items": []})
        return repo, cwd, wt, ws

    def group_for(item_key, repo_key, ws):
        a = assign.get(item_key)
        if a and a.get("repo") == repo_key and a.get("group"):
            return a["group"], "manual"
        if ws:
            return ws["name"], "orca"
        return UNGROUPED, "none"

    def base_item(r, item_key, repo, cwd, wt, ws):
        group, gsrc = group_for(item_key, repo["key"], ws)
        sid = str(r.get("session_id") or "")
        engine = str(r.get("engine") or "claude")
        original = (r.get("display_name") if r.get("name_overridden") else None) \
            or r.get("display_name") or r.get("ai_title") or clean(r.get("first_message")) \
            or f"(untitled {sid[:8]})"
        dt = (desktop or {}).get(sid) if engine == "claude" else None
        name = nick.get(item_key) or ""
        if dt:
            original = dt
            if name and name == (auto_titles or {}).get(item_key):
                name = ""
        tri = state.get("triage", {}).get(item_key) or {}
        dismissed_ts = None
        if tri.get("label") == "dismissed" and tri.get("by") == "you":
            dismissed_ts = tri.get("ts")
        act = activities.get(id(r))
        try:
            st_res, reason_res, stopped_reason_res = activity.state(r, act, now, running=is_running(r), dismissed_ts=dismissed_ts)
        except Exception:
            st_res = session_state(r, act, now, dismissed_ts=dismissed_ts)
            reason_res = ""
            stopped_reason_res = None
        needs_reason = reason_res if st_res == "needs-you" else ""
        stopped = bool(stopped_reason_res)
        return {
            "key": item_key, "sid": sid, "engine": engine,
            "original": clean(original, 140),
            "nick": name,
            "moved": item_key in moved,
            "desktop_group": dgroup(r) or "",
            "live": is_running(r),
            "pinned": bool(state.get("pinned", {}).get(item_key)),
            "notes": len(state.get("notes", {}).get(item_key) or []),
            "last_note": ((state.get("notes", {}).get(item_key) or [{}])[-1].get("text") or "")[:200],
            "triage": tri.get("label") or "",
            "triage_reason": tri.get("reason") or "",
            "triage_by": tri.get("by") or "",
            "needs_you": bool(st_res == "needs-you" or r.get("needs_approval") or r.get("question_waiting")),
            "state": st_res,
            "needs_reason": needs_reason,
            "stopped": stopped,
            "stopped_reason": stopped_reason_res or "",
            "mtime": true_mtime(r),
            "cost": float(r.get("cost_usd") or 0),
            "cwd": short(cwd), "branch": r.get("git_branch") or r.get("branch") or "",
            "wt": wt or r.get("worktree_label") or "",
            "ccc_label": r.get("folder_label") or r.get("folder_label_chip") or "",
            "group": group, "group_source": gsrc,
            "orca_workspace": ws["name"] if ws else "",
            "orca_path": (ws.get("path") or "") if ws else "",
            "sid_raw": sid,
            "open_url": (f"{ccc_base}/?ccc_popout=conversation&conv={urllib.parse.quote(sid)}"
                         if engine != "pi" and sid else ""),
            "file": short(r.get("jsonl_path") or ""),
        }

    for r in singles:
        key = f"{r.get('engine') or 'claude'}:{r.get('session_id')}"
        repo, cwd, wt, ws = place(r, key)
        repo["items"].append(base_item(r, key, repo, cwd, wt, ws))

    for pk, runs in batches.items():
        runs.sort(key=true_mtime, reverse=True)
        head = runs[0]
        repo, cwd, wt, ws = place(head)
        key = "batch:" + hashlib.sha1((repo["key"] + "|" + pk).encode()).hexdigest()[:12]
        item = base_item(head, key, repo, cwd, wt, ws)
        # compute batch states with activity
        run_states_new = []
        for x in runs:
            tri_x = state.get("triage", {}).get(f"{x.get('engine') or 'claude'}:{x.get('session_id')}") or {}
            dismissed_ts_x = tri_x.get('ts') if (tri_x.get('label') == 'dismissed' and tri_x.get('by') == 'you') else None
            try:
                stx, _, _ = activity.state(x, activities.get(id(x)), now, running=is_running(x), dismissed_ts=dismissed_ts_x)
            except Exception:
                stx = session_state(x, activities.get(id(x)), now, dismissed_ts=dismissed_ts_x)
            run_states_new.append(stx)
        item.update({
            "original": clean(head.get("first_message"), 140),
            "batch": len(runs),
            "live": any(is_running(x) for x in runs),
            "state": ("needs-you" if "needs-you" in run_states_new else
                      "working" if "working" in run_states_new else item["state"]),
            "cost": sum(float(x.get("cost_usd") or 0) for x in runs),
            "runs": [{"sid": str(x.get("session_id")), "engine": x.get("engine") or "",
                      "mtime": true_mtime(x), "live": is_running(x),
                      "state": run_states_new[i] if i < len(run_states_new) else session_state(x, activities.get(id(x)), now),
                      "open_url": f"{ccc_base}/?ccc_popout=conversation&conv={urllib.parse.quote(str(x.get('session_id')))}"}
                     for i,x in enumerate(runs[:50])],
        })
        repo["items"].append(item)

    user_hidden = 0
    hmap = state.get("hidden", {})

    # A hidden item that went live again (or is waiting on the user) is signal, not
    # noise, so it comes back on its own. Hides stay as tombstones; this only lifts
    # the ones whose subject became active again.
    live_items, live_groups, live_repos = set(), set(), set()
    for repo in repos.values():
        for it in repo["items"]:
            if not (it.get("live") or it.get("needs_you")):
                continue
            live_items.add(it["key"])
            live_groups.add(repo["key"] + "|" + it["group"])
            live_repos.add(repo["key"])
            for run in it.get("runs") or []:
                live_items.add("%s:%s" % (run.get("engine"), run.get("sid")))
    resurface = []
    for k in hmap:
        if k.startswith("r:"):
            if k[2:] in live_repos:
                resurface.append(k)
        elif k.startswith("g:"):
            if k[2:] in live_groups:
                resurface.append(k)
        elif k in live_items:
            resurface.append(k)
    if resurface:
        hmap = {k: v for k, v in hmap.items() if k not in set(resurface)}

    for repo in repos.values():
        kept = []
        repo_hidden = bool(hmap.get("r:" + repo["key"]))
        for it in repo["items"]:
            if it["key"] not in always and (repo_hidden or hmap.get(it["key"]) or hmap.get("g:%s|%s" % (repo["key"], it["group"]))):
                user_hidden += 1
                if not show_hidden:
                    continue
                it["hidden"] = True
            kept.append(it)
        repo["items"] = kept

    out_repos = []
    pmap = state.get("pinned", {})
    repo_order = list((state.get("repo_order") or []))
    repo_order_set = set(repo_order)
    group_order_map = state.get("group_order") or {}
    for repo in repos.values():
        if not repo["items"]:
            continue
        manual = state["groups"].get(repo["key"], [])
        by_group = collections.defaultdict(list)
        for it in repo["items"]:
            by_group[it["group"]].append(it)
        gorder = group_order_map.get(repo["key"]) or []
        gorder_set = set(gorder)
        names_manual_ordered = [g for g in gorder if g in by_group and g != UNGROUPED and g in gorder_set]
        names_rest = sorted((g for g in by_group if g != UNGROUPED and g not in gorder_set),
                            key=lambda g: (not pmap.get("g:%s|%s" % (repo["key"], g)), g.lower()))
        names = names_manual_ordered + names_rest
        groups = []
        for g in names + ([UNGROUPED] if UNGROUPED in by_group else []):
            state_rank = {"needs-you": 0, "working": 1}
            items = sorted(by_group[g], key=lambda x: (not x["pinned"], state_rank.get(x["state"], 2), -x["mtime"]))
            srcs = {x["group_source"] for x in items}
            if "manual" in srcs or (not items and g in manual):
                source = "manual"
            elif "orca" in srcs:
                source = "orca"
            else:
                source = "none"
            groups.append({"name": g, "source": source, "items": items,
                           "hidden": bool(hmap.get("g:%s|%s" % (repo["key"], g))),
                           "pinned": bool(pmap.get("g:%s|%s" % (repo["key"], g))),
                           "orca_path": next((x["orca_path"] for x in items if x.get("orca_path")), "")})
        all_items = repo["items"]
        out_repos.append({
            "key": repo["key"], "name": repo["name"], "orig_name": repo["orig_name"], "path": repo["path"],
            "hidden": bool(hmap.get("r:" + repo["key"])),
            "pinned": bool(pmap.get("r:" + repo["key"])),
            "count": len(all_items),
            "live": sum(1 for x in all_items if x["live"]),
            "working": sum(1 for x in all_items if x["state"] == "working"),
            "needs_you": sum(1 for x in all_items if x["state"] == "needs-you"),
            "cost": round(sum(x["cost"] for x in all_items), 2),
            "latest": max((x["mtime"] for x in all_items), default=0),
            "groups": groups,
            "group_names": sorted(set(manual) | set(names), key=str.lower),
        })
    ordered = []
    seen_r = set()
    for k in repo_order:
        for r in out_repos:
            if r["key"] == k and k not in seen_r:
                ordered.append(r)
                seen_r.add(k)
                break
    rest = [r for r in out_repos if r["key"] not in seen_r]
    rest.sort(key=lambda r: (not r["pinned"], -r["latest"]))
    out_repos = ordered + rest

    return {
        "window": window,
        "shown": sum(r["count"] for r in out_repos),
        "in_window": len(inwin),
        "hidden": [{"label": k, "count": v} for k, v in hidden.most_common()],
        "hidden_total": sum(hidden.values()),
        "user_hidden": user_hidden,
        "resurface": resurface,
        "icons": state.get("icons", {}),
        "diagnostics": {
            "resolution": dict(method_ct),
            "unresolved": unresolved.most_common(20),
            "engines": dict(collections.Counter(
                f"{r.get('engine') or '?'}/{origins.get(id(r)) or r.get('source') or '?'}" for r in keep)),
        },
        "repos": out_repos,
    }


# ---------------------------------------------------------------- project owners (docs/owners.md)

OWNER_STALE_H = 24          # a status older than this is stale
_owner_cache = {}           # status.json path -> (mtime, parsed); keeps /api/tree from re-reading files


def owner_root():
    return Path(os.environ.get("OWNER_DIR") or "~/.ccc-navigator/owners").expanduser()


def owner_slug(repo):
    """Folder name of a project's owner: the basename of its key without a folder:/desktop: prefix,
    path-safe (same rule as bin/owner.py)."""
    base = re.sub(r"^[a-z]+:", "", os.path.basename(str(repo or "").rstrip("/")))
    return re.sub(r"[^A-Za-z0-9_.-]", "_", base).lstrip(".") or "_"


def owner_status(repo):
    """The project's status.json (None when missing or unreadable), cached by mtime."""
    path = owner_root() / owner_slug(repo) / "status.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        _owner_cache.pop(str(path), None)
        return None
    hit = _owner_cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text())
        data = data if isinstance(data, dict) else None
    except (OSError, ValueError):
        data = None
    _owner_cache[str(path)] = (mtime, data)
    return data


def owner_status_ts(status):
    """updated_at of a status as epoch seconds, or None."""
    try:
        return datetime.datetime.fromisoformat(str((status or {}).get("updated_at") or "")).timestamp()
    except ValueError:
        return None


def owner_log(repo, actor, text, when=None):
    """Append `- YYYY-MM-DD HH:MM [actor] text` to the project's log.md."""
    d = owner_root() / owner_slug(repo)
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(when or time.time()))
    with open(d / "log.md", "a") as f:
        f.write("- %s [%s] %s\n" % (stamp, actor, " ".join(str(text).split())))


def owner_info(repo, key, turn=None, now=None):
    """The tree's `owner` field. turn: (start, end) of the owner's last finished turn, when known."""
    now = now or time.time()
    st = owner_status(repo)
    ts = owner_status_ts(st)
    out = {"key": key, "summary": "", "state": "", "updated_at": None, "stale": True, "problem": "no status yet"}
    if not st or ts is None:
        return out
    out.update(summary=str(st.get("summary") or ""), state=str(st.get("state") or ""),
               updated_at=st.get("updated_at"), stale=False, problem="")
    start = (turn or (None, None))[0]
    if start and ts < start:            # its last turn ended without writing a status
        out.update(stale=True, problem="no status this turn")
    elif now - ts > OWNER_STALE_H * 3600:
        out.update(stale=True, problem="status %dh old" % ((now - ts) // 3600))
    return out


# ---------------------------------------------------------------- supervisor (docs/supervisor.md)

SUPERVISOR_PY = HERE.parent / "bin" / "supervisor.py"
SUPERVISOR_ACTIONS = ("pause", "resume", "wake", "engine", "night", "feedback", "stop")
SUPERVISOR_ENGINES = ("session", "jobs")


def supervisor_dir():
    return Path(os.environ.get("SUPERVISOR_DIR") or "~/.ccc-navigator/supervisor").expanduser()


def supervisor_view(tail=20):
    """GET /api/supervisor: {register, digest_at, paused, paused_projects, last_cycle, cycles_tail, night,
    engine_default, jobs}, read from the files bin/supervisor.py writes (same shape as `supervisor.py status --json`).
    jobs is None unless an owner runs as free-model jobs: {running, max, held, night, providers}."""
    d = supervisor_dir()

    def read(name):
        try:
            v = json.loads((d / name).read_text())
            return v if isinstance(v, dict) else {}
        except (OSError, ValueError):
            return {}
    try:
        lines = [ln for ln in (d / "cycles.log").read_text().splitlines() if ln.strip()][-tail:]
    except OSError:
        lines = []
    st, reg = read("state.json"), read("register.json")
    eng = str(st.get("engine_default") or "").lower()
    return {"register": reg.get("rows") or [], "digest_at": read("digest.json").get("generated_at"),
            "paused": bool(st.get("paused")), "paused_projects": st.get("paused_projects") or [],
            "last_cycle": st.get("last_cycle"), "cycles_tail": lines,
            "night": bool(st.get("night")), "engine_default": eng if eng in SUPERVISOR_ENGINES else "session",
            "jobs": reg.get("jobs") if isinstance(reg.get("jobs"), dict) else None}


DESK_FRESH_S = 2 * 3600


def desk_open(now=None):
    """A supervisor is on duty: bin/supervisor.py is not paused and ran in the last two hours (a cycle, or its
    heartbeat while it sleeps through the quiet hours). Only then do shared problems wait on its desk; otherwise
    they go to the owner (decisions.py)."""
    try:
        st = json.loads((supervisor_dir() / "state.json").read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(st, dict) or st.get("paused"):
        return False
    seen = []
    for k in ("last_cycle", "heartbeat"):
        try:
            seen.append(datetime.datetime.fromisoformat(str(st.get(k))).timestamp())
        except (ValueError, TypeError):
            pass
    return bool(seen) and (now or time.time()) - max(seen) < DESK_FRESH_S


def orca_pages_view(app):
    """GET /api/orca/pages: the browser pages open in Orca right now, grouped by workspace.
    Read-only mirror of Orca's own tab state — a page appears while its tab is open and
    leaves when it closes; nothing here is stored, hidden or deleted by the Navigator."""
    pages, meta = orca.load_pages(app.args.orca_dir)
    ws, _ = orca.load_workspaces(app.args.orca_dir)
    names = (app.state.snapshot().get("repo_names") or {})
    groups = {}
    for p in pages:
        # exact path first: workspace_for's prefix match would fold /x/proj-wt into /x/proj
        w = next((x for x in ws if x["path"] == p["path"]), None) or orca.workspace_for(ws, p["path"])
        if w:
            repo_key, repo_name, ws_name = w["repo_path"] or w["path"], w["repo_name"], w["name"]
        else:
            repo_key = p["path"]
            repo_name, ws_name = Path(p["path"]).name, ""
        if not repo_key:
            continue
        gk = repo_key + "::" + ws_name
        g = groups.setdefault(gk, {"repo": repo_key, "project": names.get(repo_key) or repo_name
                                   or Path(repo_key).name, "workspace": ws_name,
                                   "path": (w["path"] if w else p["path"]), "pages": []})
        g["pages"].append({"id": p["id"], "url": p["url"], "title": p["title"],
                           "favicon": p["favicon"], "created_at": p["created_at"]})
    out = sorted(groups.values(), key=lambda g: (g["project"].lower(), g["workspace"].lower()))
    return {"ok": not meta.get("error"), "found": bool(meta.get("found")),
            "count": len(pages), "groups": out, "meta": meta, "at": time.time()}


REPORT_BYTES = 400_000


def reports_list():
    """GET /api/reports: {reports: [{name, mtime, size}]} newest first. Only the morning reports the night watchdog
    writes into the supervisor folder (morning-report-YYYY-MM-DD.md); nothing else there is ever served."""
    out = []
    try:
        for p in supervisor_dir().glob("morning-report-*.md"):
            name = p.stem
            if alerts.REPORT_RE.match(name) and p.is_file() and not p.is_symlink():
                st = p.stat()
                out.append({"name": name, "mtime": st.st_mtime, "size": st.st_size})
    except OSError:
        pass
    return {"reports": sorted(out, key=lambda r: r["name"], reverse=True)}


def report_read(name):
    """GET /api/report?name=: {name, text, mtime}; no name = the newest. -> (http status, body)."""
    name = str(name or "").strip()
    if not name:
        rows = reports_list()["reports"]
        if not rows:
            return 404, {"ok": False, "error": "no morning report yet"}
        name = rows[0]["name"]
    if not alerts.REPORT_RE.match(name):
        return 400, {"ok": False, "error": "report must be morning-report-YYYY-MM-DD"}
    p = supervisor_dir() / (name + ".md")
    try:
        if p.is_symlink() or not p.is_file():
            return 404, {"ok": False, "error": "no such report"}
        text = p.read_bytes()[:REPORT_BYTES].decode("utf-8", "replace")
        return 200, {"ok": True, "name": name, "text": text, "mtime": p.stat().st_mtime}
    except OSError:
        return 404, {"ok": False, "error": "no such report"}


def supervisor_run(body, actor, nav_url):
    """POST /api/supervisor: runs bin/supervisor.py. -> (http status, result).
    {action: pause|resume, project?} | {action: wake, project, reason?} | {action: engine, project (or "all"),
    engine: session|jobs} | {action: night, on: bool} | {action: feedback, project, text} | {action: stop}."""
    action = str(body.get("action") or "").strip()
    project = str(body.get("project") or "").strip()[:300]
    reason = str(body.get("reason") or "").strip()[:500]
    if action not in SUPERVISOR_ACTIONS:
        return 400, {"ok": False, "error": "action must be one of: " + ", ".join(SUPERVISOR_ACTIONS)}
    if action in ("wake", "engine", "feedback") and not project:
        return 400, {"ok": False, "error": "%s needs a project" % action}
    if action == "engine":
        engine = str(body.get("engine") or "").strip().lower()
        if engine not in SUPERVISOR_ENGINES:
            return 400, {"ok": False, "error": "engine must be one of: " + ", ".join(SUPERVISOR_ENGINES)}
        argv = ["--", project, engine]
    elif action == "night":
        if not isinstance(body.get("on"), bool):
            return 400, {"ok": False, "error": "night needs on: true or false"}
        argv = ["on" if body["on"] else "off"]
    elif action == "feedback":
        text = " ".join(str(body.get("text") or "").split())[:2000]
        if not text:
            return 400, {"ok": False, "error": "feedback needs a text"}
        argv = ["--", project, text]
    elif action == "stop":
        argv = []
    else:
        argv = (["--reason=" + reason] if action == "wake" and reason else []) + (["--", project] if project else [])
    # what the request says comes after "--" (or inside --reason=...): it is never read as an option
    argv = [sys.executable, str(SUPERVISOR_PY), action, "--json"] + argv
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=420 if action == "stop" else 330,
                           env=dict(os.environ, NAV_ACTOR=actor, CCC_NAV_URL=nav_url))
        res = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        return 500, {"ok": False, "error": "supervisor.py failed: %s" % e}
    res = res if isinstance(res, dict) else {"ok": False, "error": "unexpected output"}
    res["action"] = action
    res["supervisor"] = supervisor_view()
    return (200 if res.get("ok") else 400), res


# ---------------------------------------------------------------- loud alerts (alerts.py, docs/supervisor.md)

ALARM_STATE = os.environ.get("ALERT_ALARM_STATE", os.path.expanduser("~/.ccc-navigator/alarm.json"))


def alarm_mute_until():
    """When the alarm is muted until (epoch s, 0 = not muted). Shared with bin/alert-alarm.py, the Mac voice."""
    try:
        with open(ALARM_STATE) as f:
            return float(json.load(f).get("mute_until") or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


def alarm_mute(minutes):
    """POST /api/alerts/mute {minutes}: mute the page chime and the Mac voice on every device; 0 unmutes."""
    try:
        minutes = max(0, min(24 * 60, int(minutes)))
    except (TypeError, ValueError):
        minutes = 60
    try:
        with open(ALARM_STATE) as f:
            st = json.load(f)
        if not isinstance(st, dict):
            st = {}
    except (OSError, ValueError):
        st = {}
    st["mute_until"] = time.time() + minutes * 60 if minutes else 0
    os.makedirs(os.path.dirname(ALARM_STATE), exist_ok=True)
    tmp = ALARM_STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, ALARM_STATE)
    return {"ok": True, "mute_until": st["mute_until"]}


def alerts_view(app):
    """GET /api/alerts: {open: newest first, acked: last 20, mute_until}."""
    return dict(app.alerts.list(), ok=True, mute_until=alarm_mute_until())


def alert_raise(app, body, actor):
    """POST /api/alerts/raise {title, body?, link?: {kind, ref}, key?}: dedupes on key (alerts.py)."""
    res = app.alerts.raise_alert(body.get("title"), body.get("body"), body.get("link"), body.get("key"), by=actor)
    a = res["alert"]
    if res["raised"]:
        res["change"] = app.changes.record(actor, "alert.raise", {"id": a["id"], "key": a["key"]}, {},
                                           {"alerts": {a["id"]: "open"}}, undoable=False)
    return dict(res, ok=True)


def alert_ack(app, body, actor, why=""):
    """POST /api/alerts/ack {id} | {all: true}; also {link} from answer_decision. -> {ok, acked: [ids], change?}."""
    link = body.get("link") if isinstance(body.get("link"), dict) else None
    hit = app.alerts.ack(str(body.get("id") or "").strip() or None, body.get("all") is True, by=actor, link=link)
    out = {"ok": True, "acked": [a["id"] for a in hit]}
    if hit:
        params = {"ids": out["acked"]}
        if why:
            params["why"] = why
        out["change"] = app.changes.record(actor, "alert.ack", params, {"alerts": {i: "open" for i in out["acked"]}},
                                           {"alerts": {i: "acked" for i in out["acked"]}}, undoable=False)
    return out


# ---------------------------------------------------------------- http

class App:
    def __init__(self, args):
        self.args = args
        self.ccc = CCCSource(args.ccc)
        self.state = State(Path(args.state).expanduser())
        home = Path(args.state).expanduser().parent       # a test instance with its own --state keeps its own files
        self.inbox = decisions.Inbox(
            os.environ.get("CCC_NAV_DECISIONS") or home / "decisions.json",
            os.environ.get("CCC_NAV_ANSWERS") or home / "answers.json",
            os.environ.get("CCC_NAV_WATCHTOWER_DECISIONS",
                           "~/projects/standup-os/watchtower/decisions.json"))
        self.changes = changes.ChangeLog(os.environ.get("CCC_NAV_CHANGES") or home / "changes.jsonl")
        self.alerts = alerts.Alerts(os.environ.get("CCC_NAV_ALERTS") or home / "alerts.json")
        self.presence = presence.Presence()   # who is looking at the Navigator right now
        self.voice = voice.Voice(home / "voice")
        self._last_text = {}
        self.file_cache = home / "file-cache.json"
        load_file_caches(self.file_cache)
        self._build = threading.RLock()   # one tree build at a time: parallel cold builds each re-read everything
        self._saved = {"at": time.time(), "busy": False}
        self._hook_lock, self._hook_pending, self._hook_done, self._hook_worker = threading.Lock(), set(), {}, None
        self._owner_turns = {}    # owner session key -> [start, end] of its last finished turn (Stop hooks)
        self._owner_lock = threading.Lock()

    def moved(self, sid):
        """A Claude session whose log exists in two folders: a CCC send would resume the wrong copy and
        fork it, unseen by the Claude app (2026-10-31). Safe only while CCC carries
        ccc-patches/newest_copy.py (a `brew upgrade ccc` drops it); otherwise the Claude app answers."""
        return bool(sid) and sid in transcript_copies() and not ccc_patched()

    def moved_reply(self, sid, text):
        out = {"ok": False, "error": "moved", "text": text,
               "message": "This session moved folders, so only the Claude app can answer it safely."}
        out.update({k: v for k, v in desktop_links(sid).items() if k in ("url", "mac_url")})
        return out

    def deliver(self, session_key, text):
        """Send text into an agent session: Pi by resuming it, everything else through CCC. -> short status."""
        engine, _, sid = str(session_key or "").partition(":")
        if not sid:
            return "no-session"
        if engine == "pi":
            r = pi_run.send(self.args.pi_dir, sid, text)
            return "sent" if r.get("ok") else "failed: " + str(r.get("error"))
        if engine == "opencode":
            r = opencode_run.send(sid, text)
            return "sent" if r.get("ok") else "failed: " + str(r.get("error"))
        if self.moved(sid):
            return "moved"
        if engine == "devin":
            result = devin_delivery.deliver(sid, text, self.ccc.base, self.ccc.rows()[0])
            if result is not None:
                if result.get("uncertain"):
                    return "delivery uncertain; check Orca before sending again"
                return ("queued" if result.get("ok") else "failed: " + result.get("error", "delivery failed"))
        try:
            body = json.dumps({"session_id": sid, "text": text, "mode": "send"}).encode()
            base = urllib.parse.urlparse(self.ccc.base)
            c = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=15)
            c.request("POST", "/api/inject-input", body=body, headers={"Content-Type": "application/json", "Host": base.netloc})
            r = c.getresponse(); out = r.read(); c.close()
            ok = r.status < 300 and json.loads(out or b"{}").get("ok", True) is not False
            return "sent" if ok else "failed: HTTP %d" % r.status
        except Exception as e:
            return "failed: %s" % e

    def decisions_view(self):
        """GET /api/decisions: the inbox with who holds each question, and a session to open for each."""
        out = self.inbox.list(desk_open=desk_open())
        for d in (out.get("open") or []) + (out.get("went_ahead") or []):
            d["open_session"] = self.decision_session(d)
        return out

    def _tell(self, d, rec):
        """Send an answer to the session that asked, when the question names one. -> short status."""
        return self.deliver(d.get("session"), decisions.message_for(d, rec)) if d and d.get("session") else "recorded"

    def _ack_decision(self, did, actor, why):
        try:        # the answer stands even if its alerts cannot be acked now (the banner's ack still works)
            return alert_ack(self, {"link": {"kind": "decision", "ref": did}}, actor, why=why)["acked"]
        except (OSError, alerts.AlertError, changes.ChangeError):
            return []

    def answer_decision(self, b, actor):
        did = str(b.get("id") or "")
        d = self.inbox.get(did)
        same = self.inbox.same_problem(did)
        rec, before = self.inbox.answer(did, b.get("choice"), b.get("note"), by=actor)
        cid = self.changes.record(actor, "decision.answer", {"id": did, "choice": rec["choice"]},
                                  {"answers": {did: before}}, {"answers": {did: rec}})
        delivery = self._tell(d, rec)
        acked = self._ack_decision(did, actor, "decision answered")
        covered = []
        for q in same:      # the same problem asked by other projects: one answer closes them all
            opts = [str(o) for o in q.get("options") or []]
            note = ("Same problem as %s, which was answered: %s. %s" % (did, rec["choice"], rec["note"])).strip()
            try:
                r2, b2 = self.inbox.answer(q["id"], rec["choice"] if rec["choice"] in opts else "other", note,
                                           by=actor, extra={"same_as": did}, only_open=True)
            except decisions.DecisionError:
                continue
            self.changes.record(actor, "decision.answer", {"id": q["id"], "choice": r2["choice"], "same_as": did},
                                {"answers": {q["id"]: b2}}, {"answers": {q["id"]: r2}})
            self._tell(q, r2)
            acked += self._ack_decision(q["id"], actor, "decision answered")
            covered.append(q["id"])
        return {"ok": True, "id": did, "answer": rec, "change": cid, "delivery": delivery, "alerts_acked": acked,
                "covered": covered}

    def sort_decision(self, b, actor):
        """POST /api/decisions/sort {id, kind, default?, undo?, topic?, deadline?}: say what kind a question is."""
        did = str(b.get("id") or "")
        rec, before = self.inbox.sort(did, b.get("kind"), b.get("default"), b.get("undo"), b.get("topic"),
                                      b.get("deadline"), by=actor)
        cid = self.changes.record(actor, "decision.sort", {"id": did, "kind": rec["kind"]},
                                  {"triage_kinds": {did: before}}, {"triage_kinds": {did: rec}}, undoable=False)
        d = next((x for x in self.decisions_view()["open"] if x["id"] == did), None)
        return {"ok": True, "id": did, "sorted": rec, "decision": d, "change": cid}

    def apply_defaults(self, dry=False, now=None):
        """Record the default of every approval whose time has come, while the switch is on.
        -> {ok, on, dry_run, applied: [{id, choice, change?, delivery?}]}"""
        out = {"ok": True, "on": self.inbox.auto_on(), "dry_run": bool(dry), "applied": []}
        if not out["on"]:
            return out
        for d in self.inbox.due_defaults(now):
            if dry:
                out["applied"].append({"id": d["id"], "choice": d["default"]})
                continue
            try:
                rec, _ = self.inbox.apply_default(d["id"], now)
            except decisions.DecisionError:
                continue        # answered, reopened or switched off a moment ago: that wins
            except OSError as e:    # this one could not be written; the others still get their turn
                out.setdefault("failed", []).append({"id": d["id"], "error": "%s: %s" % (type(e).__name__, e)})
                continue
            item = {"id": d["id"], "choice": rec["choice"], "change": None}
            try:        # it went ahead: whatever fails from here on, the asker is still told
                item["change"] = self.changes.record("default", "decision.default", {"id": d["id"], "choice": rec["choice"]},
                                                     {"answers": {d["id"]: None}}, {"answers": {d["id"]: rec}}, undoable=False)
            except Exception as e:
                item["log_error"] = "%s: %s" % (type(e).__name__, e)
            try:
                item["delivery"] = self._tell(d, rec)
            except Exception as e:
                item["delivery"] = "failed: %s" % e
            out["applied"].append(item)
            self._ack_decision(d["id"], "default", "default went ahead")
        return out

    def reopen_decision(self, b, actor):
        """POST /api/decisions/reopen {id}: take the answer back, with the answers it gave to the same problem."""
        did = str(b.get("id") or "")
        before = self.inbox.reopen_all(did, by=actor)
        cid = self.changes.record(actor, "decision.reopen", {"id": did}, {"answers": before},
                                  {"answers": {i: None for i in before}})
        return {"ok": True, "id": did, "change": cid, "reopened": list(before)}

    def undo_default(self, b, actor):
        """POST /api/decisions/undo-default {id, note?}: the owner objects to a default that went ahead."""
        did = str(b.get("id") or "")
        rec, before = self.inbox.undo_default(did, b.get("note"), by=actor)
        cid = self.changes.record(actor, "decision.undo_default", {"id": did, "choice": before.get("choice")},
                                  {"answers": {did: before}}, {"answers": {did: rec}}, undoable=False)
        d = self.inbox.get(did) or {"id": did, "question": rec.get("question"), "session": rec.get("session")}
        return {"ok": True, "id": did, "answer": rec, "change": cid, "delivery": self._tell(d, rec)}

    def defaults_switch(self, b, actor):
        """POST /api/decisions/defaults {on: bool} | {run: true, dry_run?}: the switch, or apply what is due now."""
        if b.get("run"):
            return self.apply_defaults(dry=bool(b.get("dry_run")))
        if not isinstance(b.get("on"), bool):
            raise decisions.DecisionError("bad_switch", "give on: true or false, or run: true")
        before = self.inbox.set_auto(b["on"], by=actor)
        cid = self.changes.record(actor, "decision.defaults_on" if b["on"] else "decision.defaults_off", {},
                                  {"auto_defaults": {"on": before}}, {"auto_defaults": {"on": b["on"]}}, undoable=False)
        return {"ok": True, "on": b["on"], "was": before, "change": cid}

    def brief_refresh(self, key, rename=False):
        """Summarise one session now with the small model; with rename, also apply the suggested title."""
        if not briefs.llm.enabled():
            return {"ok": False, "error": "no model key (see llm.py)"}
        item = next((i for i in nav.flatten_tree(self.tree("all", True)) if i.get("key") == key), None)
        if item is None:
            return {"ok": False, "error": "unknown session"}
        client = nav.NavigatorClient("http://127.0.0.1:%d" % self.args.port)
        try:
            brief = briefs.refresh_session(client, item)
        except nav.NavError as e:
            return {"ok": False, "error": str(e)[:200]}
        if not brief:
            return {"ok": False, "error": "the model did not answer, try again in a minute"}
        res = {"ok": True, "brief": brief}
        if rename and brief.get("title"):
            res["rename"] = self.rename({"kind": "session", "key": key, "name": brief["title"],
                                         "sid": item.get("sid") or "", "engine": item.get("engine") or ""})
        return res

    HOOK_GAP = 90      # seconds: at most one model summary per session from hooks in this window
    HOOK_SETTLE = 5    # seconds: let the transcript and CCC catch up before reading it

    CONTEXT_TTL = 120  # seconds: reuse the last bullets when the button is pressed again soon

    def context_brief(self, key, force=False):
        """'Get me into context': 3-6 PM-style bullets about this session, ready to read aloud.

        Reads the transcript the navigator already has; the agent itself is never
        interrupted. Cached briefly per session so repeat presses are instant and free.
        """
        if not briefs.llm.enabled():
            return {"ok": False, "error": "no model key (see llm.py)"}
        item = next((i for i in nav.flatten_tree(self.tree("all", True)) if i.get("key") == key), None)
        if item is None:
            return {"ok": False, "error": "unknown session"}
        now = time.time()
        cache = getattr(self, "_context_cache", None)
        if cache is None:
            cache = self._context_cache = {}
        hit = cache.get(key)
        if hit and not force and now - hit["at"] < self.CONTEXT_TTL and hit.get("mtime") == (item.get("mtime") or 0):
            return dict(hit["res"], cached=True)
        client = nav.NavigatorClient("http://127.0.0.1:%d" % self.args.port)
        try:
            messages = nav.flatten_events(nav.fetch_events(client, item.get("sid") or "", item.get("engine") or ""))
        except nav.NavError as e:
            return {"ok": False, "error": str(e)[:200]}
        out = briefs.context_bullets(messages)
        if not out:
            return {"ok": False, "error": "the model did not answer, try again in a minute"}
        say = voice.spoken("\n".join(out["bullets"]), limit=1400)
        res = {"ok": True, "bullets": out["bullets"], "provider": out["provider"], "say": say}
        cache[key] = {"at": now, "mtime": item.get("mtime") or 0, "res": res}
        return res

    def hook(self, payload):
        """A Claude Code hook fired (turn or session ended): log it now, refresh that session's brief soon."""
        db = briefs.connect()
        try:
            key = briefs.record_hook(db, payload)
        finally:
            db.close()
        if not key:
            return {"ok": False, "error": "ignored"}
        if str(payload.get("hook_event_name") or payload.get("event") or "") == "Stop":
            try:
                self.owner_turn_end(key)
            except Exception as e:   # never let the owner check break the hook
                print("owner check %s failed: %s" % (key, e), file=sys.stderr)
        with self._hook_lock:
            self._hook_pending.add(key)
            if not self._hook_worker or not self._hook_worker.is_alive():
                self._hook_worker = threading.Thread(target=self._hook_drain, daemon=True)
                self._hook_worker.start()
        return {"ok": True, "key": key}

    OWNER_DUP = 2    # seconds: a second Stop this close to the last one is the same turn delivered twice

    def _owner_turn(self, key, before):
        """[start, end] of the owner's last finished turn; seeded once from the hook log in briefs.db
        (Stop hooks logged before `before`)."""
        if key not in self._owner_turns:
            stops = []
            try:
                db = briefs.connect()
                try:
                    stops = [r[0] for r in db.execute(
                        "SELECT at FROM events WHERE session_key=? AND kind='hook' AND text LIKE 'turn ended%' "
                        "AND at < ? ORDER BY at DESC LIMIT 2", (key, before))]
                finally:
                    db.close()
            except Exception:
                pass
            self._owner_turns[key] = [stops[1] if len(stops) > 1 else None, stops[0] if stops else None]
        return self._owner_turns[key]

    def owner_turn_end(self, key, now=None):
        """A registered owner finished a turn (Stop hook). A turn runs from the previous Stop to this one;
        if no status was written in it, log that in the project's log.md, once per turn. -> True when logged."""
        now = now or time.time()
        repos = [r for r, k in self.state.snapshot()["owners"].items() if k == key]
        if not repos:
            return False
        with self._owner_lock:
            turn = self._owner_turn(key, now - self.OWNER_DUP)
            if turn[1] and now - turn[1] < self.OWNER_DUP:
                return False                       # the same turn, hook delivered twice
            turn[0], turn[1] = turn[1], now
        logged = False
        for repo in repos:
            ts = owner_status_ts(owner_status(repo))
            if ts is None or (turn[0] and ts < turn[0]):
                owner_log(repo, "navigator", "turn ended without a status update", now)
                logged = True
        return logged

    def decision_session(self, d):
        """The session a decision came from, so its card can open it: the key it was asked with, else the
        co-pilot (source "copilot") or a project owner. The owner is found by, in order: the source
        ("<project>-owner" or a path under owners/<project>/), the decision's lane, a project named inside the
        source text. "" when unknown or ambiguous."""
        key = str(d.get("session") or "")
        if key:
            return key
        src = str(d.get("source") or d.get("asked_by") or "")
        snap = self.state.snapshot()
        if src == "copilot":
            return snap["copilot"] or ""
        owners = {owner_slug(repo): k for repo, k in (snap.get("owners") or {}).items()}   # slug -> owner session
        flat = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())
        by_flat = {}
        for slug, k in owners.items():
            by_flat.setdefault(flat(slug), k)
        if src.endswith("-owner") and flat(src[:-6]) in by_flat:
            return by_flat[flat(src[:-6])]
        m = re.search(r"owners/([^/\s]+)/", src)
        if m and flat(m.group(1)) in by_flat:
            return by_flat[flat(m.group(1))]
        lane = flat(d.get("lane"))
        if lane in by_flat:
            return by_flat[lane]
        # "shlav-bet" for shlav-bet-family, "airlinebridge" for airline: one owner whose name starts the other's
        near = {k for f, k in by_flat.items() if lane and min(len(f), len(lane)) >= 4 and (f.startswith(lane) or lane.startswith(f))}
        if len(near) == 1:
            return near.pop()
        text = flat(src)
        named = {k for f, k in by_flat.items() if len(f) >= 4 and f in text}
        return named.pop() if len(named) == 1 else ""

    def owner(self, repo):
        """The tree's `owner` field for one project (None when it has no owner)."""
        key = self.state.snapshot()["owners"].get(repo)
        if not key:
            return None
        with self._owner_lock:
            turn = tuple(self._owner_turn(key, time.time() - self.OWNER_DUP))
        return owner_info(repo, key, turn)

    def _hook_drain(self):
        while True:
            time.sleep(self.HOOK_SETTLE)
            with self._hook_lock:
                due = [k for k in self._hook_pending if time.time() - self._hook_done.get(k, 0) >= self.HOOK_GAP]
                if not self._hook_pending:
                    self._hook_worker = None
                    return
                if not due:
                    continue
                key = due[0]
                self._hook_pending.discard(key)
                self._hook_done[key] = time.time()
            try:
                self.brief_refresh(key)
            except Exception as e:   # best effort: the 2-minute briefer pass catches anything missed
                print("hook refresh %s failed: %s" % (key, e), file=sys.stderr)

    def rename(self, b):
        """Rename a session / group / project and write it through to the tool that owns the name."""
        kind, name = str(b.get("kind") or "session"), (b.get("name") or "").strip()
        res = {"ok": True, "applied": []}
        if kind == "session":
            key = str(b.get("key") or "")
            self.state.set_nickname(key, name)
            res["applied"].append("navigator")
            sid, engine = str(b.get("sid") or ""), str(b.get("engine") or "")
            if sid and engine == "pi":
                pj = _pi_file_for_sid(self.args.pi_dir, sid)
                if pj is not None:
                    try:
                        st = pj.stat()
                        if time.time() - st.st_mtime < 30:
                            res["applied"].append("pi-busy")
                        else:
                            entry = {"type": "session_info", "name": name}
                            with pj.open("a", encoding="utf-8") as fh:
                                fh.write(json.dumps(entry) + "\n")
                                fh.flush()
                                os.fsync(fh.fileno())
                            res["applied"].append("pi")
                    except Exception as e:
                        res["applied"].append("pi-failed:%s" % e)
            elif sid:
                try:
                    body = json.dumps({"session_id": sid, "name": name}).encode()
                    base = urllib.parse.urlparse(self.ccc.base)
                    c = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=10)
                    c.request("POST", "/api/conversations/%s/rename" % urllib.parse.quote(sid), body=body,
                              headers={"Content-Type": "application/json", "Host": base.netloc})
                    r = c.getresponse(); r.read(); c.close()
                    res["applied"].append("ccc" if r.status < 300 else "ccc-failed:%d" % r.status)
                except Exception as e:
                    res["applied"].append("ccc-failed:%s" % e)
        elif kind == "group":
            repo, old, path = str(b.get("repo") or ""), str(b.get("group") or ""), str(b.get("orca_path") or "")
            if path and name:
                try:
                    out = subprocess.run(["/usr/local/bin/orca", "worktree", "set", "--worktree", "path:" + path,
                                          "--display-name", name], capture_output=True, text=True, timeout=25)
                    if out.returncode == 0:
                        res["applied"].append("orca")
                        if old in (self.state.snapshot().get("groups") or {}).get(repo, []):
                            self.state.rename_group(repo, old, name)     # same name in the manual list: rename it too, no phantom left
                            res["applied"].append("navigator")
                    else:
                        res["applied"].append("orca-failed:" + (out.stderr or out.stdout)[:120])
                except Exception as e:
                    res["applied"].append("orca-failed:%s" % e)
            else:
                self.state.rename_group(repo, old, name)
                res["applied"].append("navigator")
        elif kind == "repo":
            self.state.set_repo_name(str(b.get("key") or ""), name)
            res["applied"].append("navigator")
        else:
            return {"ok": False, "error": "unknown kind"}
        self.ccc._at = 0.0  # re-read CCC so the new names show up at once
        return res

    def tree(self, window, show_hidden=False):
        t0 = time.time()
        with self._build:
            t = self._tree(window, show_hidden)
        # a slow build read files the disk copy lacks; otherwise refresh it every 10 min
        if (time.time() - t0 > 1.0 or time.time() - self._saved["at"] > 600) and not self._saved["busy"]:
            self._saved.update(at=time.time(), busy=True)

            def save():
                try:
                    save_file_caches(self.file_cache)
                finally:
                    self._saved["busy"] = False
            threading.Thread(target=save, daemon=True).start()
        return t

    def _tree(self, window, show_hidden=False):
        rows, ccc_meta = self.ccc.rows()
        extra = selected_codex_row(self.state.snapshot().get("copilot"), rows)
        rows = rows + ([extra] if extra else [])
        prows, pi_meta = pi_sessions(self.args.pi_dir)
        orows, o_meta = sources.outsourcerer_jobs()
        vrows, v_meta = sources.vm251_agents()
        ws, orca_meta = orca.load_workspaces(self.args.orca_dir)
        t = build_tree(rows + prows + orows + vrows, self.state.snapshot(), window, ws, self.ccc.base,
                       show_hidden=show_hidden, desktop=desktop_titles(), auto_titles=titler_titles(),
                       desktop_group=desktop_groups(), always=self.always_keys(),
                       archived_sids=desktop_archived())
        t["copilot"] = self.copilot()
        t["owners"] = {repo: self.owner(repo) for repo in self.state.snapshot()["owners"]}   # also projects not shown
        for r in t.get("repos") or []:
            r["owner"] = t["owners"].get(r["key"])
        if t.get("resurface") and RESURFACE:
            self.state.set_hidden(t["resurface"], False)
        t["sources"] = {"ccc": dict(ccc_meta, base=self.ccc.base), "pi": pi_meta, "orca": orca_meta,
                        "outsourcerer": o_meta, "vm251": v_meta}
        t["generated_at"] = time.time()
        return t

    def always_keys(self):
        """Sessions that are never hidden or dropped by the window: the co-pilot and every project owner."""
        snap = self.state.snapshot()
        return {k for k in [snap["copilot"]] + list(snap["owners"].values()) if k}

    def copilot(self):
        """The main assistant's session and the links that open it, or None when none is set."""
        key = self.state.snapshot()["copilot"]
        if not key:
            return None
        out = {"key": key, "name": self.state.snapshot()["nicknames"].get(key) or ""}
        if key.startswith("claude:"):
            links = desktop_links(key[7:])
            out.update(links)
            out["name"] = links.get("title") or out["name"]     # the desktop title is the one Uri sees
        elif key.startswith("pi:"):
            self.state.set_copilot(key)                          # backfill copilot_by_engine
            out["model"] = self.copilot_model(key)
        out["options"] = self.copilot_options()
        return out

    def copilot_model(self, key):
        """The model a Pi co-pilot resumes with, as 'provider/model'."""
        if not str(key or "").startswith("pi:"):
            return None
        pair = pi_run.session_model(self.args.pi_dir, key.split(":", 1)[1])
        return ("%s/%s" % pair) if pair and pair[0] and pair[1] else None

    def copilot_options(self):
        """The quick-switch choices Uri can pick from the menu: Pi on a given model, or Claude Code."""
        snap = self.state.snapshot()
        pi_key = (snap.get("copilot_by_engine") or {}).get("pi") or (snap.get("copilot") if str(snap.get("copilot") or "").startswith("pi:") else "")
        out = []
        if pi_key:
            for model, label in COPILOT_MODELS:
                if self.pi_model_available(model):
                    out.append({"key": pi_key, "engine": "pi", "model": model, "label": label})
        claude_key = (snap.get("copilot_by_engine") or {}).get("claude")
        if claude_key:
            out.append({"key": claude_key, "engine": "claude", "model": "",
                        "label": "Claude Code · %s" % (self.state.snapshot()["nicknames"].get(claude_key) or "last session")})
        return out

    @staticmethod
    def pi_model_available(model):
        """True when Pi has that provider/model configured (models.json)."""
        provider, _, mid = str(model or "").partition("/")
        if not provider or not mid:
            return False
        try:
            cfg = json.loads(Path(os.path.expanduser("~/.pi/agent/models.json")).read_text())
        except (OSError, ValueError):
            return False
        models = ((cfg.get("providers") or {}).get(provider) or {}).get("models") or {}
        names = list(models.keys()) if isinstance(models, dict) else [m.get("id") for m in models]
        return mid in names

    def desktop_group_list(self):
        """Every Claude desktop sidebar group with its session count and the project it files under."""
        dmap = self.state.snapshot()["desktop_map"]
        counts = collections.Counter(desktop_groups().values())
        return [{"name": g, "sessions": counts[g], "project": dmap.get(g) or DESKTOP_PREFIX + g,
                 "mapped": g in dmap} for g in sorted(set(counts) | set(dmap), key=str.lower)]

    @staticmethod
    def project_folders(root="~/projects"):
        """Git checkouts under ~/projects, so a group can be mapped to a project with no recent sessions."""
        base = Path(root).expanduser()
        try:
            return sorted(str(p) for p in base.iterdir() if (p / ".git").exists())
        except OSError:
            return []

    def pi_transcript(self, sid):
        return pi_transcript(self.args.pi_dir, sid)

    def _find_row_and_transcript(self, key):
        engine, _, sid = str(key or "").partition(":")
        if not sid:
            return None, None, engine, sid
        rows, _ = self.ccc.rows()
        prows, _ = pi_sessions(self.args.pi_dir)
        allr = rows + prows
        row = None
        for r in allr:
            rsid = str(r.get("session_id") or "")
            reng = str(r.get("engine") or "claude")
            if rsid == sid and (reng == engine or engine == ""):
                row = r
                break
        if row is None and engine == "":
            for r in allr:
                if str(r.get("session_id") or "") == sid:
                    row = r
                    break
        path = None
        if row is not None:
            path = row.get("jsonl_path") or row.get("rollout_path")
        if not path and engine == "pi":
            pj = _pi_file_for_sid(self.args.pi_dir, sid)
            if pj:
                path = str(pj)
        return row, path, engine or (row.get("engine") if row else ""), sid

    def _is_starred_ui(self, s, repo, group):
        try:
            if s.get("pinned"):
                return True
            if group and group.get("pinned"):
                return True
            if repo and repo.get("pinned"):
                return True
        except Exception:
            pass
        return False

    def _matches_ui(self, s, repo, group, view):
        try:
            if view.get("star") and not self._is_starred_ui(s, repo, group):
                return False
            if view.get("live") and s.get("state") != "working":
                return False
            if view.get("needs") and s.get("state") != "needs-you":
                return False
            q = str(view.get("query") or "").strip().lower()
            if not q:
                return True
            hay = " ".join([
                str(s.get("nick") or ""),
                str(s.get("original") or ""),
                str(repo.get("name") or ""),
                str(group.get("name") or ""),
                str(s.get("engine") or ""),
                str(s.get("wt") or ""),
                str(s.get("orca_workspace") or ""),
            ]).lower()
            return q in hay
        except Exception:
            return True

    def see(self, view=None):
        if view is None:
            view = self.state.get_view()
        win = view.get("win") if isinstance(view, dict) else "1d"
        if win not in WINDOWS:
            win = "1d"
        show_mine = bool(view.get("show_mine")) if isinstance(view, dict) else False
        tree = self.tree(win, show_hidden=show_mine)
        copilot_key = (tree.get("copilot") or {}).get("key") if isinstance(tree, dict) else None
        projects_out = []
        total_sessions = 0
        for repo in tree.get("repos") or []:
            if not isinstance(repo, dict):
                continue
            proj = {"name": repo.get("name") or repo.get("orig_name") or repo.get("key"), "repo": repo.get("key"), "counts": repo.get("counts") or {}, "groups": []}
            for group in repo.get("groups") or []:
                if not isinstance(group, dict):
                    continue
                items_out = []
                for s in group.get("items") or []:
                    if not isinstance(s, dict):
                        continue
                    if copilot_key and s.get("key") == copilot_key:
                        continue
                    if self._matches_ui(s, repo, group, view):
                        items_out.append(s)
                if not items_out:
                    continue
                gout = {"name": group.get("name") or "", "sessions": items_out}
                proj["groups"].append(gout)
                total_sessions += len(items_out)
            if not proj["groups"]:
                continue
            projects_out.append(proj)
        return {"view": view, "projects": projects_out, "total_sessions": total_sessions}

    # ---- ride mode (voice.py)
    def last_agent_text(self, key, fresh=20):
        """Newest prose an agent wrote in a session, with a signature that changes when a new reply lands."""
        engine, _, sid = str(key or "").partition(":")
        if not sid or engine == "pi":
            return {"text": "", "sig": ""}
        hit = self._last_text.get(key)
        if hit and time.time() - hit[0] < fresh:
            return hit[1]
        out = {"text": "", "sig": ""}
        try:
            base = urllib.parse.urlparse(self.ccc.base)
            c = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=6)
            c.request("GET", "/api/conversations/" + urllib.parse.quote(sid))
            r = c.getresponse()
            data = json.loads(r.read() or b"{}") if r.status < 400 else {}
            c.close()
            n = 0
            for ev in (data.get("events") or []) if isinstance(data, dict) else []:
                if ev.get("type") != "assistant":
                    continue
                txt = "\n\n".join(b.get("text") or "" for b in ev.get("blocks") or [] if b.get("kind") == "text").strip()
                if txt:
                    n += 1
                    out = {"text": txt, "sig": "%d:%s" % (n, ev.get("ts") or "")}
        except Exception:
            pass
        self._last_text[key] = (time.time(), out)
        if len(self._last_text) > 200:
            self._last_text.pop(next(iter(self._last_text)))
        return out

    def voice_brief(self):
        tree = self.tree("1d")
        sessions, _ = voice.waiting_sessions(tree)
        keys = [it.get("key") for _, it in sessions]
        texts = {}

        def grab(k):
            texts[k] = self.last_agent_text(k).get("text", "")
        ts = [threading.Thread(target=grab, args=(k,), daemon=True) for k in keys]
        for t in ts:
            t.start()
        for t in ts:
            t.join(8)
        return voice.briefing(tree, self.inbox.list(desk_open=desk_open()), lambda k: texts.get(k, ""))

    def voice_find(self, target):
        hit = voice.find_session(target, self.tree("3d"))
        if not hit:
            return {"ok": False}
        key, title, repo = hit
        return {"ok": True, "key": key, "title": title, "repo": repo}

    def api_ask(self, key):
        # relay: try CCC first
        try:
            if self.ccc and self.ccc.base:
                base = urllib.parse.urlparse(self.ccc.base)
                c = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=3)
                c.request("GET", "/api/question?session_id=%s" % urllib.parse.quote(str(key.split(':')[-1]) if ':' in str(key) else str(key)))
                r = c.getresponse()
                data = r.read()
                c.close()
                if r.status < 400 and data:
                    try:
                        j = json.loads(data)
                        if isinstance(j, dict) and j.get("pending") is True:
                            qs = j.get("questions") or []
                            return {"source": "relay", "questions": qs}
                    except Exception:
                        pass
        except Exception:
            pass
        row, path, engine, sid = self._find_row_and_transcript(key)
        if path and engine != "pi" and engine != "codex":  # Codex sessions show no card per brief
            pass  # continue
        if engine == "codex":
            return {"source": None}
        act = None
        if path:
            try:
                act = activity.read_activity(path)
            except Exception:
                act = None
        # menu from pending_input
        if act and act.get('pending_input'):
            pinp = act.get('pending_input')
            questions = []
            if isinstance(pinp, dict):
                qs = pinp.get('questions') or []
                if isinstance(qs, list):
                    questions = qs
            if questions:
                return {"source": "menu", "questions": questions}
        # wrap
        if act and act.get('turn_wrapped') and act.get('turn_ask'):
            ask = str(act.get('turn_ask') or '')
            actions = []
            tactions = act.get('turn_actions') or []
            if isinstance(tactions, list):
                for a in tactions:
                    if isinstance(a, dict) and a.get('label'):
                        actions.append({'label': a['label'], 'message': a.get('message')})
            return {"source": "wrap", "ask": ask, "actions": actions}
        return {"source": None}


class Handler(BaseHTTPRequestHandler):
    app: App = None  # set in main()
    server_version = "ccc-navigator"

    def log_message(self, fmt, *a):
        if self.app.args.verbose:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % a))

    remote_cfg = remote.RemoteConfig("", Path("."))  # set in main()
    remote_store = None
    limiter = None
    PUBLIC_STATIC = {"/__nav/manifest.webmanifest", "/__nav/icon-192.png", "/__nav/icon-512.png",
                     "/__nav/apple-touch-icon.png"}
    LOCAL_ONLY = {"/api/remote/pair", "/api/remote/sessions", "/api/remote/revoke"}

    def _host_ok(self):
        # DNS-rebinding guard: only answer to localhost names (and the tunnel's public name, when set).
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1") or (
            self.remote_cfg.enabled and host == self.remote_cfg.public_host)

    def _gate(self):
        """Remote requests (through the tunnel) need a paired session. Returns False when it already answered."""
        self._rem = remote.is_remote(self.headers, self.remote_cfg.public_host)
        if not self._rem:
            return True
        path = urllib.parse.urlparse(self.path).path
        if not self.remote_cfg.enabled:
            self._send(403, {"error": "remote access is off"})
            return False
        if path in self.LOCAL_ONLY:
            self._send(403, {"error": "only from the Mac itself"})
            return False
        if path == "/__pair" and self.command in ("GET", "POST"):
            self._pair()
            return False
        if path in self.PUBLIC_STATIC and self.command == "GET":
            return True
        if self.remote_store.check_session(self.headers.get("Cookie")):
            if self.command != "GET" and not self._origin_ok():
                self._send(403, {"error": "cross-origin"})
                return False
            return True
        if path.startswith("/api/"):
            self._send(401, {"error": "not paired: on the Mac run `nav remote pair`"})
        else:
            self._send(401, remote.page("Pair this phone",
                                        "On the Mac, run <code>nav remote pair</code> and open the link it prints here. "
                                        "The link works once and expires after 15 minutes."), "text/html; charset=utf-8")
        return False

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if getattr(self, "_rem", False):
            return origin == "https://" + self.remote_cfg.public_host
        return not origin or urllib.parse.urlparse(origin).hostname in ("127.0.0.1", "localhost", "::1")

    def _pair(self):
        ip = remote.client_ip(self.headers)
        html = "text/html; charset=utf-8"
        if not self.limiter.allow(ip):
            return self._send(429, remote.page("Too many tries", "Wait 15 minutes, then make a new link on the Mac."), html)
        if self.command == "GET":  # show the button only; the code is spent by the POST
            code = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("code") or [""])[0]
            if not remote.CODE_RE.match(code):
                self.limiter.fail(ip)
                return self._send(403, remote.page("Link not valid", "This pairing link is mistyped."), html)
            return self._send(200, remote.confirm_page(code), html)
        if self.headers.get("Origin") != "https://" + self.remote_cfg.public_host:
            return self._send(403, remote.page("Link not valid", "Open the pairing link directly on the phone."), html)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            form = urllib.parse.parse_qs(self.rfile.read(min(n, 4096)).decode("ascii", "replace"))
        except ValueError:
            form = {}
        code = (form.get("code") or [""])[0]
        sid = self.remote_store.redeem_pairing(code, self.headers.get("User-Agent") or "")
        if not sid:
            self.limiter.fail(ip)
            return self._send(403, remote.page("Link not valid",
                                               "This pairing link was already used, has expired or is mistyped. "
                                               "On the Mac run <code>nav remote pair</code> for a new one."), html)
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", remote.session_cookie(sid))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def end_headers(self):
        if getattr(self, "_rem", False):
            sent = b"".join(getattr(self, "_headers_buffer", [])).lower()
            for k, v in remote.SECURITY_HEADERS:
                if k.lower().encode() + b":" not in sent:
                    self.send_header(k, v)
        super().end_headers()

    def log_request(self, code="-", size="-"):
        if getattr(self, "_rem", False) and self.remote_store:
            self.remote_store.access_log(remote.client_ip(self.headers), self.command, self.path, code)
        super().log_request(code, size)

    def _remote_api(self, path, body):
        cfg = self.remote_cfg
        if path == "/api/remote/sessions":
            return self._send(200, {"public_host": cfg.public_host, "enabled": cfg.enabled,
                                    "sessions": self.remote_store.list_sessions()})
        if path == "/api/remote/pair":
            if not cfg.enabled:
                return self._send(400, {"error": "remote access is off (CCC_NAV_PUBLIC_HOST is not set)"})
            code, exp = self.remote_store.create_pairing()
            return self._send(200, {"link": "https://%s/__pair?code=%s" % (cfg.public_host, code), "expires_at": exp})
        if path == "/api/remote/revoke":
            which = str((body or {}).get("id") or "").strip()
            if not which:
                return self._send(400, {"error": "id or 'all' required"})
            return self._send(200, {"revoked": self.remote_store.revoke(which)})
        return self._send(404, {"error": "not found"})

    def _actor(self):
        """Who is acting: the X-Nav-Actor header (agents, CLI), else the owner. The phone is always the owner."""
        if remote.is_remote(self.headers, self.remote_cfg.public_host):
            return "you"
        a = (self.headers.get("X-Nav-Actor") or "you").strip().lower()
        return a if changes.ACTOR_RE.match(a) else "you"

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _static(self, name):
        """Serve one file from static/; nothing else is ever read from disk."""
        got = static_asset(name)
        if not got:
            return self._send(404, {"error": "not found"})
        return self._send(200, got[0], got[1])

    NAV_POST = {"/api/rename", "/api/nickname", "/api/assign", "/api/group", "/api/hide", "/api/pin", "/api/icon", "/api/note", "/api/triage", "/api/pi/send", "/api/opencode/send", "/api/hide/undo", "/api/unhide-scope", "/api/move-project", "/api/desktop-map", "/api/copilot", "/api/owner", "/api/supervisor", "/api/order",
                "/api/decisions/answer", "/api/decisions/reopen", "/api/decisions/ask", "/api/decisions/rank",
                "/api/decisions/sort", "/api/decisions/undo-default", "/api/decisions/defaults",
                "/api/alerts/raise", "/api/alerts/ack", "/api/alerts/mute",
                "/api/ask/answer", "/api/brief/refresh", "/api/hook", "/api/open-in"}
    HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
           "trailers", "transfer-encoding", "upgrade"}

    def _proxy(self, body=None):
        """Same-origin passthrough to CCC so its conversation view can be themed.
        Streams (SSE) chunk by chunk; the popout page gets our skin injected.
        `body`: the request body when the caller already read it."""
        base = urllib.parse.urlparse(self.app.ccc.base)
        if body is None:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else None
        hdrs = {k: v for k, v in self.headers.items()
                if k.lower() not in ("host", "connection", "accept-encoding", "origin", "referer", "content-length")}
        hdrs["Host"] = base.netloc
        hdrs["Accept-Encoding"] = "identity"
        conn = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=300)
        try:
            conn.request(self.command, self.path, body=body, headers=hdrs)
            resp = conn.getresponse()
        except Exception as e:
            return self._send(502, {"error": "CCC unreachable: %s" % e})
        page = "ccc_popout" in self.path and (resp.getheader("Content-Type") or "").startswith("text/html")
        try:
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() in self.HOP or (page and k.lower() == "content-length"):
                    continue
                self.send_header(k, v)
            if page:
                html = resp.read().decode("utf-8", "replace")
                inj = '<link rel="stylesheet" href="/__nav/skin.css">'
                html = html.replace("</head>", inj + "</head>", 1) if "</head>" in html else inj + html
                data = html.encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.end_headers()
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            conn.close()

    # ---- ride mode
    def _voice_get(self, u):
        v = self.app.voice
        if u.path == "/api/voice/status":
            return self._send(200, dict(v.status(), ok=True))
        if u.path == "/api/voice/brief":
            return self._send(200, dict(self.app.voice_brief(), ok=True))
        if u.path == "/api/voice/last":
            key = (urllib.parse.parse_qs(u.query).get("key") or [""])[0]
            got = self.app.last_agent_text(key, fresh=3)
            return self._send(200, {"ok": True, "sig": got["sig"], "say": voice.spoken(got["text"], limit=1400),
                                    "head": voice.first_sentence(got["text"]) if got["text"] else ""})
        if u.path.startswith("/api/voice/audio/"):
            f = v.path(u.path.rsplit("/", 1)[-1].removesuffix(".mp3"))
            if not f or not f.exists():
                return self._send(404, {"error": "not found"})
            return self._send_audio(f.read_bytes())
        return self._send(404, {"error": "not found"})

    def _send_audio(self, data):
        """mp3 with byte ranges: iPhone Safari will not play an <audio> source that ignores Range."""
        total, rng = len(data), self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        if m and (m.group(1) or m.group(2)):
            a = int(m.group(1)) if m.group(1) else max(0, total - int(m.group(2)))
            b = min(int(m.group(2)), total - 1) if m.group(1) and m.group(2) else total - 1
            if a >= total or a > b:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % total)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            part = data[a:b + 1]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, total))
        else:
            part = data
            self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(part)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(part)

    def _voice_post(self, path):
        v = self.app.voice
        n = int(self.headers.get("Content-Length") or 0)
        try:
            if path == "/api/voice/hear":     # raw recorded audio from the phone
                if not (self.headers.get("Content-Type") or "").startswith(("audio/", "video/", "application/octet-stream")):
                    return self._send(415, {"error": "audio only"})
                if n > 8_000_000:
                    return self._send(413, {"error": "too long"})
                hint = (self.headers.get("X-Voice-Hint") or "") + ". " + voice.names_hint(self.app.tree("1d"))
                got = v.hear(self.rfile.read(n), hint=hint, lang=(self.headers.get("X-Voice-Lang") or "").strip().lower())
                return self._send(200, dict(got, ok=True, parsed=voice.parse(got["text"])))
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, {"error": "json only"})
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
            if path == "/api/voice/say":
                text = str(body.get("text") or "")
                if not body.get("raw"):
                    text = voice.spoken(text, limit=int(body.get("limit") or 1400))
                aid = v.say(text)
                return self._send(200, {"ok": True, "id": aid, "url": "/api/voice/audio/%s.mp3" % aid, "text": text})
            if path == "/api/voice/find":
                return self._send(200, self.app.voice_find(body.get("target")))
            if path == "/api/voice/send":
                key, text = str(body.get("key") or ""), str(body.get("text") or "").strip()
                if not key or not text:
                    return self._send(400, {"error": "key and text required"})
                before = self.app.last_agent_text(key, fresh=0)["sig"]
                status = self.app.deliver(key, text)
                return self._send(200 if status == "sent" else 409, {"ok": status == "sent", "status": status, "sig": before})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except voice.VoiceUnavailable as e:
            return self._send(503, {"error": str(e)})
        except subprocess.SubprocessError as e:
            return self._send(500, {"error": "audio conversion failed: %s" % e})
        return self._send(404, {"error": "not found"})

    def _proxy_gated(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if not self._gate():
            return
        if not self._rem and not self._origin_ok():
            return self._send(403, {"error": "cross-origin"})
        return self._proxy()

    do_PUT = do_DELETE = do_PATCH = _proxy_gated

    def _note_presence(self):
        """Record that a Navigator view (browser tab or phone) just talked to us.

        The Mac alarm only speaks while this count is above zero, so the Mac
        never talks to an empty room. A test double without a presence tracker
        is simply nobody looking.
        """
        pres = getattr(self.app, "presence", None)
        if pres is not None:
            pres.note(self.headers)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if not self._gate():
            return
        self._note_presence()
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/remote/sessions":
            return self._remote_api(u.path, None)
        if u.path == "/sw.js":   # offline service worker: must live at the root to cover the whole app
            got = static_asset("sw.js")
            if not got:
                return self._send(404, {"error": "not found"})
            self.send_response(200)
            self.send_header("Content-Type", got[1])
            self.send_header("Content-Length", str(len(got[0])))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Service-Worker-Allowed", "/")
            self.end_headers()
            self.wfile.write(got[0])
            return
        if u.path.startswith("/__nav/"):
            name = u.path.rsplit("/", 1)[-1]
            if name.endswith(".mp3") and static_asset(name):
                return self._send_audio(static_asset(name)[0])
            return self._static(name)
        if u.path in ("/", "/index.html") and "ccc_popout" not in u.query:
            html = (HERE / "static" / "index.html").read_bytes().replace(b"__NAV_VERSION__", app_version().encode())
            return self._send(200, html, "text/html; charset=utf-8")
        if u.path in ("/ride", "/ride.html"):
            return self._send(200, (HERE / "static" / "ride.html").read_bytes(), "text/html; charset=utf-8")
        if u.path.startswith("/api/voice/"):
            return self._voice_get(u)
        if u.path == "/api/hidelog":
            log = self.app.state.snapshot()["hide_log"]
            return self._send(200, {"entries": [e for e in reversed(log) if not e.get("undone")][:15]})
        if u.path == "/api/version":
            return self._send(200, {"version": app_version()})
        if u.path.startswith("/api/conversations/"):
            sid = urllib.parse.unquote(u.path[len("/api/conversations/"):])
            key = "codex:" + sid
            if self.app.state.snapshot().get("copilot") == key:
                transcript = codex_copilot_transcript(key)
                if transcript is not None:
                    return self._send(200, transcript)
        if u.path == "/api/pi/transcript":
            q = urllib.parse.parse_qs(u.query)
            sid = (q.get("sid") or [""])[0]
            if not sid:
                return self._send(400, {"error": "sid required"})
            return self._send(200, self.app.pi_transcript(sid))
        if u.path == "/api/pi/run":
            return self._send(200, pi_run.status((urllib.parse.parse_qs(u.query).get("id") or [""])[0]))
        if u.path == "/api/opencode/transcript":
            sid = (urllib.parse.parse_qs(u.query).get("sid") or [""])[0]
            if not sid:
                return self._send(400, {"error": "sid required"})
            return self._send(200, {"ok": True, "engine": "opencode", "sid": sid,
                                    "events": opencode_run.events(sid)})
        if u.path == "/api/decisions":
            return self._send(200, dict(self.app.decisions_view(), ok=True))
        if u.path == "/api/supervisor":
            return self._send(200, dict(supervisor_view(), ok=True))
        if u.path == "/api/orca/pages":
            return self._send(200, orca_pages_view(self.app))
        if u.path == "/api/alerts":
            return self._send(200, alerts_view(self.app))
        if u.path == "/api/presence":
            # who is looking at the Navigator right now: the page polls every 10 s,
            # so a browser tab or the phone shows up here and a closed one does not.
            pres = getattr(self.app, "presence", None)
            views = pres.views() if pres is not None else []
            return self._send(200, {"ok": True, "count": len(views), "views": views,
                                    "window": pres.window if pres is not None else 0,
                                    "last_seen": pres.last_seen() if pres is not None else 0})
        if u.path == "/api/reports":
            return self._send(200, dict(reports_list(), ok=True))
        if u.path == "/api/report":
            code, res = report_read((urllib.parse.parse_qs(u.query).get("name") or [""])[0])
            return self._send(code, res)
        if u.path == "/api/desktop-groups":
            return self._send(200, {"ok": True, "groups": self.app.desktop_group_list(),
                                    "folders": self.app.project_folders()})
        if u.path == "/api/ask":
            q = urllib.parse.parse_qs(u.query)
            key = (q.get("key") or [""])[0]
            return self._send(200, self.app.api_ask(key))
        if u.path == "/api/digest":
            try:
                day = (urllib.parse.parse_qs(u.query).get("day") or [""])[0]
                if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    return self._send(400, {"error": "day must be YYYY-MM-DD"})
                return self._send(200, briefs.digest(day or None))
            except briefs.sqlite3.Error as e:
                return self._send(400, {"error": str(e)})
        if u.path == "/api/context":
            q = urllib.parse.parse_qs(u.query)
            key = (q.get("session") or [""])[0]
            if not key:
                return self._send(400, {"error": "session required"})
            return self._send(200, self.app.context_brief(key, force=(q.get("force") or [""])[0] == "1"))
        if u.path in ("/api/brief", "/api/log"):
            q = urllib.parse.parse_qs(u.query)
            one = lambda k: (q.get(k) or [""])[0]
            try:
                if u.path == "/api/log":
                    return self._send(200, {"events": briefs.events_since(one("project") or None, one("session") or None,
                                                                          float(one("since") or 0), int(one("limit") or 100))})
                if one("session"):
                    return self._send(200, briefs.session_brief(one("session")))
                if one("project"):
                    return self._send(200, briefs.project_brief(one("project")))
                return self._send(200, {"projects": briefs.all_projects()})
            except (ValueError, briefs.sqlite3.Error) as e:
                return self._send(400, {"error": str(e)})
        if u.path == "/api/open-in":
            q = urllib.parse.parse_qs(u.query)
            one = lambda k: (q.get(k) or [""])[0]
            _, transcript, _, _ = self.app._find_row_and_transcript(one("session"))
            return self._send(200, {"targets": open_in_targets(one("session"), one("orca") or None, self._rem, transcript)})
        if u.path == "/api/notes":
            key = (urllib.parse.parse_qs(u.query).get("key") or [""])[0]
            notes = self.app.state.snapshot()["notes"]
            return self._send(200, {"key": key, "notes": notes.get(key, [])} if key else {"notes": notes})
        # nav/v1
        if u.path.startswith("/nav/v1/"):
            try:
                if u.path == "/nav/v1/tree":
                    q = urllib.parse.parse_qs(u.query)
                    w = q.get("window", ["1d"])[0]
                    return self._send(200, self.app.tree(w if w in WINDOWS else "1d", q.get("hidden", ["0"])[0] == "1"))
                if u.path == "/nav/v1/resolve":
                    q = urllib.parse.parse_qs(u.query)
                    ref = q.get("ref", [""])[0]
                    qv = q.get("q", [""])[0]
                    tree = self.app.tree("all")
                    if qv:
                        return self._send(200, {"ok": True, "candidates": refs.find(qv, tree)})
                    if ref:
                        try:
                            r = refs.parse_ref(ref)
                        except Exception as e:
                            if hasattr(e, 'code') and e.code == 'unknown_desktop_id':
                                return self._send(400, {"ok": False, "error": {"code": "unknown_ref", "message": str(e)}})
                            return self._send(400, {"ok": False, "error": {"code": getattr(e, 'code', 'bad_ref'), "message": str(e)}})
                        targets = refs.resolve(r, tree)
                        return self._send(200, {"ok": True, "targets": targets})
                    return self._send(200, {"ok": True, "targets": []})
                if u.path == "/nav/v1/changes":
                    q = urllib.parse.parse_qs(u.query)
                    limit = int(q.get("limit", ["50"])[0])
                    actor = q.get("actor", [None])[0]
                    refk = q.get("ref", [None])[0]
                    ch = self.app.changes.recent(limit=limit, actor=actor, key=refk) if hasattr(self.app.changes, 'recent') else []
                    return self._send(200, {"ok": True, "changes": ch})
                if u.path == "/nav/v1/capabilities":
                    caps = []
                    for name, act in sorted(actions.REGISTRY.items()):
                        caps.append({
                            "name": act.name,
                            "summary": act.summary,
                            "params": [{"name": p.name, "kind": p.kind, "required": p.required, "choices": list(p.choices), "max_len": p.max_len, "help": p.help} for p in act.params],
                            "targets": list(act.targets),
                            "mutates": act.mutates,
                            "undoable": act.undoable,
                        })
                    caps_out = {"version": "1", "app_version": app_version(), "actions": caps, "endpoints": ["/nav/v1/view", "/nav/v1/see"], "ref_formats": ["nav://session/<engine>:<id>", "nav://group/<project>|<name>", "nav://project/<key>"], "errors": ["unknown_route", "unknown_param", "missing_param", "bad_param", "ambiguous_ref", "unknown_ref", "wrong_target", "bad_actor", "conflict", "not_undoable", "already_undone"]}
                    return self._send(200, caps_out)
                if u.path == "/nav/v1/view":
                    return self._send(200, self.app.state.get_view())
                if u.path == "/nav/v1/see":
                    view = self.app.state.get_view()
                    return self._send(200, self.app.see(view))
            except Exception as e:
                return self._send(500, {"ok": False, "error": {"code": "error", "message": str(e)}})
            return self._send(404, {"ok": False, "error": {"code": "unknown_route"}})
        if u.path != "/api/tree":
            return self._proxy()
        if u.path == "/api/tree":
            q = urllib.parse.parse_qs(u.query)
            w = q.get("window", ["1d"])[0]
            return self._send(200, self.app.tree(w if w in WINDOWS else "1d", q.get("hidden", ["0"])[0] == "1"))
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if not self._gate():
            return
        if not self._origin_ok():
            return self._send(403, {"error": "cross-origin"})
        self._note_presence()
        path = urllib.parse.urlparse(self.path).path
        if path in self.LOCAL_ONLY:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            return self._remote_api(path, body)
        # nav/v1
        if path.startswith("/nav/v1/"):
            if path.startswith("/nav/v1/actions/"):
                name = path.split("/nav/v1/actions/")[-1].strip()
                if not name:
                    return self._send(404, {"ok": False, "error": {"code": "unknown_route"}})
                if "application/json" not in (self.headers.get("Content-Type") or ""):   # same CSRF guard as /api/*
                    return self._send(415, {"ok": False, "error": {"code": "bad_content_type", "message": "Content-Type must be application/json"}})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                except ValueError:
                    return self._send(400, {"ok": False, "error": {"code": "bad_json", "message": "bad json"}})
                try:
                    res = actions.dispatch(self, name, body)
                    if isinstance(res, dict) and "ok" in res and "action" in res:
                        return self._send(200, res)
                    # normalize
                    out = {"ok": True, "action": name, "change": res.get("change") if isinstance(res, dict) else None, "result": res}
                    return self._send(200, out)
                except actions.ActionError as e:
                    code = e.code
                    # map to status
                    if code == "unknown_route":
                        return self._send(404, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "ambiguous_ref":
                        return self._send(400, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "unknown_ref":
                        return self._send(404, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "wrong_target":
                        return self._send(400, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "bad_actor":
                        return self._send(400, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "conflict":
                        return self._send(409, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "not_undoable":
                        return self._send(409, {"ok": False, "error": {"code": code, "message": e.message}})
                    if code == "already_undone":
                        return self._send(409, {"ok": False, "error": {"code": code, "message": e.message}})
                    return self._send(400, {"ok": False, "error": {"code": code, "message": e.message, "field": e.field}})
            if path == "/nav/v1/view":
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    return self._send(415, {"error": "json only"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad json"})
                actor = self._actor()
                before = self.app.state.get_view()
                try:
                    after = self.app.state.set_view(body)
                except Exception as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                try:
                    self.app.changes.record(actor, "view.set", {"partial": body}, {"view": before}, {"view": after}, undoable=True)
                except Exception:
                    pass
                return self._send(200, after)
            return self._send(404, {"ok": False, "error": {"code": "unknown_route"}})
        if path == "/api/inject-input":   # the chat's reply box: same moved-session guard as deliver()
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                b = {}
            sid = str(b.get("session_id") or "") if isinstance(b, dict) else ""
            if self.app.state.snapshot().get("copilot") == "codex:" + sid:
                if not codex_queue_stale(sid):
                    result = queue_codex_message(sid, str(b.get("text") or ""))
                    return self._send(200 if result["ok"] else 400, result)
                # Nobody reads the queue (Codex app not open on this thread): resume through CCC,
                # which delivers this text and the unread queued rows together.
                return self._proxy(raw)
            if self.app.moved(sid):
                return self._send(409, self.app.moved_reply(sid, str(b.get("text") or "")))
            if sid.startswith("devincli-"):
                result = devin_delivery.deliver(sid, str(b.get("text") or ""), self.app.ccc.base, self.app.ccc.rows()[0])
                if result is not None:
                    return self._send(200 if result.get("ok") else 409, result)
            if opencode_run.known(sid):
                # CCC cannot see current OpenCode sessions; the navigator delivers them itself.
                result = opencode_run.send(sid, str(b.get("text") or ""))
                return self._send(200 if result.get("ok") else 400, result)
            return self._proxy(raw)
        if path.startswith("/api/voice/"):
            return self._voice_post(path)
        if path not in self.NAV_POST:
            return self._proxy()
        ctype = self.headers.get("Content-Type") or ""
        if "application/json" not in ctype.lower():
            return self._send(415, {"error": "json only"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        st, p = self.app.state, urllib.parse.urlparse(self.path).path
        if p == "/api/nickname":
            st.set_nickname(str(body.get("key") or ""), body.get("name"))
        elif p == "/api/assign":
            st.assign(str(body.get("key") or ""), str(body.get("repo") or ""), body.get("group"))
        elif p == "/api/hook":
            if self._rem:
                return self._send(403, {"error": "only from the Mac itself"})
            return self._send(200, self.app.hook(body))
        elif p == "/api/open-in":
            if self._rem:
                return self._send(403, {"error": "only from the Mac itself"})
            if str(body.get("id") or "") != "orca":
                return self._send(400, {"error": "only Orca is launched here; Claude and Codex open through their own links"})
            res = open_orca(str(body.get("path") or "") or None, str(body.get("engine") or ""), str(body.get("hint") or "")[:400])
            return self._send(200 if res.get("ok") else 502, res)
        elif p == "/api/brief/refresh":
            return self._send(200, self.app.brief_refresh(str(body.get("key") or ""), bool(body.get("rename"))))
        elif p == "/api/rename":
            return self._send(200, self.app.rename(body))
        elif p == "/api/icon":
            st.set_icon(str(body.get("key") or ""), body.get("icon"))
        elif p == "/api/pi/send":
            res = pi_run.send(self.app.args.pi_dir, body.get("sid"), body.get("text"))
            return self._send(200 if res.get("ok") else 400, res)
        elif p == "/api/opencode/send":
            # CCC cannot deliver to a current OpenCode session (it reads the legacy
            # session table), so the navigator resumes it itself.
            res = opencode_run.send(body.get("sid"), body.get("text"))
            return self._send(200 if res.get("ok") else 400, res)
        elif p == "/api/note":
            key = str(body.get("key") or "")
            if body.get("remove") is not None:
                try:
                    ok = st.remove_note(key, int(body.get("remove")))
                except (TypeError, ValueError):
                    ok = False
                return self._send(200 if ok else 404, {"ok": ok})
            note = st.add_note(key, body.get("text"), body.get("by"))
            if note is None:
                return self._send(400, {"error": "key and text required"})
            return self._send(200, {"ok": True, "note": note})
        elif p == "/api/triage":
            entries = body.get("entries")
            if not isinstance(entries, dict):
                entries = {str(body.get("key") or ""): body}
            entries = {str(k): v for k, v in entries.items() if k and isinstance(v, dict)}
            return self._send(200, {"ok": True, "changed": st.set_triage(entries)})
        elif p == "/api/pin":
            st.set_pinned(str(body.get("key") or ""), bool(body.get("pinned", True)))
        elif p == "/api/hide":
            keys = body.get("keys") if isinstance(body.get("keys"), list) else [body.get("key")]
            entry_id = st.set_hidden([str(k) for k in keys if k], bool(body.get("hidden", True)), str(body.get("label") or ""))
            return self._send(200, {"ok": True, "id": entry_id})
        elif p.startswith("/api/decisions/"):
            actor = self._actor()
            try:
                if p == "/api/decisions/answer":
                    return self._send(200, self.app.answer_decision(body, actor))
                if p == "/api/decisions/reopen":
                    return self._send(200, self.app.reopen_decision(body, actor))
                if p == "/api/decisions/rank":
                    ids = body.get("ids") or []
                    why = body.get("why") or {}
                    if not isinstance(ids, list):
                        ids = []
                    if not isinstance(why, dict):
                        why = {}
                    if not ids:
                        rec, before = self.app.inbox.clear_ranks(by=actor)
                        cid = self.app.changes.record(actor, "decision.rank_clear", {}, {"ranks": before}, {"ranks": rec}, undoable=False)
                        return self._send(200, {"ok": True, "ranks": rec, "change": cid})
                    rec, before = self.app.inbox.set_ranks(ids, why=why, by=actor)
                    cid = self.app.changes.record(actor, "decision.rank", {"ids": rec.get("ids")}, {"ranks": before}, {"ranks": rec}, undoable=False)
                    return self._send(200, {"ok": True, "ranks": rec, "change": cid})
                if p == "/api/decisions/sort":
                    return self._send(200, self.app.sort_decision(body, actor))
                if p == "/api/decisions/undo-default":
                    return self._send(200, self.app.undo_default(body, actor))
                if p == "/api/decisions/defaults":
                    return self._send(200, self.app.defaults_switch(body, actor))
                d = self.app.inbox.ask(body.get("question"), body.get("options"), body.get("lane"), body.get("priority", 2),
                                       body.get("deadline"), body.get("session"), body.get("source"), body.get("id") or "",
                                       by=actor, kind=body.get("kind"), default=body.get("default"), undo=body.get("undo"),
                                       topic=body.get("topic"))
                self.app.changes.record(actor, "decision.ask", {"id": d["id"], "kind": d["kind"]}, {},
                                        {"questions": {d["id"]: d["question"]}}, undoable=False)
                return self._send(200, {"ok": True, "decision": d})
            except (decisions.DecisionError, changes.ChangeError) as e:
                return self._send(400, {"ok": False, "error": {"code": getattr(e, 'code', 'error'), "message": str(e)}})
        elif p == "/api/alerts/mute":
            return self._send(200, alarm_mute(body.get("minutes", 60)))
        elif p in ("/api/alerts/raise", "/api/alerts/ack"):
            try:
                if p == "/api/alerts/raise":
                    return self._send(200, alert_raise(self.app, body, self._actor()))
                return self._send(200, alert_ack(self.app, {"id": body.get("id"), "all": body.get("all")}, self._actor()))
            except alerts.AlertError as e:
                return self._send(404 if e.code == "unknown_alert" else 400,
                                  {"ok": False, "error": {"code": e.code, "message": str(e)}})
        elif p == "/api/move-project":
            keys = body.get("keys") if isinstance(body.get("keys"), list) else [body.get("key")]
            keys = [str(k) for k in keys if k and not str(k).startswith("batch:")]
            if not keys:
                return self._send(400, {"ok": False, "error": "no session keys"})
            return self._send(200, {"ok": True, "count": st.move_to_project(keys, str(body.get("repo") or "")),
                                    "repo": str(body.get("repo") or "")})
        elif p == "/api/copilot":
            key = str(body.get("key") or "").strip()
            model = str(body.get("model") or "").strip()
            if key and not re.match(r"^[a-z][a-z0-9_-]*:\S+$", key):
                return self._send(400, {"ok": False, "error": "key must be <engine>:<id>"})
            if model and not re.match(r"^[A-Za-z0-9_.-]+/\S+$", model):
                return self._send(400, {"ok": False, "error": "model must be <provider>/<id>"})
            before = st.set_copilot(key)
            switched = None
            if model and key.startswith("pi:"):
                provider, _, mid = model.partition("/")
                switched = pi_run.set_model(self.app.args.pi_dir, key.split(":", 1)[1], provider, mid)
                if not switched.get("ok"):
                    return self._send(400, {"ok": False, "error": switched.get("error"),
                                            "copilot": self.app.copilot()})
            cid = self.app.changes.record(self._actor(), "copilot.set", {"key": key, "model": model or None},
                                          {"copilot": {"key": before or None}},
                                          {"copilot": {"key": key or None, "model": model or None}})
            return self._send(200, {"ok": True, "copilot": self.app.copilot(), "model": switched, "change": cid})
        elif p == "/api/owner":
            try:
                res = actions.dispatch(self, "project.owner", {"repo": body.get("repo"), "key": body.get("key") or ""})
            except actions.ActionError as e:
                return self._send(400, {"ok": False, "error": e.message, "field": e.field})
            return self._send(200, res["result"])
        elif p == "/api/supervisor":
            code, res = supervisor_run(body, self._actor(), "http://127.0.0.1:%d" % self.server.server_address[1])
            return self._send(code, res)
        elif p == "/api/desktop-map":
            group, repo = str(body.get("group") or "").strip(), str(body.get("repo") or "")
            if not group:
                return self._send(400, {"ok": False, "error": "group required"})
            before = st.map_desktop_group(group, repo)
            cid = self.app.changes.record(self._actor(), "desktop-group.map", {"group": group, "repo": repo},
                                          {"desktop_map": {group: before}}, {"desktop_map": {group: repo or None}})
            return self._send(200, {"ok": True, "group": group, "repo": repo, "change": cid})
        elif p == "/api/ask/answer":
            try:
                body
            except Exception:
                body = {}
            key = str(body.get("key") or "")
            source = str(body.get("source") or "")
            text = body.get("text")
            answers = body.get("answers")
            if source == "relay":
                try:
                    base = urllib.parse.urlparse(self.app.ccc.base)
                    sid = key.split(':')[-1] if ':' in key else key
                    payload = json.dumps({"session_id": sid, "answers": answers}).encode()
                    c = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=10)
                    c.request("POST", "/api/answer-question", body=payload, headers={"Content-Type": "application/json", "Host": base.netloc})
                    r = c.getresponse()
                    out = r.read()
                    c.close()
                    try:
                        res = json.loads(out or b"{}")
                    except Exception:
                        res = {"raw": out.decode('utf-8','replace')}
                    self.app.changes.record(self._actor(), "session.answer", {"key": key, "source": source}, {}, {"answer": {"source": source}}, undoable=False)
                    return self._send(200, res)
                except Exception as e:
                    return self._send(500, {"error": str(e)})
            else:
                if text is None and isinstance(answers, list):
                    # join labels/texts
                    parts = []
                    for a in answers:
                        if isinstance(a, dict):
                            t = a.get('text') or a.get('label')
                            if t:
                                q = str(a.get('q') or '').strip() if len(answers) > 1 else ''
                                parts.append("%s: %s" % (q, t) if q else str(t))
                    text = '; '.join(parts)   # several questions: "Disk: Delete all 6; Mac CI: Install here"
                if text is None:
                    text = ''
                resd = self.app.deliver(key, str(text))
                if resd == "moved":
                    return self._send(409, self.app.moved_reply(key.partition(":")[2], str(text)))
                if resd != "sent":
                    return self._send(500, {"error": resd or "deliver failed"})
                self.app.changes.record(self._actor(), "session.answer", {"key": key, "source": source}, {}, {"answer": {"source": source, "text": str(text)}}, undoable=False)
                return self._send(200, {"ok": True})
        elif p == "/api/unhide-scope":
            repo = str(body.get("repo") or "")
            group = str(body.get("group")) if body.get("group") is not None else None
            t = self.app.tree("all", show_hidden=True)
            r = next((x for x in t["repos"] if x["key"] == repo), None)
            if not r:
                return self._send(404, {"ok": False, "error": "unknown project"})
            groups = [g for g in r["groups"] if group is None or g["name"] == group]
            keys = [s["key"] for g in groups for s in g["items"] if s.get("hidden")]
            keys += ["r:" + repo] if group is None else []
            keys += ["g:%s|%s" % (repo, g["name"]) for g in groups]
            hidden = st.snapshot()["hidden"]
            keys = [k for k in keys if k in hidden]
            st.set_hidden(keys, False)
            return self._send(200, {"ok": True, "count": len(keys)})
        elif p == "/api/hide/undo":
            entry = st.undo_hide(str(body.get("id") or ""))
            return self._send(200 if entry else 404, {"ok": bool(entry), "entry": entry})
        elif p == "/api/group":
            repo, action = str(body.get("repo") or ""), body.get("action")
            if action == "add":
                st.add_group(repo, body.get("name"))
            elif action == "rename":
                st.rename_group(repo, body.get("name"), body.get("new_name"))
            elif action == "remove":
                st.remove_group(repo, body.get("name"))
            else:
                return self._send(400, {"error": "unknown action"})
            cid = self.app.changes.record(self._actor(), "group.%s" % action, {"repo": repo, "name": body.get("name"), "new_name": body.get("new_name")},
                                          {}, {}, undoable=False)
            return self._send(200, {"ok": True, "change": cid})
        elif p == "/api/order":
            kind = str(body.get("kind") or "")
            actor = self._actor()
            if kind == "repos":
                keys = body.get("keys") if isinstance(body.get("keys"), list) else []
                keys = [str(k) for k in keys if k]
                before = list(st.snapshot().get("repo_order") or [])
                st.set_repo_order(keys)
                after = list(st.snapshot().get("repo_order") or [])
                cid = self.app.changes.record(actor, "order.repos", {"keys": keys},
                                              {"repo_order": {"_": before}}, {"repo_order": {"_": after}},
                                              undoable=False)
                return self._send(200, {"ok": True, "keys": after, "change": cid})
            elif kind == "groups":
                repo = str(body.get("repo") or "")
                names = body.get("names") if isinstance(body.get("names"), list) else []
                names = [str(n) for n in names if n]
                if not repo:
                    return self._send(400, {"ok": False, "error": "repo required"})
                before = list((st.snapshot().get("group_order") or {}).get(repo) or [])
                st.set_group_order(repo, names)
                after = list((st.snapshot().get("group_order") or {}).get(repo) or [])
                cid = self.app.changes.record(actor, "order.groups", {"repo": repo, "names": names},
                                              {"group_order": {repo: before}}, {"group_order": {repo: after}},
                                              undoable=False)
                return self._send(200, {"ok": True, "repo": repo, "names": after, "change": cid})
            elif kind == "groups":
                repo = str(body.get("repo") or "")
                names = body.get("names") if isinstance(body.get("names"), list) else []
                names = [str(n) for n in names if n]
                if not repo:
                    return self._send(400, {"ok": False, "error": "repo required"})
                before = list((st.snapshot().get("group_order") or {}).get(repo) or [])
                st.set_group_order(repo, names)
                after = list((st.snapshot().get("group_order") or {}).get(repo) or [])
                cid = self.app.changes.record(actor, "order.groups", {"repo": repo, "names": names},
                                              {"group_order": {repo: before}}, {"group_order": {repo: after}},
                                              undoable=False)
                return self._send(200, {"ok": True, "repo": repo, "names": after, "change": cid})
            else:
                return self._send(400, {"ok": False, "error": "bad kind"})
        else:
            return self._send(404, {"error": "not found"})
        return self._send(200, {"ok": True})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ccc", default=os.environ.get("CCC_URL", "http://localhost:8090"), help="CCC base URL")
    ap.add_argument("--port", type=int, default=int(os.environ.get("CCC_NAV_PORT", 8095)))
    ap.add_argument("--state", default=os.environ.get("CCC_NAV_STATE", "~/.ccc-navigator/state.json"))
    ap.add_argument("--pi-dir", default=os.path.join(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent"), "sessions"))
    ap.add_argument("--orca-dir", default=os.environ.get("ORCA_DATA_DIR") or None,
                    help="Orca's data folder (auto-detected when omitted)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    Handler.app = App(args)
    Handler.remote_cfg = remote.load_config()
    Handler.remote_store = remote.Store(Handler.remote_cfg.state_dir)
    Handler.limiter = remote.RateLimiter()
    def _warm():  # the first full-history tree reads every transcript header; do it before anyone asks
        for w in ("1d", "all"):
            try:
                Handler.app.tree(w, True)
            except Exception:
                pass
    threading.Thread(target=_warm, daemon=True).start()
    every = float(os.environ.get("CCC_NAV_DEFAULTS_EVERY") or 300)     # seconds; 0 = never apply defaults here

    def _defaults():    # approvals nobody objected to go ahead when their deadline day is over
        while True:
            time.sleep(every)
            try:
                Handler.app.apply_defaults()
            except Exception as e:
                print("defaults: %s: %s" % (type(e).__name__, e), file=sys.stderr)
    if every > 0:
        threading.Thread(target=_defaults, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"CCC Navigator on {url}  (reading CCC at {args.ccc})")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
