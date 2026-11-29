# Airline (drrozen-med/airline) — temporary owner audit & plan (2026-11-08)

## Evidence (fresh, gathered 2026-11-08)

| Area | Evidence |
|---|---|
| Repo | https://github.com/drrozen-med/airline, default `main`, not archived, pushed 2026-11-06T10:08:55Z, updated 2026-11-06T10:09:01Z |
| Production | `https://airline-bridge.com/` → 200 (1.18s), `/interview` → 200, `/review` → 200 (smoke checked 2026-11-08). Last deploy context in owner log: Pages deployment 9ea031ac (main c135afa) on 2026-11-06; rollback noted as a8043d23. |
| CI (main, last 5 runs) | 2026-11-08 03:22Z run 42442459174 **success** (487d5b5). 2026-11-07 03:21Z 42333610405 **failure**: `browser-full` failed only `mic-start-perf.mjs` (77/78 passed; fast green). 2026-11-06 10:08Z 42200418103 failure (pre-merge context). 2026-11-06 03:22Z 42156157793 cancelled (contended runner, addressed by #179). 2026-11-05 21:29Z 42113088967 success. |
| Open PRs | Only #144 “Proctoring: opt-in camera snapshots every 10s for screening rounds” (https://github.com/drrozen-med/airline/pull/144), open, not draft, updated 2025-11-05 in list? (updated 2026-11-05), held by decision `airline-144-privacy` (Uri consent text) per owner/supervisor log; MERGEABLE with checks/review context. |
| Open issues | 51 open issues reviewed (`gh issue list --state open --limit 50`). Notable: #182/#181/#180 payments follow-ups (payments OFF, low urgency); #165 evidence freshness (paused/spend decision noted); #148 “[Fix] PR #134 audit blockers” still OPEN but PR #134 merged 2026-11-05 and `fix/134-audit-blockers` branch not found on remote; #153 “[Web] Production deploy…” still OPEN but production is live and smoke healthy; #146 native-chain review open; #98 e2e timing/contention flakiness already covers `mic-start-perf`/mic-check/mic-level; #156/#152/#63 growth/acquisition tracking. |
| Owner records (stale) | `~/.ccc-navigator/owners/airline/status.json` updated 2026-11-06T12:08:56+02:00, state `waiting-on-uri`, summary: “CI fix #179 merged; site live; only the extension token on CDL's Mac is left for goal 2”, needs_uri `[airline-extension-token]` (log shows Uri answered 2026-11-06: he pastes token himself; closes on his confirmation). Today plan dated 2026-11-06 lists #179 as “NOW” though #179 merged. |
| Revenue/acquisition | No direct revenue/spend actions taken (out of scope). Repo/issue evidence shows payments OFF (2026-11-06 log: production smoke reported 503 `payments_unavailable`), PostHog funnel issue #63 open, growth engine #156/#152 open. Live analytics numbers not claimed (not fetched). |

## What changed since stale owner context
- **Good:** 2026-11-08 nightly CI is green (42442459174). “Confirm tonight’s nightly” is satisfied.
- **Risk/noise:** 2026-11-07 nightly failed on `browser-full` due to `mic-start-perf.mjs` only (77/78 pass), consistent with existing #98 (timing/perf flake under contention). 2026-11-08 green confirms intermittency.
- **Stale trackers:** #148 and #153 remain open despite deployed #134 / healthy production; need human acceptance verification then close/narrow. `fix/134-audit-blockers` branch absent from remote.

## Ordered plan — furthest progress TODAY without Uri
1. **Report green CI/production truth (done).** Evidence: main nightly 2026-11-08 success; production 200s on `/`, `/interview`, `/review`. No code/deploy needed.
2. **Do not touch #144 or goal 2.** #144 held by `airline-144-privacy` (Uri consent text). Goal 2 closes only on Uri’s confirmation after he pastes the extension token on CDL’s Mac. No guessing/escalation violating guardrails.
3. **Triage stale issues (reuse existing, no new issue).** Verify and close/narrow #148 against current `main`/production if acceptance satisfied; verify and close #153 if deploy+smoke acceptance satisfied. Requires careful acceptance verification.
4. **If engineer time available without Uri, pick existing tracked work only:** stabilize #98 flakiness (`mic-start-perf`) or address #180/#181/#182 *only with* required gates (tests/checks, second-model review, rollback) while payments remain OFF — not started here. For growth, advance #63 (PostHog funnel) if scope clear; avoid #152 actions that message real people or spend money.
5. **Supervisor/.251 (not Uri):** shared-host contention previously caused CI noise; 2026-11-08 green suggests acceptable conditions. If nightly flakes recur, treat as infra/concurrency capacity.

## New GitHub issues created
**Created: 0.** Searched existing open issues/PRs first. No distinct, substantial, immediately actionable work missing that isn’t already tracked (#98, #180–#182, #165 spend-gated, #144 held, #156/#152/#63, #148/#153 triage candidates). No placeholders/duplicates.

## Key links
- Repo: https://github.com/drrozen-med/airline
- PR #144 (held): https://github.com/drrozen-med/airline/pull/144
- Issues: #148 https://github.com/drrozen-med/airline/issues/148, #153 https://github.com/drrozen-med/airline/issues/153, #98 https://github.com/drrozen-med/airline/issues/98, #180 https://github.com/drrozen-med/airline/issues/180, #181 https://github.com/drrozen-med/airline/issues/181, #182 https://github.com/drrozen-med/airline/issues/182, #165 https://github.com/drrozen-med/airline/issues/165, #63 https://github.com/drrozen-med/airline/issues/63, #152 https://github.com/drrozen-med/airline/issues/152, #156 https://github.com/drrozen-med/airline/issues/156
- CI: 2026-11-08 green https://github.com/drrozen-med/airline/actions/runs/42442459174, 2026-11-07 mic-start-perf failure https://github.com/drrozen-med/airline/actions/runs/42333610405
- Production: https://airline-bridge.com/

## Adjacent items deliberately not done
- No code changes, commits, deploys, agent launches, messages to real people, spending, data deletion, security changes, or clinical signoff.
- No `gh issue comment`/close/edits (only `gh issue create` authorized for necessary new issues; none necessary). No repo/owner-status mutations.
- Did not fetch live PostHog/ad dashboards for revenue/CAC.
- Did not close #148/#153 without full acceptance verification against current code/tests.
