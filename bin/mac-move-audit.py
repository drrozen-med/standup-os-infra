#!/usr/bin/env python3
"""mac-move-audit.py - before moving to another Mac: what exists ONLY on this one?

  python3 bin/mac-move-audit.py            # repos with uncommitted work or commits that are on no remote, plus machine-local state
  python3 bin/mac-move-audit.py --json
  python3 bin/mac-move-audit.py --roots ~/projects ~/orca/workspaces ~

Read-only. A repo is REPORTED when it has uncommitted changes (tracked or untracked, ignored files excluded), local branches whose commits
are on no remote, or stashes. Worktrees of one repo are folded into it. Then it lists the local-only state folders and launchd jobs that git
does not carry (ledger, fleet registry, Pi sessions, tokens' login state) with their sizes. Nothing here copies or pushes anything.
"""
import argparse, glob, json, os, subprocess
from pathlib import Path

HOME = Path.home()
STATE_PATHS = [".ads-ledger", ".ccc-navigator", ".free-models", ".pi/agent", ".config/opencode", ".local/share/opencode", ".factory", ".claude/projects",
               ".claude/skills", ".claude/command-center", ".codex", ".hermes", ".wrangler", "Library/Preferences/.wrangler", ".doppler", ".config/gh", ".outsourcerer"]


def git(g, *args, timeout=40):
    try:
        return subprocess.run(["git", "--git-dir", g, *args], capture_output=True, text=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ""


def repos(roots):
    found = {}
    for root in roots:
        root = os.path.expanduser(root)
        for depth in ("*", "*/*", "*/*/*"):
            for d in glob.glob(os.path.join(root, depth)):
                if os.path.isdir(d) and os.path.exists(os.path.join(d, ".git")) and "/node_modules/" not in d and "/_work/" not in d:
                    try:
                        g = subprocess.run(["git", "-C", d, "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=10).stdout.strip()
                    except subprocess.TimeoutExpired:
                        continue
                    g = os.path.normpath(os.path.join(d, g))
                    found.setdefault(g, []).append(d)
    return found


def inspect(g, trees):
    unpushed = [l for l in git(g, "log", "--branches", "--not", "--remotes", "--format=%h %cI %s").splitlines() if l][:200]
    branches = sorted({b for b in git(g, "for-each-ref", "--format=%(refname:short)", "refs/heads").split() if git(g, "log", "-1", "--format=%h", b, "--not", "--remotes")})
    dirty = {}
    for t in trees:
        try:
            out = subprocess.run(["git", "-C", t, "status", "--porcelain"], capture_output=True, text=True, timeout=40).stdout.splitlines()
        except subprocess.TimeoutExpired:
            out = ["?? (timeout)"]
        if out:
            dirty[t] = {"tracked": sum(1 for l in out if not l.startswith("??")), "untracked": sum(1 for l in out if l.startswith("??"))}
    stashes = len([l for l in git(g, "stash", "list").splitlines() if l])
    return {"repo": g, "trees": trees, "dirty": dirty, "branches_with_local_only_commits": branches, "local_only_commits": len(unpushed), "stashes": stashes,
            "latest_local_only": unpushed[:3]}


def size(p):
    try:
        out = subprocess.run(["du", "-sk", str(p)], capture_output=True, text=True, timeout=60).stdout.split()
        return int(out[0]) // 1024 if out else 0
    except Exception:
        return -1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--roots", nargs="*", default=["~/projects", "~/orca/workspaces", "~"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    reports = []
    for g, trees in sorted(repos(a.roots).items()):
        r = inspect(g, sorted(set(trees)))
        if r["dirty"] or r["local_only_commits"] or r["stashes"]:
            reports.append(r)
    state = [{"path": f"~/{p}", "mb": size(HOME / p)} for p in STATE_PATHS if (HOME / p).exists()]
    launchd = sorted(os.path.basename(p) for p in glob.glob(str(HOME / "Library/LaunchAgents/com.standup-os.*.plist")))
    if a.json:
        print(json.dumps({"repos": reports, "state": state, "launchd": launchd}, indent=1))
        return
    print(f"{len(reports)} repos have work that exists only on this Mac\\n")
    for r in reports:
        d = sum(v["tracked"] + v["untracked"] for v in r["dirty"].values())
        print(f"- {r['repo'].replace(str(HOME), '~')}: {d} uncommitted file(s) in {len(r['dirty'])} tree(s), {r['local_only_commits']} commit(s) on no remote "
              f"({', '.join(r['branches_with_local_only_commits'][:4]) or '-'}), {r['stashes']} stash(es)")
    print("\\nLocal-only state (git does not carry it):")
    for s in state:
        print(f"  {s['path']:<34} {s['mb']:>6} MB")
    print("\\nlaunchd jobs:", ", ".join(launchd) or "none")


if __name__ == "__main__":
    main()
