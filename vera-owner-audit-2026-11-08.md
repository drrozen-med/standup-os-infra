# Vera temporary owner audit — 2026-11-08 (morning routine)
Repo: https://github.com/drrozen-med/vera (default branch `main`)  
Audit time basis: fresh GitHub evidence gathered 2026-11-08.

OSRC::PROGRESS#315e87bc 1/4 Audited fresh repo, issue, PR, and CI evidence  
OSRC::PROGRESS#315e87bc 2/4 Assessed PR stack, main CI, and Uri blockers  
OSRC::PROGRESS#315e87bc 3/4 Searched for duplicates and created actionable GitHub issues  
OSRC::PROGRESS#315e87bc 4/4 Wrote report

## Evidence (fresh)
- Repo state: https://github.com/drrozen-med/vera, pushed `2026-11-06T16:35:52Z`, main head `968c056cd42a11b7f53ea0db66ab602e1de6d08f` ("feat(family-sync): owned family-sync, invites and deletion API on Neo…").
- Open issues (50 fetched, open): includes epic #534 https://github.com/drrozen-med/vera/issues/534, auth/native blockers #525/#469/#486/#488/#489/#490/#491/#492/#493/#512, build fragility #530, and older Vera Tools/product items (#351–381, #385, #387, #396, #400, #417, #419, #521 etc.). No open issue found for #539 Glow/s118 contract blockers or for the current main spine e2e failure.
- Open PRs (all MERGEABLE, CI green on PR heads):
  - #537 https://github.com/drrozen-med/vera/pull/537 — `feat(identity): children and events local-only in identity mode (no Supabase)`, head `59db5d9`, updated 2026-11-06. Checks: web/services/identity/e2e SUCCESS.
  - #538 https://github.com/drrozen-med/vera/pull/538 — `feat(auth): Google and Apple sign-in only, remove email/password (identity mode and s117)`, head `bfcbd7e`, updated 2026-11-06. Checks: web/services/identity/e2e SUCCESS.
  - #539 https://github.com/drrozen-med/vera/pull/539 — `feat(identity): family sync, invites, deletion and Glow import on our own s118 service`, head `5e4916a`, updated 2026-11-06. Checks: web/services/identity/e2e SUCCESS. No formal GitHub reviews recorded.
- Main CI on 968c056: run https://github.com/drrozen-med/vera/actions/runs/42253818488 — **failure**. `web`, `services`, `identity` SUCCESS; `e2e` FAILED (job https://github.com/drrozen-med/vera/actions/runs/42253818488/job/128015542057) at `npm run test:e2e:spine`.
  - Failing test: `[iphone] › e2e/spine/tracking.spec.ts:8:3 › tracking: log a sleep, a feed, a diaper › sleep start + stop, feed, diaper survive a hard reload (local-first)`
  - Retry 1: timed out waiting for `getByRole('heading', { name: /Spine Baby/i }).first()` after reload (`e2e/spine/tracking.spec.ts:62`).
  - Retry 2: timed out waiting for `getByText(/Today · 1 wet/i).first()` on `/track` (`e2e/spine/tracking.spec.ts:66`).
  - Summary: 1 failed, 2 skipped, 29 passed (5.8m). This blocks the "Main CI green" goal.
- #539 risk (owner context, not evidenced as fixed in PR): owner log recorded Opus review blockers — Glow/Huckleberry import rejected 9/9 by real s118 (canonical event data key order mismatch; tests mock server), pulled rows never matched (`source` rewritten to `little_guide`), re-import shown as failure (`updated` not counted), partial failures hidden, deletion retry misleading after lost response (s117 delete not idempotent), product call that import should not require sharing. Despite green CI, merging #539 without resolving these is risky.
- Uri blockers / decisions still real (from provided context, consistent with missing public setup): B1 DNS for `api.veras.life` (and later `veras.life`/`www` cutover), B2 Google OAuth clients/redirects, B3 Apple Sign in with Apple / App Store Connect / key, B4 hosting deploy key later, CI capacity (`vera-ci-capacity`), hosting decision (own nginx default vs Cloudflare Pages, default applies 2026-11-08). I did not independently verify external consoles/DNS beyond GitHub evidence.
- User acquisition / revenue: **no fresh Vera acquisition or revenue metrics were available from GitHub/CI evidence in this audit**. I am not claiming prior data is current.

## Existing relevant items (reuse, not duplicated)
- #534 [EPIC] Remove every Supabase and Lovable dependency — https://github.com/drrozen-med/vera/issues/534
- #537 local children/events identity mode — https://github.com/drrozen-med/vera/pull/537
- #538 Google+Apple only auth — https://github.com/drrozen-med/vera/pull/538
- #539 family-sync client — https://github.com/drrozen-med/vera/pull/539
- #530 build fragility (chunk cycles) — https://github.com/drrozen-med/vera/issues/530 (different from main spine e2e failure)
- #525 / #469 / #488 / #486 / #491 / #492 / #490 / #489 / #493 — native/auth/store launch blockers (overlap with Uri-blocked setup)
- #521 password reset — https://github.com/drrozen-med/vera/issues/521 — **potentially obsolete/conflicting** with #538's no-email/password direction; flagged, not modified.

## New issues created
1. **#540 — Fix #539 s118 family-sync client blockers before merge (Glow import contract, pull match, deletion retry)**  
   https://github.com/drrozen-med/vera/issues/540  
   Immediately actionable: fix canonical serialization/matching/updated counting/partial failures/import-sharing gating/deletion retry UX in #539; add contract tests. No spend, no real-user messages, no deploy, no clinical signoff.

2. **#541 — Restore main CI green: stabilize spine e2e tracking reload/persistence on main (968c056)**  
   https://github.com/drrozen-med/vera/issues/541  
   Immediately actionable: analyze Playwright artifacts from run 42253818488, reproduce iPhone spine tracking reload case, fix race/flaky wait or underlying hydration/state issue. Runner capacity may delay CI confirmation, but fix work is independent.

## Concrete ordered plan for furthest progress TODAY without Uri
1. **Do not merge #539 yet.** Address #540 first (real s118 contract blockers). Merging green CI alone risks broken identity-mode import/deletion against real s118.
2. **Resolve #540 on #539's branch (or linked follow-up PR):** canonical Glow/Huckleberry event form, pull/source matching, `updated`/partial-failure reporting, local import without sharing requirement, idempotent/lost-response-safe deletion UX. Add contract tests that do not hide server shape/order mismatches.
3. **Restore main CI green (#541):** fetch trace/screenshots for run 42253818488, reproduce `e2e/spine/tracking.spec.ts` iPhone reload/persistence locally, fix the "Spine Baby"/"Today · 1 wet" post-reload race with minimal safe change, rerun spine tests.
4. **Re-review merge order for #537/#538/#539 against #534 after #540/#541:** all three PRs are currently green and mergeable; merge only with evidence that each has tests/checks passing, second-model review recorded (GitHub shows no formal reviews now), and rollback readiness. `session_move`/deploy/cutover steps still require Uri blockers (DNS, Google, Apple, hosting/cert/public deploy).
5. **Prepare cutover artifacts that do not require Uri secrets:** rehearse runbooks/checklists, verify local/host-only service assumptions in docs, and map exact post-unblock commands for B1–B3/B4 — but do not flip DNS, create console credentials, deploy public certs, unpublish Lovable, or pause Supabase.
6. **Triage stale/conflicting issue text later:** #521 (password reset) conflicts with Google+Apple-only direction in #538/#534; handle as backlog hygiene, not an urgent today action.

## Deliberately not done
- No code changes, commits, deploys, agent launches, or Claude reviews.
- No PR merges (especially #539 has unresolved contract blockers per owner evidence).
- No DNS/cert/console/store actions, no secret handling, no Lovable/Supabase shutdown.
- No messages to real people, no spending money, no data deletion, no security changes, no clinical signoff.
- Did not create issues for Uri-only blockers or vague placeholders; only 2 substantial, independently actionable issues created.

## Open items / flags
- #539 is CI-green but not safe to treat as merge-ready until #540 is resolved.
- Main CI is red (spine e2e); #541 tracks the fix.
- GitHub shows no formal reviews on #537/#538/#539; standing authority requires a second AI model review before live/merge claims under that policy.
- User acquisition/revenue evidence for Vera not available from audited sources.
- #521 appears stale relative to the no-email/password decision.
