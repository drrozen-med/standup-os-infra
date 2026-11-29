#!/usr/bin/env python3
"""mac-move-backup.py - put every piece of work that exists only on this Mac onto GitHub, safely, before moving to another Mac.

  python3 bin/mac-move-backup.py                 # DRY RUN (default): shows what would be pushed and what would be skipped
  python3 bin/mac-move-backup.py --apply         # push
  python3 bin/mac-move-backup.py --only vera --only boardsBridge --apply
  python3 bin/mac-move-backup.py --verify        # ask GitHub: is every local-only branch and stash really there, at the same commit?

What it does, per repo (worktrees folded into their repo; roots as in mac-move-audit.py):
  1. local branches whose commits are on no remote  -> pushed to refs/backup/mac-move-<date>/<branch>
  2. each worktree with uncommitted changes          -> a snapshot commit (parent = HEAD) of the changed files, pushed to refs/backup/mac-move-<date>/wip-<tree>
  3. each stash                                      -> pushed to refs/backup/mac-move-<date>/stash-<n>
Nothing existing is touched: no branch, working tree, index or stash is changed, and nothing is pushed to a normal branch. `refs/backup/...` is not a branch,
so it does not trigger CI (Actions fire on branch and tag pushes). Restore later with:  git fetch origin 'refs/backup/*:refs/remotes/backup/*'

Snapshot safety: files are SKIPPED (and listed) when they are over --max-mb (default 5), look like secrets (.env, keys, credentials, tokens, databases, logs, media),
live in dependency or build folders, or their text matches a secret pattern. GitHub push protection may still refuse a push: that is reported, not forced.
Repos with no `origin` cannot be pushed: they are listed so you can copy them by hand.
"""
import argparse, glob, hashlib, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path

HOME = Path.home()
STAMP = time.strftime("%Y%m%d")
MAX_FILES, MAX_MB_TOTAL = 5000, 150      # one snapshot above this is generated data, not work: report it instead of pushing it
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".nuxt", ".cache", "coverage", ".turbo", ".gradle", "Pods", "DerivedData",
             ".idea", ".pytest_cache", ".mypy_cache", "target", ".expo", ".wrangler", "out", "playwright-report", "test-results", ".parcel-cache"}
SKIP_NAME = re.compile(r"(^\.env($|\.)|\.pem$|\.key$|\.p12$|\.pfx$|\.keystore$|^id_(rsa|ed25519|ecdsa)|credentials|secret|token|\.sqlite3?$|\.db$|\.log$|"
                       r"\.(mp4|mov|mkv|avi|mp3|wav|zip|tar|tgz|gz|7z|dmg|iso|psd|onnx|safetensors|bin)$|\.DS_Store$)", re.I)
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{20,}|sk_live_[A-Za-z0-9]{10,}|phx_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abpr]-[A-Za-z0-9\-]{10,}|"
                       r"-----BEGIN [A-Z ]*PRIVATE KEY-----|AIza[0-9A-Za-z_\-]{30,}|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}|"
                       r"(api[_-]?key|secret|password|token)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-/+=]{24,}[\"'])", re.I)


def run(cmd, env=None, timeout=120, cwd=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")


def git(tree, *a, env=None, timeout=120):
    return run(["git", "-C", str(tree), *a], env=env, timeout=timeout)


def repos(roots):
    found = {}
    for root in roots:
        for depth in ("*", "*/*", "*/*/*"):
            for d in glob.glob(os.path.join(os.path.expanduser(root), depth)):
                if os.path.exists(os.path.join(d, ".git")) and "/node_modules/" not in d and "/_work/" not in d:
                    g = git(d, "rev-parse", "--git-common-dir").stdout.strip()
                    if g:
                        found.setdefault(os.path.normpath(os.path.join(d, g)), set()).add(d)
    return found


def classify(path, size_cap):
    parts = path.split("/")
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return "dependency/build folder"
    if SKIP_NAME.search(parts[-1]) or SKIP_NAME.search(path):
        return "secret-like or binary name"
    return None


def scan_text(full, size_cap):
    try:
        st = os.stat(full)
        if st.st_size > size_cap:
            return "too big"
        if st.st_size > 1_500_000:
            return None
        data = open(full, "rb").read()
        if b"\0" in data[:2048]:
            return None
        return "secret pattern in content" if SECRET_RE.search(data.decode("utf-8", "ignore")) else None
    except OSError:
        return "unreadable"


def snapshot(tree, size_cap):
    """-> (commit sha or None, included count, {reason: [paths]})"""
    out = git(tree, "status", "--porcelain=v1", "-z", "-uall", timeout=180).stdout
    entries = [e for e in out.split("\0") if e]
    skipped, add, remove = {}, [], []
    i = 0
    while i < len(entries):
        e = entries[i]
        code, path = e[:2], e[3:]
        if code[0] in "RC":
            i += 1      # the next entry is the origin path
        i += 1
        if "D" in code:
            remove.append(path)
            continue
        why = classify(path, size_cap) or scan_text(os.path.join(tree, path), size_cap)
        if why:
            skipped.setdefault(why, []).append(path)
        else:
            add.append(path)
    if not add and not remove:
        return None, 0, skipped
    total = sum(os.path.getsize(os.path.join(tree, x)) for x in add if os.path.exists(os.path.join(tree, x)))
    if len(add) > MAX_FILES or total > MAX_MB_TOTAL * 1024 * 1024:
        skipped["snapshot too large (%d files, %d MB): review and copy by hand" % (len(add), total // 1048576)] = add[:3]
        return None, 0, skipped
    idx = tempfile.mktemp(prefix="mmb-idx-")
    env = {**os.environ, "GIT_INDEX_FILE": idx, "GIT_AUTHOR_NAME": "mac-move-backup", "GIT_AUTHOR_EMAIL": "backup@localhost",
           "GIT_COMMITTER_NAME": "mac-move-backup", "GIT_COMMITTER_EMAIL": "backup@localhost"}
    try:
        git(tree, "read-tree", "HEAD", env=env)
        for k in range(0, len(add), 200):
            git(tree, "add", "-f", "--", *add[k:k + 200], env=env, timeout=300)
        for k in range(0, len(remove), 200):
            git(tree, "rm", "--cached", "-q", "--ignore-unmatch", "--", *remove[k:k + 200], env=env)
        tree_sha = git(tree, "write-tree", env=env).stdout.strip()
        head_tree = git(tree, "rev-parse", "HEAD^{tree}").stdout.strip()
        if not tree_sha or tree_sha == head_tree:
            return None, 0, skipped
        msg = (f"WIP snapshot for the Mac move ({STAMP}) of {tree}: {len(add)} file(s) changed, {sum(len(v) for v in skipped.values())} skipped "
               "(secret-like, binary, too big or dependency folders). Unreviewed work in progress.")
        c = run(["git", "-C", str(tree), "commit-tree", tree_sha, "-p", "HEAD", "-m", msg], env=env).stdout.strip()
        return c or None, len(add), skipped
    finally:
        try:
            os.remove(idx)
        except OSError:
            pass


def push(g, sha, ref, apply):
    if not apply:
        return "dry-run"
    r = run(["git", "--git-dir", g, "push", "-q", "origin", f"+{sha}:{ref}"], timeout=600)
    return "pushed" if r.returncode == 0 else "FAILED: " + (r.stderr.strip().splitlines() or ["?"])[-1][:140]


def verify(roots):
    ok, bad, unwritable = 0, [], []
    for g, trees in sorted(repos(roots).items()):
        url = run(["git", "--git-dir", g, "remote", "get-url", "origin"]).stdout.strip()
        branches = [b for b in run(["git", "--git-dir", g, "for-each-ref", "--format=%(refname:short)", "refs/heads"]).stdout.split()
                    if run(["git", "--git-dir", g, "log", "-1", "--format=%h", b, "--not", "--remotes"]).stdout.strip()]
        stashes = [l for l in run(["git", "--git-dir", g, "stash", "list"]).stdout.splitlines() if l]
        if "github.com/drrozen-med/" not in url:
            if branches or stashes:
                unwritable.append((g.replace(str(HOME), "~"), len(branches), len(stashes)))
            continue
        remote = {l.split()[1]: l.split()[0] for l in run(["git", "--git-dir", g, "ls-remote", "origin", "refs/backup/mac-move-*"], timeout=120).stdout.splitlines() if l}
        for b in branches:
            sha = run(["git", "--git-dir", g, "rev-parse", b]).stdout.strip()
            if remote.get(f"refs/backup/mac-move-{STAMP}/{b}") == sha:
                ok += 1
            else:
                bad.append((g.replace(str(HOME), "~"), b))
        if len(stashes) > len([r for r in remote if "/stash-" in r]):
            bad.append((g.replace(str(HOME), "~"), "stashes"))
    print(f"verified on GitHub: {ok} branches; NOT backed up (re-run --apply): {len(bad)}")
    for b in bad:
        print("  ", *b)
    print("no writable GitHub remote (copy by hand):")
    for u in unwritable:
        print("  ", *u)
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--max-mb", type=float, default=5)
    ap.add_argument("--roots", nargs="*", default=["~/projects", "~/orca/workspaces", "~"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if a.verify:
        sys.exit(verify(a.roots))
    cap = int(a.max_mb * 1024 * 1024)
    report = []
    for g, trees in sorted(repos(a.roots).items()):
        name = Path(g).parent.name if g.endswith("/.git") else Path(g).name
        if a.only and not any(o in g for o in a.only):
            continue
        origin_url = run(["git", "--git-dir", g, "remote", "get-url", "origin"]).stdout.strip()
        has_origin = bool(origin_url) and "github.com/drrozen-med/" in origin_url   # only our own repos: a third-party origin (403) cannot take a backup
        branches = [b for b in run(["git", "--git-dir", g, "for-each-ref", "--format=%(refname:short)", "refs/heads"]).stdout.split()
                    if run(["git", "--git-dir", g, "log", "-1", "--format=%h", b, "--not", "--remotes"]).stdout.strip()]
        stashes = [l.split(":")[0] for l in run(["git", "--git-dir", g, "stash", "list"]).stdout.splitlines() if l]
        dirty = [t for t in sorted(trees) if git(t, "status", "--porcelain").stdout.strip()]
        if not (branches or stashes or dirty):
            continue
        item = {"repo": g.replace(str(HOME), "~"), "origin": has_origin, "branches": {}, "wip": {}, "stashes": {}}
        base = f"refs/backup/mac-move-{STAMP}"
        if has_origin:
            for b in branches:
                sha = run(["git", "--git-dir", g, "rev-parse", b]).stdout.strip()
                item["branches"][b] = push(g, sha, f"{base}/{b}", a.apply)
            for s in stashes:
                sha = run(["git", "--git-dir", g, "rev-parse", s]).stdout.strip()
                item["stashes"][s] = push(g, sha, f"{base}/{s.replace('@{', '-').replace('}', '')}", a.apply)
        for t in dirty:
            sha, n, skipped = snapshot(t, cap)
            tid = re.sub(r"[^A-Za-z0-9_.-]", "-", Path(t).name) + "-" + hashlib.sha1(t.encode()).hexdigest()[:6]
            res = ("no pushable changes" if not sha else (push(g, sha, f"{base}/wip-{tid}", a.apply) if has_origin else "NO ORIGIN: copy by hand"))
            item["wip"][t.replace(str(HOME), "~")] = {"files": n, "result": res, "skipped": {k: len(v) for k, v in skipped.items()},
                                                      "skipped_examples": {k: v[:3] for k, v in skipped.items()}}
        report.append(item)
    if a.json:
        print(json.dumps(report, indent=1))
        return
    print(("APPLIED" if a.apply else "DRY RUN"), f"- {len(report)} repos\n")
    for r in report:
        print(f"== {r['repo']}{'' if r['origin'] else '   (NO origin remote)'}")
        if r["branches"]:
            ok = sum(1 for v in r["branches"].values() if v in ("pushed", "dry-run"))
            print(f"   branches with local-only commits: {len(r['branches'])} ({ok} {'pushed' if a.apply else 'would push'}); failures: "
                  + (", ".join(f"{k}: {v}" for k, v in r["branches"].items() if v.startswith('FAILED'))[:200] or "none"))
        for t, w in r["wip"].items():
            sk = ", ".join(f"{n} {why}" for why, n in w["skipped"].items())
            print(f"   uncommitted in {t}: {w['files']} file(s) -> {w['result']}" + (f"; skipped: {sk}" if sk else ""))
        if r["stashes"]:
            print(f"   stashes: {len(r['stashes'])} ({', '.join(set(r['stashes'].values()))})")


if __name__ == "__main__":
    main()
