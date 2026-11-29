# Moving the acquisition team to another Mac

Written 2026-11-29. Read the handoff issue first (shared-marketing, "HANDOFF: moving the ads/acquisition team to another Mac"); this file is the procedure.

## What the team is
- **Co-pilot** (Claude Code) manages the **Boss**. **Boss** = specialised Pi on the free model `opencode-go/iceman-contributor-free`, with a heartbeat every 30 minutes (`scripts/ads-boss-tick.sh` in shared-marketing). The Boss runs the **owners** (opencode on Iceman, fallback Pi on `opencode-go/beam-free`): `nbi`, `nch-ui`, `wayfare` (small fleet; cdl, clinic, aba, airline, vera, nbprep are parked).
- **Ledger** (`adsledger`, SQLite) is the record of everything. **Gates** G1-G8 and the **funnel factory** checklists (`docs/playbooks/funnel-factory/`, `scripts/funnel-check.py`) say when a campaign may relaunch. **Free models only** (Uri's rule): the register and API are in `registry/` of this repo, deployed as a Cloudflare Worker.
- **Navigator** (`ccc-navigator/`, port 8095) is the control room with the red alert bar.

## What git carries and what it does not
Git (GitHub): the code, skills, playbooks, the ledger export (`docs/gtm/google-ads/ledger/ledger.jsonl`, refreshed by the Boss), and all merged PRs.
NOT in git, copy it or recreate it (sizes measured on the old Mac with `python3 bin/mac-move-audit.py`):

| Path on the old Mac | What | Action |
|---|---|---|
| `~/.ads-ledger/` (1.4 GB) | `ledger.db` (the live ledger), `engine.json`, `fleet.json`, `jobs/*.txt` (each owner's standing job), `active_lanes`, `parked_lanes`, `boss_handle`, `keepalive/` | copy the folder; `fleet.json` and `boss_handle` are stale on a new Mac (terminal ids change), delete them |
| `~/.pi/agent/` (1.0 GB) | Pi sessions (the Boss's memory is `sessions/ads-boss-session.jsonl`), `models.json`, `settings` | copy; re-run `pi auth` for providers |
| `~/.config/opencode/`, `~/.local/share/opencode/` (4.7 GB, mostly history) | opencode config (default model Iceman) and auth | copy config; re-auth OpenCode Go |
| `~/.ccc-navigator/` (11 GB) | Navigator state, owner folders, morning reports, backups | copy `state.json`, `owners/`, `supervisor/`; the rest is history |
| `~/.claude/` (skills, projects memory) | Claude Code skills and per-project memory | copy `~/.claude/skills` and `~/.claude/projects/*/memory` |
| `~/Library/LaunchAgents/com.standup-os.*.plist` | 19 launchd jobs (boss tick, keepalive, model-watch, navigator, tunnel, runner watchdogs, ...) | copy, then fix the user name and paths inside, `launchctl bootstrap` |
| `~/Library/Preferences/.wrangler`, `~/.doppler`, `~/.config/gh` | login state for Cloudflare, Doppler, GitHub | do NOT copy: log in again (below) |

## Logins to redo on the new Mac (Uri's hands)
1. `doppler login` (projects `shared-marketing/prd`, `boardsbridge/prd`): every API key lives there, including `FREE_MODELS_API_URL`, `FREE_MODELS_API_TOKEN`, `FREE_MODELS_ADMIN_TOKEN`.
2. `gh auth login`; `npx wrangler login` (accounts: nursebridge.app `b67b6e85d10e8b53cc4708f95b44efb7`, concise-med `c753d45ede6f263eca33a81f33364da9`).
3. `pi auth` and the opencode provider keys; Orca; Chrome profile `dr.rozen@nursebridge.app` (Profile 9) with the iCloud passkey.
4. **Google OAuth is revoked** (Ads API and Search Console return `invalid_grant`): one passkey login in real Chrome with the Mac unlocked, then `docs/playbooks/google-ads-launch/scripts/oauth_catch.py` and `scripts/gsc-oauth-catch.py` write the new tokens to Doppler. This is the single blocker for relaunch gates G2-G4 and G6.

## Before leaving the old Mac
1. `python3 bin/mac-move-audit.py` lists every repo with uncommitted files or commits on no remote (30 repos at the time of writing, some very large: vera, shlav-bet-family, boardsBridge). Push or PR the ones that matter; the audit is read-only.
2. The shared `standup-os` checkout holds other agents' uncommitted Navigator and CI work: it was snapshotted to the branch `wip/standup-os-mac-move-20261129` (unreviewed). Triage it into proper PRs on the new Mac.
3. `adsledger export` then commit/push the ledger export; copy `~/.ads-ledger` as above.

## Restore on the new Mac (in order)
1. Install: Homebrew python 3.13+, node 22 (nvm), `pi`, `opencode`, Orca, `doppler`, `gh`, `wrangler`, PyYAML (`pip install pyyaml`).
2. Clone `drrozen-med/shared-marketing`, `drrozen-med/standup-os-infra` and the product repos; recreate `~/orca/workspaces/shared-marketing/Google_ads` as a symlink to the shared-marketing `wt/Google_ads` checkout (the Boss and owners use that path).
3. Copy the state folders above; delete `~/.ads-ledger/fleet.json` and `boss_handle`. **Scripts and launchd plists contain `/Users/urirozen_m4/...`:** if the new user name differs, search and replace it.
4. `adsledger board` must print the lanes. `cat ~/.ads-ledger/engine.json`: boss `pi`, nbi/nch-ui/wayfare `oc` (free only; the scripts force this).
5. `registry/install-launchd.sh` (probe + publish every 6 h). Check the API: `curl -H "Authorization: Bearer $FREE_MODELS_API_TOKEN" "$FREE_MODELS_API_URL/v1/free-models/next?harness=pi"`.
6. Install the other launchd jobs, then start the boss once: `bash scripts/ads-boss-tick.sh`; it creates the Pi boss and the heartbeat re-prompts it. Launch the owners with `scripts/ads-launch-owner.sh <lane> "$(cat ~/.ads-ledger/jobs/<lane>.txt)"`; the keepalive respawns missing active lanes.
7. Verify: `python3 scripts/funnel-check.py validate` and `status nbi`; `scripts/relaunch-gates.py nbi` (G2-G4, G6 stay UNKNOWN until the Google login is redone).

## Gotchas learned the hard way
- A heavily loaded Mac (other sessions, the iOS Simulator) makes every automatic check time out and speed gates read UNKNOWN: close what you can.
- Orca restarts close terminals and drop pane markers: the boss heartbeat finds the boss by the handle in `~/.ads-ledger/boss_handle`, not by a marker.
- Free models rate-limit: use the registry API's `next` and `report` calls for fallback instead of hard-coding a chain.
- UNKNOWN is never PASS. No spend, enable or price change without Uri's exact words.
