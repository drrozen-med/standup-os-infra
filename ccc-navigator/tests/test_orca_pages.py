import json
import os
import sqlite3
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import navigator
import orca


def _session_doc():
    return {
        "browserTabsByWorktree": {
            "repo-1::/tmp/proj": [
                {"id": "tab-1", "url": "https://tab.example/", "title": "Tab one",
                 "faviconUrl": "https://tab.example/f.ico", "createdAt": 111},
            ],
            "repo-1::/tmp/proj-wt": [
                {"id": "tab-2", "url": "https://two.example/", "title": "Two", "createdAt": 222},
                {"id": "tab-3", "url": "", "title": "no url — dropped"},
            ],
        },
        "browserPagesByWorkspace": {
            "tab-1": [
                {"id": "page-1", "url": "https://a.example/x", "title": "A",
                 "faviconUrl": "https://a.example/f.ico", "createdAt": 100},
                {"id": "page-2", "url": "https://b.example/y", "title": "B", "createdAt": 200},
            ],
        },
    }


def test_parse_pages_multi_page_tab_and_fallback():
    pages = orca.parse_pages({"workspaceSession": _session_doc()})
    by_id = {p["id"]: p for p in pages}
    # a tab with two pages contributes both, not the tab itself
    assert set(by_id) == {"page-1", "page-2", "tab-2"}
    assert by_id["page-1"]["url"] == "https://a.example/x"
    assert by_id["page-1"]["worktree_id"] == "repo-1::/tmp/proj"
    assert by_id["page-1"]["path"] == "/tmp/proj"
    assert by_id["tab-2"]["path"] == "/tmp/proj-wt"
    # a tab without stored pages falls back to its own url/title
    assert by_id["tab-2"]["title"] == "Two"
    # rows without a url never appear
    assert all(p["url"] for p in pages)


def test_parse_pages_string_payload_and_empty():
    pages = orca.parse_pages({"workspaceSession": json.dumps(_session_doc())})
    assert len(pages) == 3
    assert orca.parse_pages({}) == []
    assert orca.parse_pages({"workspaceSession": "not json"}) == []


def _make_orca_dir(d: Path, session):
    (d / "profiles" / "local-default").mkdir(parents=True)
    (d / "orca-profile-index.json").write_text(json.dumps({"activeProfileId": "local-default"}))
    db = d / "profiles" / "local-default" / "profile-state.db"
    con = sqlite3.connect(str(db))
    con.execute("create table profile_state_documents (domain text primary key, payload text)")
    docs = {
        "repos": [{"id": "repo-1", "path": "/tmp/proj", "displayName": "Proj"}],
        "worktreeMeta": {"repo-1::/tmp/proj": {"displayName": "Main"},
                          "repo-1::/tmp/proj-wt": {"displayName": "Fix"}},
        "folderWorkspaces": [],
        "workspaceSession": session,
    }
    for dom, payload in docs.items():
        con.execute("insert into profile_state_documents values (?, ?)", (dom, json.dumps(payload)))
    con.commit()
    con.close()
    return db


def _reset_pages_cache():
    orca._pages_cache.update({"at": 0.0, "sig": None, "val": ([], {"found": False})})


def test_load_pages_reads_db_copy_and_caches():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        _make_orca_dir(d, _session_doc())
        _reset_pages_cache()
        pages, meta = orca.load_pages(str(d))
        assert meta["found"] and meta["count"] == 3 and not meta.get("error")
        assert {p["id"] for p in pages} == {"page-1", "page-2", "tab-2"}
        # second call inside the reload window is served from cache
        pages2, meta2 = orca.load_pages(str(d))
        assert pages2 == pages and meta2 == meta


def test_load_pages_missing_dir():
    with tempfile.TemporaryDirectory() as t:
        _reset_pages_cache()
        pages, meta = orca.load_pages(str(Path(t) / "nope"))
        assert pages == [] and meta["found"] is False


def test_orca_pages_view_groups_by_project_and_workspace():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        _make_orca_dir(d, _session_doc())
        _reset_pages_cache()
        orca._cache.update({"at": 0.0, "sig": None, "val": ([], {"found": False})})
        args = types.SimpleNamespace(orca_dir=str(d))
        app = types.SimpleNamespace(args=args, state=types.SimpleNamespace(
            snapshot=lambda: {"repo_names": {"/tmp/proj": "My Project"}}))
        out = navigator.orca_pages_view(app)
        assert out["ok"] and out["found"] and out["count"] == 3
        assert [g["project"] for g in out["groups"]] == ["My Project", "My Project"]
        main = next(g for g in out["groups"] if g["workspace"] == "Main")
        wt = next(g for g in out["groups"] if g["workspace"] == "Fix")
        assert {p["id"] for p in main["pages"]} == {"page-1", "page-2"}
        assert {p["id"] for p in wt["pages"]} == {"tab-2"}
        assert main["path"] == "/tmp/proj"


def test_orca_pages_view_unmatched_workspace_falls_back_to_path():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        doc = _session_doc()
        doc["browserTabsByWorktree"]["repo-9::/tmp/unknown"] = [
            {"id": "tab-x", "url": "https://x.example/", "title": "X"}]
        _make_orca_dir(d, doc)
        _reset_pages_cache()
        orca._cache.update({"at": 0.0, "sig": None, "val": ([], {"found": False})})
        args = types.SimpleNamespace(orca_dir=str(d))
        app = types.SimpleNamespace(args=args, state=types.SimpleNamespace(snapshot=lambda: {}))
        out = navigator.orca_pages_view(app)
        g = next(g for g in out["groups"] if g["path"] == "/tmp/unknown")
        assert g["project"] == "unknown" and g["workspace"] == ""
        assert g["pages"][0]["id"] == "tab-x"
