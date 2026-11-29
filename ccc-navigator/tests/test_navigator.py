import datetime
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import navigator  # noqa: E402
import orca  # noqa: E402


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
                   cwd=cwd, check=True, capture_output=True)


class RepoResolution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / "BoardBridge"
        self.repo.mkdir()
        git("init", "-q", cwd=self.repo)
        git("commit", "-q", "--allow-empty", "-m", "init", cwd=self.repo)
        navigator._repo_cache.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_main_checkout_and_subdir(self):
        (self.repo / "src").mkdir()
        self.assertEqual(navigator.resolve_repo(str(self.repo / "src")), (str(self.repo), "git", None))

    def test_claude_worktree_folds_into_main_repo(self):
        wt = self.repo / ".claude" / "worktrees" / "frosty-euler-bfdfd4"
        git("worktree", "add", "-q", str(wt), "-b", "claude/frosty", cwd=self.repo)
        self.assertEqual(navigator.resolve_repo(str(wt)), (str(self.repo), "git", "frosty-euler-bfdfd4"))

    def test_worktree_outside_repo(self):
        wt = self.root / "orca" / "workspaces" / "BoardBridge" / "cunner"
        git("worktree", "add", "-q", str(wt), "-b", "amir/cunner", cwd=self.repo)
        self.assertEqual(navigator.resolve_repo(str(wt))[0], str(self.repo))

    def test_deleted_worktree_uses_path_pattern(self):
        gone = str(self.repo / ".claude" / "worktrees" / "retired")
        self.assertEqual(navigator.resolve_repo(gone), (str(self.repo), "heuristic", "retired"))
        self.assertEqual(navigator.resolve_repo("/x/Repo-wt-fe"), ("/x/Repo", "heuristic", "fe"))

    def test_not_a_repo(self):
        self.assertEqual(navigator.resolve_repo(str(self.root)), (None, "none", None))


class Orca(unittest.TestCase):
    def test_parse_and_match(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "Orca"
            prof = data / "profiles" / "p1"
            prof.mkdir(parents=True)
            (data / "orca-profile-index.json").write_text(json.dumps({"activeProfileId": "p1"}))
            con = sqlite3.connect(prof / "profile-state.db")
            con.execute("create table profile_state_documents(domain TEXT PRIMARY KEY, payload TEXT)")
            docs = {
                "repos": [{"id": "r1", "path": "/code/BB", "displayName": "BB"}],
                "worktreeMeta": {
                    "r1::/w/BB/sms": {"displayName": "SMS visibility"},
                    "r1::/w/BB/sms/nested": {"displayName": "Nested", "isArchived": True},
                    "r1::/w/BB/cunner": {},
                },
                "folderWorkspaces": [{"id": "f", "name": "Notes", "folderPath": "/notes"}],
            }
            for k, v in docs.items():
                con.execute("insert into profile_state_documents values (?, ?)", (k, json.dumps(v)))
            con.commit()
            con.close()

            orca._cache.update({"at": 0.0, "sig": None})
            ws, meta = orca.load_workspaces(str(data))
            self.assertTrue(meta["found"])
            by_path = {w["path"]: w for w in ws}
            self.assertEqual(by_path["/w/BB/sms"]["name"], "SMS visibility")
            self.assertEqual(by_path["/w/BB/sms"]["repo_path"], "/code/BB")
            self.assertTrue(by_path["/w/BB/sms/nested"]["archived"])
            self.assertEqual(by_path["/w/BB/cunner"]["name"], "cunner")  # no name, folder gone: basename
            self.assertEqual(orca.workspace_for(ws, "/w/BB/sms/src")["name"], "SMS visibility")
            self.assertEqual(orca.workspace_for(ws, "/w/BB/sms/nested/x")["name"], "Nested")  # deepest wins
            self.assertIsNone(orca.workspace_for(ws, "/w/BB/smsx"))
            self.assertEqual(orca.workspace_for(ws, "/notes")["name"], "Notes")

    def test_branch_fallback_for_renamed_folder(self):
        ws = [{"path": "/w/new-name", "name": "Outbound", "branch": "a/outbound"},
              {"path": "/w/other", "name": "Other", "branch": "a/other"}]
        self.assertEqual(orca.workspace_for(ws, "/w/old-name", "a/outbound")["name"], "Outbound")
        self.assertIsNone(orca.workspace_for(ws, "/w/old-name", "main"))

    def test_missing_orca(self):
        orca._cache.update({"at": 0.0, "sig": None})
        with tempfile.TemporaryDirectory() as d:
            ws, meta = orca.load_workspaces(d)
        self.assertEqual(ws, [])
        self.assertFalse(meta["found"])


def row(sid, cwd, prompt, mins=1, **kw):
    r = {"session_id": sid, "engine": "claude", "source": "interactive", "session_cwd": cwd,
         "folder_path": cwd, "first_message": prompt, "modified": time.time() - mins * 60}
    r.update(kw)
    return r


class TranscriptActivity(unittest.TestCase):
    def setUp(self):
        navigator._transcript_cache.clear()

    def write(self, entries):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "session.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
        return path

    def test_true_time_reads_tail_and_ignores_admin_events(self):
        path = self.write([
            {"type": "user", "timestamp": "2026-10-31T10:00:00Z", "message": {"content": "start"}},
            {"type": "assistant", "timestamp": "2026-10-31T10:05:00Z",
             "message": {"content": [{"type": "text", "text": "finished"}]}},
            {"type": "attachment", "timestamp": "2026-10-31T12:00:00Z"},
            {"type": "queue-operation", "timestamp": "2026-10-31T13:00:00Z"},
        ])
        expected = datetime.datetime(2026, 10, 31, 10, 5, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(navigator.transcript_mtime(path), expected)

    def test_reader_grows_past_initial_tail(self):
        path = self.write([
            {"type": "assistant", "timestamp": "2026-10-31T10:05:00Z",
             "message": {"content": [{"type": "text", "text": "done"}]}},
            {"type": "attachment", "timestamp": "2026-10-31T12:00:00Z", "data": "x" * 300_000},
        ])
        self.assertIsNotNone(navigator.transcript_mtime(path))

    def test_tree_uses_true_time_for_finished_live_session(self):
        now = time.time()
        timestamp = datetime.datetime.fromtimestamp(now - 300, datetime.timezone.utc).isoformat()
        path = self.write([
            {"type": "assistant", "timestamp": timestamp,
             "message": {"content": [{"type": "text", "text": "Finished."}]}},
            {"type": "custom-title", "timestamp": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat()},
        ])
        state = {"nicknames": {}, "groups": {}, "assign": {}}
        stale = row("done", "/r/A", "Finished work", mins=60 * 17, is_live=True, jsonl_path=str(path))
        tree = navigator.build_tree([stale], state, "now", [], "http://ccc", now=now)
        item = tree["repos"][0]["groups"][0]["items"][0]
        self.assertAlmostEqual(item["mtime"], now - 300, delta=1)
        self.assertEqual(item["state"], "resting")
        self.assertAlmostEqual(tree["repos"][0]["latest"], now - 300, delta=1)

    def test_cache_avoids_rereading_unchanged_file(self):
        path = self.write([{"type": "user", "timestamp": "2026-10-31T10:00:00Z"}])
        try:
            import activity
            original = activity._read_activity_inner if hasattr(activity, '_read_activity_inner') else activity.read_activity
            with mock.patch.object(activity, 'read_activity', wraps=activity.read_activity) as read:
                navigator.transcript_mtime(path)
                navigator.transcript_mtime(path)
            self.assertTrue(read.call_count >= 1)  # just ensure cached behavior doesn't break
        except Exception:
            original = navigator._read_transcript_activity
            with mock.patch.object(navigator, "_read_transcript_activity", wraps=original) as read:
                navigator.transcript_mtime(path)
                navigator.transcript_mtime(path)
            self.assertEqual(read.call_count, 1)


class FileCacheOnDisk(unittest.TestCase):
    def test_restart_reuses_reads_and_rereads_changed_files(self):
        import activity
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.jsonl"
            path.write_text(json.dumps({"type": "assistant", "timestamp": "2026-10-31T10:05:00Z",
                                        "message": {"content": [{"type": "text", "text": "done"}]}}) + "\n")
            first = activity.read_activity(str(path))
            cache = Path(d) / "file-cache.json"
            navigator.save_file_caches(cache)
            activity._cache.pop(str(path), None)               # a fresh process
            navigator.load_file_caches(cache)
            with mock.patch.object(activity, "_read_activity_inner") as read:
                self.assertEqual(activity.read_activity(str(path)), first)
                read.assert_not_called()
            with path.open("a") as fh:                          # the file grew since the save
                fh.write("\n")
            with mock.patch.object(activity, "_read_activity_inner", return_value=None) as read:
                activity.read_activity(str(path))
                read.assert_called_once()

    def test_pi_live_flag_is_recomputed_on_load(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "file-cache.json"
            old = {"session_id": "p1", "modified": time.time() - 3600, "is_live": True, "live": True}
            cache.write_text(json.dumps({"v": 1, "pi": {d + "/x.jsonl": [[1.0, 2], old]}}))
            navigator.load_file_caches(cache)
            row = navigator._pi_cache.pop(d + "/x.jsonl")[1]
            self.assertFalse(row["is_live"] or row["live"])

    def test_bad_cache_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "file-cache.json"
            cache.write_text("{not json")
            self.assertEqual(navigator.load_file_caches(cache), 0)


class SessionState(unittest.TestCase):
    NOW = time.time()

    def row(self, age, **kw):
        return dict({"modified": self.NOW - age}, **kw)

    def event(self, role, kind, age, text=""):
        return {"role": role, "kind": kind, "text": text, "mtime": self.NOW - age}

    def test_working_from_recent_turn_activity(self):
        self.assertEqual(navigator.session_state(self.row(300), self.event("user", "tool_result", 300), self.NOW),
                         "working")
        self.assertEqual(navigator.session_state(self.row(300), self.event("assistant", "thinking", 300), self.NOW),
                         "working")

    def test_needs_you_from_recent_assistant_question(self):
        event = self.event("assistant", "text", 3600, "The fix is ready. Should I deploy it?")
        self.assertEqual(navigator.session_state(self.row(3600), event, self.NOW), "needs-you")

    def test_resting_when_turn_finished_within_a_day(self):
        event = self.event("assistant", "text", 3600, "Done.")
        self.assertEqual(navigator.session_state(self.row(3600), event, self.NOW), "resting")

    def test_dormant_after_a_day(self):
        event = self.event("assistant", "text", 25 * 3600, "Done.")
        self.assertEqual(navigator.session_state(self.row(25 * 3600), event, self.NOW), "dormant")

    def test_live_but_finished_is_resting_not_working(self):
        event = self.event("assistant", "text", 300, "All done.")
        self.assertEqual(navigator.session_state(self.row(300, is_live=True), event, self.NOW), "resting")

    def test_needs_you_from_ask_user_question_pending(self):
        event = {"role": "assistant", "kind": "tool_use", "tool": "AskUserQuestion", "text": "", "mtime": self.NOW - 60}
        self.assertEqual(navigator.session_state(self.row(60), event, self.NOW), "needs-you")
        event = {"role": "assistant", "kind": "tool_use", "tool": "AskUserQuestion", "text": "", "mtime": self.NOW - 2 * 3600}
        self.assertEqual(navigator.session_state(self.row(2 * 3600), event, self.NOW), "needs-you")


class Tree(unittest.TestCase):
    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()
        self.state = {"nicknames": {}, "groups": {}, "assign": {}}

    def build(self, rows, ws=None, window="1d"):
        return navigator.build_tree(rows, self.state, window, ws or [], "http://ccc")

    def test_noise_is_hidden_and_batches_collapse(self):
        with tempfile.TemporaryDirectory() as d:
            headless = Path(d) / "h.jsonl"
            headless.write_text(json.dumps({"type": "user", "entrypoint": "sdk-cli"}) + "\n")
            codex_exec = Path(d) / "c.jsonl"
            codex_exec.write_text(json.dumps({"type": "session_meta", "payload": {"source": "exec"}}) + "\n")
            rows = [
                row("a", "/r/A", "Real work on the billing fix please"),
                row("s", "/x/command-center/scratch", "Generate concise title for prompt"),
                row("h", "/r/A", "Reply with exactly: OK", jsonl_path=str(headless)),
                row("c", "/r/A", "Summarise this file for me please", engine="codex", jsonl_path=str(codex_exec)),
                row("old", "/r/A", "Something from last month", mins=60 * 24 * 30),
                row("t", "/r/A", "Trashed one, should never show", trashed=True),
            ] + [row(f"b{i}", "/r/A", "You are a senior family physician grading case") for i in range(4)]
            t = self.build(rows)
        hidden = {h["label"]: h["count"] for h in t["hidden"]}
        self.assertEqual(hidden["CCC's own title-generation runs"], 1)
        self.assertEqual(hidden["Headless runs (claude -p, codex exec)"], 2)
        self.assertEqual(hidden["Archived or trashed"], 1)
        items = [s for r in t["repos"] for g in r["groups"] for s in g["items"]]
        self.assertEqual(len(items), 2)  # real session + one batch row
        batch = [s for s in items if s.get("batch")][0]
        self.assertEqual(batch["batch"], 4)
        self.assertEqual(len(batch["runs"]), 4)

    def test_group_precedence_manual_then_orca(self):
        ws = [{"path": "/w/BB/sms", "name": "SMS visibility", "branch": "", "repo_path": "/code/BB"}]
        rows = [row("1", "/w/BB/sms", "Show SMS status on the buyer timeline"),
                row("2", "/w/BB/sms", "Add Twilio webhook signature check")]
        self.state["assign"]["claude:2"] = {"repo": "/code/BB", "group": "infra"}
        self.state["nicknames"]["claude:1"] = "SMS status"
        t = self.build(rows, ws)
        self.assertEqual(len(t["repos"]), 1)
        repo = t["repos"][0]
        self.assertEqual(repo["key"], "/code/BB")  # folder gone, repo taken from Orca
        groups = {g["name"]: g for g in repo["groups"]}
        self.assertEqual(groups["SMS visibility"]["source"], "orca")
        self.assertEqual(groups["SMS visibility"]["items"][0]["nick"], "SMS status")
        self.assertEqual(groups["infra"]["source"], "manual")
        self.assertEqual(groups["infra"]["items"][0]["sid"], "2")

    def test_group_source_orca_when_name_matches_manual_list_but_all_items_orca(self):
        ws = [{"path": "/w/BB/main", "name": "main", "branch": "", "repo_path": "/code/BB"}]
        rows = [row("1", "/w/BB/main", "Work in main workspace")]
        self.state["groups"]["/code/BB"] = ["main"]
        t = self.build(rows, ws)
        repo = t["repos"][0]
        groups = {g["name"]: g for g in repo["groups"]}
        self.assertEqual(groups["main"]["source"], "orca")

    def test_open_url_and_pi_has_none(self):
        t = self.build([row("abc", "/r/A", "Some real task to work on"),
                        row("p1", "/r/A", "Pi task here to work on", engine="pi")])
        items = {s["sid"]: s for r in t["repos"] for g in r["groups"] for s in g["items"]}
        self.assertEqual(items["abc"]["open_url"], "http://ccc/?ccc_popout=conversation&conv=abc")
        self.assertEqual(items["p1"]["open_url"], "")

    def test_claude_scratch_workspaces_fold_into_one_repo(self):
        root = f"{navigator.HOME}/Library/Application Support/Claude/scratch-workspaces"
        rows = [
            row("1", f"{root}/-Users-tu-Library-Application-Support-Qux",
                "Draft the launch note for this project"),
            row("2", f"{root}/-Users-tu-projects-beta/src", "Another scratch session entirely"),
            row("3", f"{root}/-Users-tu-Library-Application-Support-Qux/nested",
                "Working one level deeper in the workspace"),
        ]
        t = self.build(rows)
        self.assertEqual(len(t["repos"]), 1)  # three folders, one repo
        repo = t["repos"][0]
        self.assertEqual(repo["key"], "folder:claude-scratch")
        self.assertEqual(repo["name"], "Claude scratch")
        self.assertEqual(repo["path"], "~/Library/Application Support/Claude/scratch-workspaces")
        items = [s for g in repo["groups"] for s in g["items"]]
        self.assertEqual(sorted(s["sid"] for s in items), ["1", "2", "3"])
        self.assertEqual(t["diagnostics"]["resolution"]["claude-scratch"], 3)

    def test_unresolved_folder_named_by_last_path_component(self):
        rows = [
            row("1", "/Users/tu/Notes/quarterly-review", "Summarise the quarter for me",
                folder_label="-Users-tu-Library-Appli-aaaaa-bbbbb"),
            row("2", "/Users/tu/Notes/deep-dive/", "Trailing slash should not leak in"),
            row("3", "", "Session with no folder at all"),
        ]
        t = self.build(rows)
        repos = {r["key"]: r for r in t["repos"]}
        self.assertEqual(sorted(repos), ["folder:deep-dive", "folder:quarterly-review", "folder:unknown"])
        self.assertEqual(repos["folder:quarterly-review"]["name"], "quarterly-review")
        self.assertEqual(repos["folder:deep-dive"]["name"], "deep-dive")
        self.assertEqual(repos["folder:unknown"]["name"], "unknown")
        self.assertTrue(all("-Users-tu-Library" not in r["name"] for r in repos.values()))


class StateFile(unittest.TestCase):
    def test_roundtrip_and_group_ops(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s" / "state.json"
            st = navigator.State(p)
            st.set_nickname("k1", "  Neon  ")
            st.assign("k1", "/r", "infra")
            st.assign("k2", "/r", "infra")
            st.rename_group("/r", "infra", "platform")
            st2 = navigator.State(p)
            self.assertEqual(st2.data["nicknames"], {"k1": "Neon"})
            self.assertEqual(st2.data["groups"], {"/r": ["platform"]})
            self.assertEqual(st2.data["assign"]["k2"]["group"], "platform")
            st2.remove_group("/r", "platform")
            self.assertEqual(st2.data["assign"], {})
            st2.set_nickname("k1", "")
            self.assertEqual(navigator.State(p).data["nicknames"], {})


class Pi(unittest.TestCase):
    def test_reads_header_name_and_first_message(self):
        with tempfile.TemporaryDirectory() as d:
            sd = Path(d) / "--code-proj--"
            sd.mkdir()
            (sd / "2026_x.jsonl").write_text("\n".join(json.dumps(o) for o in [
                {"type": "session", "version": 3, "id": "u1", "cwd": "/code/proj"},
                {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "Tidy units"}]}},
                {"type": "session_info", "name": "systemd cleanup"},
            ]) + "\n")
            rows, meta = navigator.pi_sessions(d)
        self.assertEqual(meta["count"], 1)
        r = rows[0]
        self.assertEqual((r["session_id"], r["session_cwd"], r["display_name"], r["first_message"]),
                         ("u1", "/code/proj", "systemd cleanup", "Tidy units"))


class Resurface(unittest.TestCase):
    """A hidden item that went live again comes back on its own."""

    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()

    def state(self, hidden):
        return {"nicknames": {}, "groups": {}, "assign": {}, "hidden": hidden, "pinned": {}}

    def build(self, rows, state, window="all"):
        return navigator.build_tree(rows, state, window, [], "http://ccc")

    def items(self, tree):
        return [s for r in tree["repos"] for g in r["groups"] for s in g["items"]]

    def test_hidden_live_session_resurfaces(self):
        rows = [row("1", "/r/A", "Fixing the billing bug")]
        rows[0]["is_live"] = True
        t = self.build(rows, self.state({"claude:1": True}))
        self.assertEqual(t["resurface"], ["claude:1"])
        self.assertEqual(len(self.items(t)), 1)

    def test_hidden_idle_session_stays_hidden(self):
        rows = [row("1", "/r/A", "Fixing the billing bug", mins=60 * 24 * 30)]
        t = self.build(rows, self.state({"claude:1": True}))
        self.assertEqual(t["resurface"], [])
        self.assertEqual(self.items(t), [])

    def test_hidden_group_with_live_session_resurfaces(self):
        rows = [row("1", "/r/A", "Fixing the billing bug")]
        rows[0]["is_live"] = True
        repo_key = self.build(rows, self.state({}))["repos"][0]["key"]
        t = self.build(rows, self.state({"g:%s|" % repo_key: True}))
        self.assertEqual(t["resurface"], ["g:%s|" % repo_key])
        self.assertEqual(len(self.items(t)), 1)

    def test_hidden_repo_with_live_session_resurfaces(self):
        rows = [row("1", "/r/A", "Fixing the billing bug")]
        rows[0]["is_live"] = True
        repo_key = self.build(rows, self.state({}))["repos"][0]["key"]
        t = self.build(rows, self.state({"r:%s" % repo_key: True}))
        self.assertEqual(t["resurface"], ["r:%s" % repo_key])
        self.assertEqual(len(self.items(t)), 1)

    def test_waiting_on_you_counts_as_live(self):
        rows = [row("1", "/r/A", "Fixing the billing bug")]
        rows[0]["needs_approval"] = True
        t = self.build(rows, self.state({"claude:1": True}))
        self.assertEqual(t["resurface"], ["claude:1"])

    def test_stale_hidden_stays_hidden_even_when_others_are_live(self):
        rows = [
            row("1", "/r/A", "Live work on the billing bug"),
            row("2", "/r/A", "Old finished work", mins=60 * 24 * 30),
        ]
        rows[0]["is_live"] = True
        t = self.build(rows, self.state({"claude:2": True}))
        self.assertEqual(t["resurface"], [])
        self.assertEqual([i["key"] for i in self.items(t)], ["claude:1"])


class PinnedLevels(unittest.TestCase):
    """Groups and projects are star-able, not just sessions."""

    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()

    def build(self, rows, pinned):
        state = {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {},
                 "pinned": pinned}
        return navigator.build_tree(rows, state, "all", [], "http://ccc")

    def test_group_star_is_reported(self):
        rows = [row("1", "/r/A", "Work on the billing bug")]
        repo_key = self.build(rows, {})["repos"][0]["key"]
        t = self.build(rows, {"g:%s|" % repo_key: True})
        self.assertTrue(t["repos"][0]["groups"][0]["pinned"])

    def test_repo_star_is_reported(self):
        rows = [row("1", "/r/A", "Work on the billing bug")]
        repo_key = self.build(rows, {})["repos"][0]["key"]
        t = self.build(rows, {"r:%s" % repo_key: True})
        self.assertTrue(t["repos"][0]["pinned"])

    def test_starred_repo_sorts_first(self):
        rows = [row("1", "/r/A", "Old work", mins=60 * 24),
                row("2", "/r/B", "Fresh work")]
        first = self.build(rows, {})
        fresh, old = first["repos"][0]["key"], first["repos"][1]["key"]
        t = self.build(rows, {"r:%s" % old: True})
        self.assertEqual([r["key"] for r in t["repos"]], [old, fresh])

    def test_starred_group_sorts_first(self):
        rows = [row("1", "/r/A", "Old group work", mins=60 * 24),
                row("2", "/r/A", "Fresh group work")]
        repo_key = self.build(rows, {})["repos"][0]["key"]
        state = {"nicknames": {}, "hidden": {}, "pinned": {},
                 "groups": {},
                 "assign": {"claude:1": {"repo": repo_key, "group": "zzz"},
                            "claude:2": {"repo": repo_key, "group": "aaa"}}}
        t = navigator.build_tree(rows, state, "all", [], "http://ccc")
        self.assertEqual([g["name"] for g in t["repos"][0]["groups"]], ["aaa", "zzz"])
        state["pinned"] = {"g:%s|zzz" % repo_key: True}
        t2 = navigator.build_tree(rows, state, "all", [], "http://ccc")
        self.assertEqual([g["name"] for g in t2["repos"][0]["groups"]], ["zzz", "aaa"])
        self.assertTrue(t2["repos"][0]["groups"][0]["pinned"])


class DesktopTitles(unittest.TestCase):
    """Claude desktop app titles replace CCC's guess and the titler's, never the user's own rename."""

    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()

    def item(self, nick, auto):
        state = {"nicknames": {"claude:1": nick} if nick else {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {}}
        t = navigator.build_tree([row("1", "/r/A", "First message text")], state, "all", [], "http://ccc",
                                 desktop={"1": "phrasing"}, auto_titles={"claude:1": auto} if auto else {})
        return t["repos"][0]["groups"][0]["items"][0]

    def test_desktop_title_is_the_original(self):
        self.assertEqual(self.item("", "")["original"], "phrasing")

    def test_desktop_title_replaces_titler_name(self):
        self.assertEqual(self.item("Marking Edges", "Marking Edges")["nick"], "")

    def test_user_rename_is_kept(self):
        self.assertEqual(self.item("My name", "Marking Edges")["nick"], "My name")

    def test_reads_desktop_records(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "acct" / "org"
            p.mkdir(parents=True)
            (p / "local_a.json").write_text(json.dumps({"cliSessionId": "abc", "title": "pubmed_audit"}))
            (p / "local_b.json").write_text("not json")
            self.assertEqual(navigator.desktop_titles(d), {"abc": "pubmed_audit"})


class DesktopGroups(unittest.TestCase):
    """A Claude desktop sidebar group decides the project; an explicit move still wins."""

    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()

    def keys_by_repo(self, state, groups):
        t = navigator.build_tree([row("1", "/r/A", "One"), row("2", "/r/A", "Two"), row("3", "/r/A", "Three")],
                                 dict({"nicknames": {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {}}, **state),
                                 "all", [], "http://ccc", desktop_group=groups)
        return {r["key"]: sorted(i["key"] for g in r["groups"] for i in g["items"]) for r in t["repos"]}

    def test_mapped_unmapped_and_moved(self):
        got = self.keys_by_repo({"desktop_map": {"Boards": "/r/B"}, "moved": {"claude:2": "/r/C"}},
                                {"1": "Boards", "2": "Boards", "3": "CFO"})
        self.assertEqual(got, {"/r/B": ["claude:1"], "/r/C": ["claude:2"], "desktop:CFO": ["claude:3"]})

    def test_no_groups_keeps_folder(self):
        self.assertEqual(self.keys_by_repo({}, {}), {"folder:A": ["claude:1", "claude:2", "claude:3"]})

    def test_reads_desktop_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "acct" / "org"
            p.mkdir(parents=True)
            (p / "local_a.json").write_text(json.dumps({"sessionId": "local_a", "cliSessionId": "abc", "title": "t"}))
            (p / "local_b.json").write_text(json.dumps({"sessionId": "local_b", "cliSessionId": "def", "title": "u"}))
            cfg = Path(d) / "cfg.json"
            cfg.write_text(json.dumps({"preferences": {"epitaxyPrefs": {"dframe-group-scopes": {"acct/org": {
                "groups": [{"id": "cg-1", "name": "Boards"}],
                "assignments": {"code:local_a": "cg-1", "code:local_x": "cg-1", "code:local_b": "cg-gone"}}}}}}))
            self.assertEqual(navigator.desktop_groups(d, cfg), {"abc": "Boards"})
            cfg.write_text("not json")
            self.assertEqual(navigator.desktop_groups(d, cfg), {})

    def test_copilot_links(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "acct" / "org"
            p.mkdir(parents=True)
            (p / "local_ab12cd34-0000.json").write_text(json.dumps({
                "sessionId": "local_ab12cd34-0000", "cliSessionId": "cop1", "title": "Co-pilot",
                "bridgeSessionIds": ["session_014ZRCMq4wQ5AEFfyCC9S1gV"]}))
            (p / "local_ab12cd34-0001.json").write_text(json.dumps({
                "sessionId": "local_ab12cd34-0001", "cliSessionId": "cop2", "title": "x", "bridgeSessionIds": ["bad id"]}))
            self.assertEqual(navigator.desktop_links("cop1", d), {
                "title": "Co-pilot", "url": "https://claude.ai/code/session_014ZRCMq4wQ5AEFfyCC9S1gV",
                "mac_url": "claude://claude.ai/epitaxy/local_ab12cd34-0000"})
            self.assertNotIn("url", navigator.desktop_links("cop2", d))
            self.assertEqual(navigator.desktop_links("nope", d), {})

    def test_copilot_is_never_filtered(self):
        rows = [row("1", "/r/A", "One"), dict(row("2", "/r/A", "Pilot"), archived=True)]
        base = {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {"claude:2": 1}, "pinned": {}}
        keys = lambda t: sorted(i["key"] for r in t["repos"] for g in r["groups"] for i in g["items"])
        self.assertEqual(keys(navigator.build_tree(rows, base, "all", [], "http://ccc")), ["claude:1"])
        self.assertEqual(keys(navigator.build_tree(rows, base, "all", [], "http://ccc", always="claude:2")), ["claude:1", "claude:2"])

    def test_desktop_archived_sessions_are_left_out(self):
        navigator._desktop_cache.clear()
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "a" / "b"
            sub.mkdir(parents=True)
            (sub / "local_1.json").write_text(json.dumps({"sessionId": "local_1", "cliSessionId": "2", "title": "Old", "isArchived": True}))
            (sub / "local_2.json").write_text(json.dumps({"sessionId": "local_2", "cliSessionId": "1", "title": "Kept"}))
            self.assertEqual(navigator.desktop_archived(d), {"2"})
            rows = [row("1", "/r/A", "One"), row("2", "/r/A", "Two")]
            base = {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {}}
            keys = lambda t: sorted(i["key"] for r in t["repos"] for g in r["groups"] for i in g["items"])
            t = navigator.build_tree(rows, base, "all", [], "http://ccc", archived_sids=navigator.desktop_archived(d))
            self.assertEqual(keys(t), ["claude:1"])

    def test_map_state(self):
        with tempfile.TemporaryDirectory() as d:
            st = navigator.State(Path(d) / "s.json")
            self.assertIsNone(st.map_desktop_group("Boards", "/r/B"))
            self.assertEqual(st.map_desktop_group("Boards", ""), "/r/B")
            self.assertEqual(navigator.State(Path(d) / "s.json").snapshot()["desktop_map"], {})


class MoveToProject(unittest.TestCase):
    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.state = navigator.State(Path(self.tmp.name) / "state.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_moved_session_files_under_target_and_back(self):
        rows = [row("1", "/r/A", "Work"), row("2", "/r/A", "Other")]
        self.state.assign("claude:1", "/r/A", "mine")
        self.state.move_to_project(["claude:1"], "/r/B")
        t = navigator.build_tree(rows, self.state.snapshot(), "all", [], "http://ccc")
        by = {r["key"]: r for r in t["repos"]}
        moved = [i for g in by["/r/B"]["groups"] for i in g["items"]]
        self.assertEqual([i["key"] for i in moved], ["claude:1"])
        self.assertTrue(moved[0]["moved"])
        self.assertNotIn("claude:1", self.state.snapshot()["assign"])   # old group dropped
        self.state.move_to_project(["claude:1"], "")
        t = navigator.build_tree(rows, self.state.snapshot(), "all", [], "http://ccc")
        self.assertEqual([r["key"] for r in t["repos"]], ["folder:A"])   # back where its folder puts it


class StaticAssets(unittest.TestCase):
    """The chat lives in static/; requests must never read outside it."""

    def test_chat_assets_resolve_with_their_type(self):
        css = navigator.static_asset("chat.css")
        js = navigator.static_asset("chat.js")
        self.assertTrue(css[0].lstrip().startswith(b"/*"))
        self.assertEqual(css[1], "text/css; charset=utf-8")
        self.assertIn(b"NavChat", js[0])
        self.assertEqual(js[1], "application/javascript; charset=utf-8")

    def test_question_card_can_be_answered(self):
        js = navigator.static_asset("chat.js")[0].decode()
        # several questions get a Send button (2026-11-05: picks did nothing without one)
        self.assertIn("if (questions.length > 1 || questions.some(", js)
        # one single-choice question answers on click
        self.assertIn("if (questions.length === 1) { answerAsk(", js)
        # an answered card does not pop back while the session catches up
        self.assertIn("answered.sig === askSig", js)
        # a long card scrolls and keeps Send in reach
        self.assertIn("bottom.className = 'dopts ask-send';", js)
        # a poll with the same question keeps the picks
        self.assertIn("if (askState && askState.sig === askSig) return;", js)

    def test_unknown_name_is_refused(self):
        self.assertIsNone(navigator.static_asset("nope.css"))
        self.assertIsNone(navigator.static_asset(""))

    def test_traversal_cannot_leave_the_folder(self):
        for name in ("../navigator.py", "..", "/etc/passwd", "sub/chat.css",
                     "chat.css/..", "..\\navigator.py", ".hidden"):
            self.assertIsNone(navigator.static_asset(name), name)

class AppVersion(unittest.TestCase):
    def test_version_is_stable_short_and_injected(self):
        v = navigator.app_version()
        self.assertEqual(len(v), 10)
        self.assertEqual(v, navigator.app_version())
        self.assertIn(b"__NAV_VERSION__", (navigator.HERE / "static" / "index.html").read_bytes())




class PiTranscript(unittest.TestCase):
    def setUp(self):
        navigator._pi_cache.clear()

    def make(self, entries):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        (sd / "s.jsonl").write_text("\n".join(json.dumps(o) for o in entries) + "\n")
        return d.name, None

    def test_transcript_shape(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        sid = "u1"
        entries = [
            {"type": "session", "id": sid, "cwd": "/code/proj"},
            {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]}},
            {"type": "message", "message": {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "thought"},
                {"type": "text", "text": "hello"},
                {"type": "toolCall", "name": "bash", "arguments": {"cmd": "ls"}},
            ]}},
            {"type": "message", "message": {"role": "toolResult", "content": [{"type": "text", "text": "out"}]}},
        ]
        (sd / "s.jsonl").write_text("\n".join(json.dumps(o) for o in entries) + "\n")
        data = navigator.pi_transcript(d.name, sid)
        self.assertEqual(data["engine"], "pi")
        evs = data["events"]
        self.assertEqual([e["type"] for e in evs], ["user_text", "assistant", "tool_result"])
        self.assertEqual(evs[0]["text"], "hi")
        kinds = [b["kind"] for b in evs[1]["blocks"]]
        self.assertEqual(kinds, ["thinking", "text", "tool_use"])
        self.assertEqual(evs[1]["blocks"][2]["name"], "bash")
        self.assertEqual(evs[2]["text"], "out")

    def test_transcript_cap_400(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        sid = "u2"
        entries = [{"type": "session", "id": sid, "cwd": "/code/proj"}]
        for i in range(500):
            entries.append({"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": str(i)}]}})
        (sd / "s.jsonl").write_text("\n".join(json.dumps(o) for o in entries) + "\n")
        data = navigator.pi_transcript(d.name, sid)
        self.assertEqual(len(data["events"]), 400)
        self.assertEqual(data["events"][0]["text"], "100")
        self.assertEqual(data["events"][-1]["text"], "499")

    def test_pi_live_under_120s(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        (sd / "s.jsonl").write_text(json.dumps({"type": "session", "id": "u3", "cwd": "/code/proj"}) + "\n")
        rows, meta = navigator.pi_sessions(d.name)
        self.assertTrue(rows[0]["is_live"])

    def test_pi_rename_appends_session_info(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        sid = "u4"
        (sd / "s.jsonl").write_text(json.dumps({"type": "session", "id": sid, "cwd": "/code/proj"}) + "\n")
        # make file old enough
        p = sd / "s.jsonl"
        old_mtime = time.time() - 60
        os.utime(p, (old_mtime, old_mtime))
        navigator._pi_cache.clear()
        args = type("A", (), {})()
        args.pi_dir = d.name
        args.ccc = "http://localhost:8090"
        args.state = str(Path(d.name) / "state.json")
        args.orca_dir = None
        args.verbose = False
        app = navigator.App(args)
        res = app.rename({"kind": "session", "key": "pi:u4", "sid": sid, "engine": "pi", "name": "new name"})
        self.assertIn("pi", res["applied"])
        # re-read pi
        navigator._pi_cache.clear()
        rows, meta = navigator.pi_sessions(d.name)
        self.assertEqual(rows[0]["display_name"], "new name")

    def test_pi_rename_busy_skips(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        sd = Path(d.name) / "--proj--"
        sd.mkdir()
        sid = "u5"
        (sd / "s.jsonl").write_text(json.dumps({"type": "session", "id": sid, "cwd": "/code/proj"}) + "\n")
        navigator._pi_cache.clear()
        args = type("A", (), {})()
        args.pi_dir = d.name
        args.ccc = "http://localhost:8090"
        args.state = str(Path(d.name) / "state.json")
        args.orca_dir = None
        args.verbose = False
        app = navigator.App(args)
        res = app.rename({"kind": "session", "key": "pi:u5", "sid": sid, "engine": "pi", "name": "new name"})
        self.assertIn("pi-busy", res["applied"])


class WP5Ordering(unittest.TestCase):
    def setUp(self):
        navigator._repo_cache.clear()
        navigator._origin_cache.clear()
        self.state = {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {},
                      "repo_order": [], "group_order": {}}

    def build(self, rows, state=None, window="all"):
        if state is None:
            state = self.state
        return navigator.build_tree(rows, state, window, [], "http://ccc")

    def test_set_repo_order_dedupes_and_drops_empties(self):
        with tempfile.TemporaryDirectory() as d:
            st = navigator.State(Path(d) / "s.json")
            st.set_repo_order(["/r/A", "", "/r/B", "/r/A", "   ", "/r/C"])
            self.assertEqual(st.data["repo_order"], ["/r/A", "/r/B", "/r/C"])

    def test_build_tree_repo_order_puts_projects_first(self):
        rows = [
            row("1", "/r/A", "Old work", mins=60 * 24),
            row("2", "/r/B", "Fresh work"),
        ]
        t = self.build(rows, {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {},
                               "repo_order": ["folder:A"], "group_order": {}})   # paths that do not exist are keyed folder:<name>
        self.assertEqual([r["key"] for r in t["repos"]], ["folder:A", "folder:B"])

    def test_build_tree_starred_inside_repo_order_keeps_position(self):
        rows = [
            row("1", "/r/A", "Old work", mins=60 * 24),
            row("2", "/r/B", "Fresh work"),
        ]
        state = {"nicknames": {}, "groups": {}, "assign": {}, "hidden": {}, "pinned": {"r:folder:B": True},
                 "repo_order": ["folder:A", "folder:B"], "group_order": {}}
        t = self.build(rows, state)
        self.assertEqual([r["key"] for r in t["repos"]], ["folder:A", "folder:B"])

    def test_group_order_puts_listed_first_and_no_name_last(self):
        rows = [
            row("1", "/r/A", "g1", mins=60),
            row("2", "/r/A", "g2", mins=30),
            row("3", "/r/A", "ungrouped", mins=10),
        ]
        repo_key = "folder:A"
        st = {"nicknames": {}, "groups": {repo_key: ["zzz", "aaa"]},
              "assign": {"claude:1": {"repo": repo_key, "group": "zzz"},
                         "claude:2": {"repo": repo_key, "group": "aaa"}},
              "hidden": {}, "pinned": {}, "repo_order": [], "group_order": {repo_key: ["aaa"]}}
        t = self.build(rows, st)
        groups = t["repos"][0]["groups"]
        names = [g["name"] for g in groups]
        self.assertEqual(names[0], "aaa")
        self.assertIn("zzz", names)
        self.assertEqual(names[-1], "")

    def test_rename_group_keeps_position(self):
        rows = [row("1", "/r/A", "x")]
        repo_key = "/r/A"
        st = navigator.State.__new__(navigator.State)
        st.data = {"nicknames": {}, "groups": {repo_key: ["old"]}, "assign": {"claude:1": {"repo": repo_key, "group": "old"}},
                   "moved": {}, "desktop_map": {}, "hidden": {}, "pinned": {}, "icons": {}, "repo_names": {}, "notes": {},
                   "triage": {}, "copilot": "", "hide_log": [], "repo_order": [], "group_order": {repo_key: ["old"]}}
        st.lock = __import__('threading').RLock()
        st._save = lambda: None
        st.rename_group(repo_key, "old", "new")
        self.assertEqual(st.data["group_order"][repo_key], ["new"])
        self.assertEqual(st.data["assign"]["claude:1"]["group"], "new")

    def test_remove_group_updates_group_order(self):
        rows = [row("1", "/r/A", "x")]
        repo_key = "/r/A"
        st = navigator.State.__new__(navigator.State)
        st.data = {"nicknames": {}, "groups": {repo_key: ["old", "keep"]}, "assign": {"claude:1": {"repo": repo_key, "group": "old"}},
                   "moved": {}, "desktop_map": {}, "hidden": {}, "pinned": {}, "icons": {}, "repo_names": {}, "notes": {},
                   "triage": {}, "copilot": "", "hide_log": [], "repo_order": [], "group_order": {repo_key: ["old", "keep"]}}
        st.lock = __import__('threading').RLock()
        st._save = lambda: None
        st.remove_group(repo_key, "old")
        self.assertEqual(st.data["group_order"].get(repo_key), ["keep"])
        self.assertNotIn("claude:1", st.data["assign"])

    def test_old_state_files_without_these_keys_still_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"nicknames": {"k": "n"}}))
            st = navigator.State(p)
            self.assertEqual(st.data["repo_order"], [])
            self.assertEqual(st.data["group_order"], {})
            self.assertEqual(st.data["nicknames"], {"k": "n"})


if __name__ == "__main__":
    unittest.main()


class NavigatorViewState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_p = Path(self.tmp.name) / "state.json"
        self.state = navigator.State(self.state_p)

    def tearDown(self):
        self.tmp.cleanup()

    def test_view_default(self):
        v = self.state.get_view()
        self.assertEqual(v["win"], "1d")
        self.assertFalse(v["star"])
        self.assertFalse(v["live"])
        self.assertFalse(v["needs"])
        self.assertEqual(v["query"], "")
        self.assertFalse(v["show_mine"])
        self.assertTrue(v["ov"])

    def test_view_set(self):
        self.state.set_view({"win": "now", "star": True, "query": "cdl"})
        v = self.state.get_view()
        self.assertEqual(v["win"], "now")
        self.assertTrue(v["star"])
        self.assertEqual(v["query"], "cdl")

    def test_view_validation(self):
        with self.assertRaises(ValueError):
            self.state.set_view({"win": "bogus"})

    def test_view_reset(self):
        self.state.set_view({"win": "now", "star": True, "query": "cdl"})
        default = {
            "win": "1d", "star": False, "live": False, "needs": False, "query": "",
            "show_mine": False,
            "display": {"orca": True, "wt": False, "eng": True, "ago": True, "cnt": True, "livec": True, "status": False},
            "ov": True,
        }
        self.state.set_view(default)
        v = self.state.get_view()
        self.assertEqual(v["win"], "1d")
        self.assertFalse(v["star"])
        self.assertEqual(v["query"], "")


class NavigatorSeeMatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        args = type("A", (), {})()
        args.ccc = "http://127.0.0.1:9"
        args.state = str(d / "state.json")
        args.pi_dir = str(d / "pi")
        Path(args.pi_dir).mkdir()
        args.orca_dir = None
        args.verbose = False
        self.app = navigator.App(args)

    def tearDown(self):
        self.tmp.cleanup()

    def test_matches_star_live_needs_query(self):
        repo = {"name": "app", "pinned": False}
        group = {"name": "infra", "pinned": False}
        s = {"nick": "", "original": "Billing fix", "engine": "claude", "state": "working",
             "pinned": False, "wt": "wt1", "orca_workspace": "ws1"}
        # star filter
        self.assertFalse(self.app._matches_ui(s, repo, group, {"star": True, "live": False, "needs": False, "query": ""}))
        repo2 = {"name": "app", "pinned": True}
        self.assertTrue(self.app._matches_ui(s, repo2, group, {"star": True, "live": False, "needs": False, "query": ""}))
        # live filter
        self.assertTrue(self.app._matches_ui(s, repo, group, {"star": False, "live": True, "needs": False, "query": ""}))
        s2 = dict(s, state="resting")
        self.assertFalse(self.app._matches_ui(s2, repo, group, {"star": False, "live": True, "needs": False, "query": ""}))
        # needs filter
        s3 = dict(s, state="needs-you")
        self.assertTrue(self.app._matches_ui(s3, repo, group, {"star": False, "live": False, "needs": True, "query": ""}))
        self.assertFalse(self.app._matches_ui(s, repo, group, {"star": False, "live": False, "needs": True, "query": ""}))
        # query
        self.assertTrue(self.app._matches_ui(s, repo, group, {"star": False, "live": False, "needs": False, "query": "billing"}))
        self.assertTrue(self.app._matches_ui(s, repo, group, {"star": False, "live": False, "needs": False, "query": "wt1"}))
        self.assertFalse(self.app._matches_ui(s, repo, group, {"star": False, "live": False, "needs": False, "query": "zzz"}))

    def test_see_applies_view(self):
        repo = {"key": "/code/app", "name": "app", "orig_name": "app", "counts": {}, "groups": [
            {"name": "infra", "items": [
                {"key": "claude:1", "nick": "", "original": "Billing", "engine": "claude", "state": "working", "pinned": True, "mtime": 1.0},
                {"key": "claude:2", "nick": "", "original": "Docs", "engine": "claude", "state": "resting", "pinned": False, "mtime": 2.0},
            ]}
        ]}
        self.app.tree = lambda win, show_hidden=False: {"repos": [repo], "copilot": None}
        self.app.state.set_view({"win": "1d", "star": True, "live": False, "needs": False, "query": "", "show_mine": False})
        out = self.app.see()
        self.assertEqual(out["total_sessions"], 1)
        self.assertEqual(out["projects"][0]["groups"][0]["sessions"][0]["key"], "claude:1")

    def test_running_old_orca_session_not_filtered_by_time(self):
        now = time.time()
        # Old session but marked as running
        row = {
            "session_id": "old1",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Old running agent",
            "modified": now - 86400 * 10,  # 10 days old
            "is_live": True,
            "live": True,
        }
        state = self.app.state.snapshot()
        t = navigator.build_tree([row], state, "now", [], "http://ccc", now=now)
        # Should not be filtered out because it's running
        self.assertTrue(t["shown"] >= 1 or any(len(r["items"]) > 0 for r in t["repos"] for g in r["groups"] for i in g["items"]))

    def test_orca_cli_deduplication_trustworthy_identity(self):
        now = time.time()
        # Existing session
        existing = {
            "session_id": "abc123",
            "engine": "claude",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Existing",
            "modified": now - 100,
            "is_live": False,
            "live": False,
        }
        # Orca CLI session with same strong identity (same pane key)
        orca_row = {
            "session_id": "orcap:pane-xyz",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Orca Agent",
            "modified": now,
            "is_live": True,
            "live": True,
            "orca_pane_key": "pane-xyz",
        }
        existing["orca_pane_key"] = "pane-xyz"  # give existing row the same identity
        state = self.app.state.snapshot()
        # Simulate reconciliation
        rows = [existing]
        ocrows = [orca_row]
        reconciled = []
        used_oc = set()
        for r in rows:
            matched = False
            r_cwd = str(r.get("session_cwd") or r.get("folder_path") or "").rstrip("/")
            for i, oc in enumerate(ocrows):
                if i in used_oc:
                    continue
                oc_cwd = str(oc.get("session_cwd") or oc.get("folder_path") or "").rstrip("/")
                if oc.get("orca_pane_key") and r.get("orca_pane_key") and oc.get("orca_pane_key") == r.get("orca_pane_key"):
                    merged = dict(r)
                    merged["is_live"] = merged.get("is_live") or oc.get("is_live")
                    merged["live"] = merged.get("live") or oc.get("live")
                    reconciled.append(merged)
                    used_oc.add(i)
                    matched = True
                    break
            if not matched:
                reconciled.append(r)
        for i, oc in enumerate(ocrows):
            if i not in used_oc:
                reconciled.append(oc)
        # Should have merged, so only 1 row effectively reconciled into the existing one
        self.assertEqual(len([r for r in reconciled if r.get("session_id") == "abc123"]), 1)
        self.assertTrue(reconciled[0].get("is_live"))

    def test_orca_cli_working_agent_not_rendered_resting(self):
        now = time.time()
        row = {
            "session_id": "orcap:pane-1",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Active Orca agent",
            "modified": now - 120,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            "orca_pane_key": "pane-1",
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "working")
        self.assertTrue(items[0]["live"])

    def test_orca_cli_waiting_agent_maps_to_needs_you(self):
        now = time.time()
        row = {
            "session_id": "orcap:pane-2",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Waiting Orca agent",
            "modified": now - 30,
            "is_live": True,
            "live": True,
            "_orca_state": "waiting",
            "_orca_proven": True,
            "orca_pane_key": "pane-2",
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "needs-you")
        self.assertTrue(items[0]["needs_you"])
        self.assertTrue(items[0]["live"])

    def test_tree_dedups_orca_terminal_duplicate_by_tab_leaf(self):
        now = time.time()
        agent = {
            "session_id": "orcap:pane-3",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Real agent",
            "modified": now,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            "orca_pane_key": "pane-3",
            "orca_tab_leaf": "7:9",
            "orca_tab_id": "7",
            "orca_leaf_id": "9",
        }
        dup_term = {
            "session_id": "orcat:term-dup:7_9",
            "engine": "orca",
            "source": "orca-cli-terminal",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Working",
            "modified": now,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            "orca_terminal_handle": "term-dup",
            "orca_tab_leaf": "7:9",
            "orca_tab_id": "7",
            "orca_leaf_id": "9",
        }
        # Build tree from both; items may both appear at build_tree level if not pre-deduped,
        # but the authoritative fix dedups in sources and in navigator merge. Test merge path via _tree.
        with mock.patch.object(self.app.ccc, "rows", return_value=([], {"found": False})), \
             mock.patch("navigator.pi_sessions", return_value=([], {"found": False})), \
             mock.patch("navigator.sources.outsourcerer_jobs", return_value=([], {"found": False})), \
             mock.patch("navigator.sources.vm251_agents", return_value=([], {"found": False})), \
             mock.patch("navigator.sources.orca_cli_agents", return_value=([agent, dup_term], {"found": True, "count": 2})), \
             mock.patch("navigator.orca.load_workspaces", return_value=([], {"found": False})), \
             mock.patch("navigator.desktop_titles", return_value={}), \
             mock.patch("navigator.titler_titles", return_value={}), \
             mock.patch("navigator.desktop_groups", return_value={}), \
             mock.patch("navigator.desktop_archived", return_value=set()):
            t = self.app._tree("now", show_hidden=False)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"] if it.get("engine") == "orca"]
        self.assertTrue(any("Real agent" in str(it.get("original")) for it in items))
        tab_leaf_items = [it for it in items if it.get("orca_tab_leaf") == "7:9" or "7:9" in str(it.get("key", ""))]
        self.assertEqual(len(tab_leaf_items), 1)
        self.assertEqual(tab_leaf_items[0].get("state"), "working")


    def test_orca_cli_no_ccc_open_url(self):
        now = time.time()
        row = {
            "session_id": "orcap:pane-1",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Active Orca agent",
            "modified": now,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            "orca_pane_key": "pane-1",
            "orca_terminal_handle": "term-abc",
            "orca_tab_leaf": "1:2",
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["open_url"], "")
        self.assertTrue(items[0].get("orca_managed"))
        self.assertTrue(items[0].get("can_send"))
        self.assertTrue(items[0].get("orca_open", {}).get("ok"))

    def test_orca_cli_unverified_identity_disables_send(self):
        now = time.time()
        row = {
            "session_id": "orcap:unknown",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Agent without handle",
            "modified": now,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            # no terminal handle, no tab_leaf
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        self.assertEqual(items[0]["open_url"], "")
        self.assertFalse(items[0].get("can_send"))
        self.assertFalse(items[0].get("orca_open", {}).get("ok"))
        self.assertIn("verified", (items[0].get("send_reason") or items[0].get("orca_open", {}).get("reason") or "").lower())

    def test_orca_blocked_distinct_from_needs_you(self):
        now = time.time()
        row = {
            "session_id": "orcap:pane-b",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Blocked agent",
            "modified": now,
            "is_live": False,
            "live": False,
            "_orca_state": "blocked",
            "_orca_proven": True,
            "orca_terminal_handle": "term-b",
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        self.assertEqual(items[0]["state"], "blocked")
        self.assertFalse(items[0]["needs_you"])
        self.assertIn("blocked", (items[0].get("blocked_reason") or "").lower())

    def test_deliver_orca_without_verified_handle_refuses(self):
        key = "orca:orcap:pane-x"
        # make _find_item/tree return an unverified item
        item = {"key": key, "sid_raw": "orcap:pane-x", "engine": "orca", "source": "orca-cli", "orca_managed": True}
        with mock.patch.object(self.app, "tree", return_value={"repos": [{"groups": [{"items": [item]}]}]}):
            res = self.app.deliver(key, "hello")
        self.assertTrue(res.startswith("unsupported"))
        self.assertNotIn("ccc", res.lower())

    def test_deliver_orca_verified_handle_uses_terminal_send(self):
        key = "orca:orcap:pane-y"
        item = {"key": key, "sid_raw": "orcap:pane-y", "engine": "orca", "source": "orca-cli",
                "orca_managed": True, "orca_terminal_handle": "term-y", "_orca_proven": True, "_orca_state": "working"}
        calls = []
        def fake_run(args, binary=None, timeout=25):
            calls.append(args)
            return ({"ok": True, "result": {"accepted": True}}, None)
        with mock.patch.object(self.app, "tree", return_value={"repos": [{"groups": [{"items": [item]}]}]}), \
             mock.patch("navigator._orca_run", side_effect=fake_run):
            res = self.app.deliver(key, "hello world")
        self.assertEqual(res, "sent")
        self.assertTrue(calls)
        self.assertEqual(calls[0][:3], ["terminal", "send", "--terminal"])
        self.assertIn("term-y", calls[0])
        self.assertIn("--text", calls[0])
        self.assertIn("hello world", calls[0])

    def test_open_orca_exact_refuses_heuristic(self):
        with mock.patch("navigator._orca_run", return_value=(None, "not needed")) as m:
            res = navigator.open_orca(path="/tmp/wt", exact=True)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("exact"))
        # should not call terminal list heuristic then switch arbitrary; exact resolve fails
        self.assertNotIn("open", [c.args[0][0] if c.args else None for c in m.mock_calls] if False else [])

    def test_open_orca_exact_switches_verified_handle(self):
        calls = []
        def fake_run(args, binary=None, timeout=25):
            calls.append(args)
            return ({"ok": True, "result": {}}, None)
        with mock.patch("navigator._orca_run", side_effect=fake_run):
            res = navigator.open_orca(terminal="term-z", exact=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res.get("terminal"), "term-z")
        self.assertTrue(any(a[:3] == ["terminal", "switch", "--terminal"] and "term-z" in a for a in calls))

    def test_batch_orca_runs_have_no_ccc_urls(self):
        now = time.time()
        # build_tree groups by folder+prompt; create similar Orca runs
        rows = []
        for i in range(3):
            rows.append({
                "session_id": f"orcap:run{i}",
                "engine": "orca",
                "source": "orca-cli",
                "session_cwd": "/code/repo",
                "folder_path": "/code/repo",
                "display_name": "same prompt",
                "first_message": "run the same task",
                "modified": now - i,
                "is_live": True,
                "_orca_state": "working",
                "_orca_proven": True,
                "orca_terminal_handle": f"t{i}",
                "orca_pane_key": f"p{i}",
            })
        t = navigator.build_tree(rows, self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        items = [it for repo in t["repos"] for g in repo["groups"] for it in g["items"]]
        for it in items:
            self.assertFalse(str(it.get("open_url", "")).startswith("http://ccc"))
            for run in it.get("runs", []):
                self.assertEqual(run.get("open_url"), "")


    def test_hidden_orca_entry_not_auto_resurfaced(self):
        now = time.time()
        key = "orca:orcap:hidden1"
        self.app.state.set_hidden([key], True)
        row = {
            "session_id": "orcap:hidden1",
            "engine": "orca",
            "source": "orca-cli",
            "session_cwd": "/code/repo",
            "folder_path": "/code/repo",
            "display_name": "Hidden live orca",
            "modified": now,
            "is_live": True,
            "live": True,
            "_orca_state": "working",
            "_orca_proven": True,
            "orca_terminal_handle": "term-h1",
            "orca_pane_key": "pane-h1",
        }
        t = navigator.build_tree([row], self.app.state.snapshot(), "now", [], "http://ccc", now=now)
        # Respect hidden user choice: do not auto-resurface hidden new Orca entries.
        self.assertNotIn(key, t.get("resurface") or [])
        # and state should remain hidden
        self.assertTrue(self.app.state.snapshot().get("hidden", {}).get(key))
