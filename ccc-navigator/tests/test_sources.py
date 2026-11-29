import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sources


class OutsourcererTests(unittest.TestCase):
    def setUp(self):
        sources._outsourcerer_cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs_dir = Path(self.tmp.name) / "jobs"

    def tearDown(self):
        self.tmp.cleanup()

    def test_job_folder_parsing_missing_files(self):
        job_dir = self.jobs_dir / "job1"
        job_dir.mkdir(parents=True)
        (job_dir / "status").write_text("running\n")
        (job_dir / "meta.json").write_text(json.dumps({"id": "job1", "provider": "openai", "model": "gpt-4", "cwd": "/code/foo", "verb": "test"}))
        rows, meta = sources.outsourcerer_jobs(str(self.jobs_dir))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["session_id"], "job1")
        self.assertEqual(rows[0]["engine"], "outsourcerer")
        self.assertEqual(rows[0]["job_status"], "running")
        self.assertTrue(rows[0]["is_live"])
        self.assertEqual(rows[0]["last_text"], "")

    def test_max_age_filter(self):
        job_dir = self.jobs_dir / "job2"
        job_dir.mkdir(parents=True)
        status = job_dir / "status"
        status.write_text("done\n")
        old = time.time() - 10 * 86400
        os.utime(status, (old, old))
        rows, meta = sources.outsourcerer_jobs(str(self.jobs_dir), max_age_days=7)
        self.assertEqual(len(rows), 0)

    def test_live_flags_and_prompt(self):
        job_dir = self.jobs_dir / "job3"
        job_dir.mkdir(parents=True)
        (job_dir / "status").write_text("launching\n")
        (job_dir / "meta.json").write_text(json.dumps({"id": "job3", "provider": "anthropic", "model": "claude", "cwd": "/tmp", "prompt": "hello world " * 10}))
        (job_dir / "last.txt").write_text("x" * 500)
        rows, _ = sources.outsourcerer_jobs(str(self.jobs_dir))
        self.assertTrue(rows[0]["is_live"])
        self.assertEqual(rows[0]["last_text"], "x" * 400)
        self.assertIn("hello world", rows[0]["display_name"])


class VM251Tests(unittest.TestCase):
    def setUp(self):
        sources._vm251_cache = {"at": 0.0, "val": ([], {"found": False})}
        os.environ.pop("CCC_NAV_VM251", None)

    def tearDown(self):
        os.environ.pop("CCC_NAV_VM251", None)

    @mock.patch("subprocess.run")
    def test_vm251_parsing(self, mock_run):
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = json.dumps({
            "generated_at": time.time(),
            "host": "251",
            "containers": [{"name": "app1", "state": "RUNNING", "agents": [{"pid": 1234, "cmd": "claude -p test"}]}]
        }).encode()
        rows, meta = sources.vm251_agents(host="187.124.181.251", ttl=180)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["session_id"].startswith("251:"))
        self.assertEqual(rows[0]["engine"], "vm251")
        self.assertTrue(rows[0]["is_live"])

    def test_disabled_env_var(self):
        os.environ["CCC_NAV_VM251"] = "0"
        rows, meta = sources.vm251_agents()
        self.assertEqual(rows, [])
        self.assertTrue(meta.get("disabled"))

    @mock.patch("subprocess.run")
    def test_ssh_failure_returns_cached_or_empty_without_raising(self, mock_run):
        mock_run.side_effect = Exception("ssh failed")
        rows, meta = sources.vm251_agents(host="187.124.181.251", ttl=0.001)  # will trigger refresh
        time.sleep(0.1)
        # Should not raise; returns cached/empty
        self.assertIsInstance(rows, list)
        self.assertIsInstance(meta, dict)


class OrcaCLITests(unittest.TestCase):
    def setUp(self):
        sources._orca_cli_cache = {"at": 0.0, "val": ([], {"found": False})}
        sources._orca_cli_refreshing = False
        os.environ.pop("CCC_NAV_ORCA_CLI", None)

    def tearDown(self):
        os.environ.pop("CCC_NAV_ORCA_CLI", None)

    @mock.patch("subprocess.run")
    def test_orca_cli_agents_from_worktree_ps(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {
                        "worktrees": [{
                            "path": "/tmp/repo/wt1",
                            "repo": "repo",
                            "branch": "refs/heads/main",
                            "agents": [{
                                "paneKey": "pane-123",
                                "agentType": "claude",
                                "conversationName": "Fix bug",
                                "prompt": "Fix bug in code",
                                "state": "working",
                                "updatedAt": int(time.time() * 1000)
                            }]
                        }]
                    }
                }).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({"ok": True, "result": {"terminals": []}}).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertTrue(len(rows) >= 1)
        self.assertEqual(rows[0]["engine"], "orca")
        self.assertTrue(rows[0]["is_live"])
        self.assertEqual(rows[0]["_orca_state"], "working")
        self.assertTrue(rows[0].get("_orca_proven"))

    @mock.patch("subprocess.run")
    def test_orca_cli_idle_terminal_not_shown_as_working(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({"ok": True, "result": {"worktrees": []}}).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"terminals": [{
                        "handle": "term-1",
                        "worktreePath": "/tmp/repo",
                        "title": "Devin ready",
                        "connected": True,
                        "lastOutputAt": int(time.time() * 1000)
                    }]}
                }).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        # Idle terminals should be skipped
        self.assertEqual(len(rows), 0)

    @mock.patch("subprocess.run")
    def test_orca_connected_terminal_not_inferred_as_working(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({"ok": True, "result": {"worktrees": []}}).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"terminals": [{
                        "handle": "term-2",
                        "worktreePath": "/tmp/repo",
                        "title": "Shell",
                        "connected": True,
                        "lastOutputAt": int(time.time() * 1000),
                        "tabId": 7,
                        "leafId": 9,
                    }]}
                }).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertEqual(rows, [])

    @mock.patch("subprocess.run")
    def test_orca_done_agent_not_shown_as_noise(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"worktrees": [{
                        "path": "/tmp/repo/wt1",
                        "agents": [{
                            "paneKey": "pane-done",
                            "agentType": "claude",
                            "conversationName": "Finished task",
                            "state": "done",
                            "updatedAt": int(time.time() * 1000),
                        }]
                    }]}
                }).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({"ok": True, "result": {"terminals": []}}).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertEqual(rows, [])

    @mock.patch("subprocess.run")
    def test_orca_unknown_agent_not_inferred_as_working(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"worktrees": [{
                        "path": "/tmp/repo/wt1",
                        "agents": [{
                            "paneKey": "pane-unk",
                            "agentType": "claude",
                            "conversationName": "Mystery",
                            "state": "mystery_state",
                        }]
                    }]}
                }).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({"ok": True, "result": {"terminals": []}}).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertEqual(rows, [])

    @mock.patch("subprocess.run")
    def test_orca_terminal_deduped_against_agent_by_tab_leaf(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"worktrees": [{
                        "path": "/tmp/repo/wt1",
                        "agents": [{
                            "paneKey": "pane-123",
                            "agentType": "claude",
                            "conversationName": "Real agent",
                            "state": "working",
                            "tabId": 7,
                            "leafId": 9,
                            "updatedAt": int(time.time() * 1000),
                        }]
                    }]}
                }).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"terminals": [{
                        "handle": "term-dup",
                        "worktreePath": "/tmp/repo/wt1",
                        "title": "",
                        "state": "running",
                        "tabId": 7,
                        "leafId": 9,
                        "lastOutputAt": int(time.time() * 1000),
                    }]}
                }).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "orca-cli")
        self.assertEqual(rows[0]["display_name"], "Real agent")
        self.assertEqual(rows[0]["orca_tab_leaf"], "7:9")

    @mock.patch("subprocess.run")
    def test_orca_waiting_agent_is_proven_waiting(self, mock_run):
        def side_effect(args, **kwargs):
            mock = unittest.mock.Mock()
            mock.returncode = 0
            if args[:3] == ["orca", "worktree", "ps"]:
                mock.stdout = json.dumps({
                    "ok": True,
                    "result": {"worktrees": [{
                        "path": "/tmp/repo/wt1",
                        "agents": [{
                            "paneKey": "pane-wait",
                            "agentType": "claude",
                            "conversationName": "Needs input",
                            "state": "waiting",
                        }]
                    }]}
                }).encode()
            elif args[:3] == ["orca", "terminal", "list"]:
                mock.stdout = json.dumps({"ok": True, "result": {"terminals": []}}).encode()
            else:
                mock.stdout = b"{}"
            return mock
        mock_run.side_effect = side_effect
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.2)
        rows, meta = sources.orca_cli_agents(ttl=1000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["_orca_state"], "waiting")
        self.assertTrue(rows[0]["is_live"])

    @mock.patch("subprocess.run")
    def test_orca_cli_failure_fallback_graceful(self, mock_run):
        mock_run.side_effect = Exception("orca not found")
        rows, meta = sources.orca_cli_agents(ttl=0.001)
        time.sleep(0.1)
        self.assertIsInstance(rows, list)
        self.assertIsInstance(meta, dict)

    def test_orca_cli_disabled(self):
        os.environ["CCC_NAV_ORCA_CLI"] = "0"
        rows, meta = sources.orca_cli_agents()
        self.assertEqual(rows, [])
        self.assertTrue(meta.get("disabled"))


if __name__ == "__main__":
    unittest.main()
