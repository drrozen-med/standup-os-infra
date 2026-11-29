# Temporary Project Owner Audit — run-residency (2026-11-08)

**Repo:** `drrozen-med/run-residency`  
**Role:** Temporary project owner for Uri's 2026-11-08 morning routine  
**Status:** IN PROGRESS — drafting early per build discipline

## Plan (3-6 bullets)
1. **Gather fresh evidence (parallel):** `gh repo view`, issues/PRs (open+recent closed), CI/check status on main and recent runs, and read local owner records under `~/.ccc-navigator/owners/boardsBridge` / run-residency context as available.
2. **Reconcile stale owner context (2026-11-06):** verify #3230/#94/CI-runner state, BB pivot plan existence, slice branch/PR status, and anything that changed since 2026-11-06.
3. **Identify gaps for TODAY (no Uri):** find distinct, substantial, immediately actionable work not already covered by an open issue/PR.
4. **Search before creating:** for each candidate, search existing issues AND PRs; reuse existing. Create 1-3 NEW `gh issue` items only if truly missing (title, problem/outcome, acceptance criteria, verification, next independent step, Uri-only blocker if real).
5. **Verify & report:** include links/evidence for existing + new issues, ordered plan for furthest progress today without Uri, and what I deliberately did NOT do.

## Evidence (fresh, 2026-11-08)
- Repo: `drrozen-med/run-residency` (main), pushed 2026-11-08T06:04:43Z. https://github.com/drrozen-med/run-residency
- **Main CI:** latest push run [42353456634](https://github.com/drrozen-med/run-residency/actions/runs/42353456634) (merge #123, 2026-11-07) **failure** on `ubuntu-latest`. Failures: `resident-mcq` typecheck (`src/lib/assigned/wire.ts` TS2344; missing `zod`/type resolution for `../../shared/institutional/*` and `../../src/lib/literature-refs.ts` imports from `apps/resident-mcq` context); `mcq-scripts` `npm ci` fails (lockfile out of sync, missing `typescript@5.9.3`). `mcq-services` passed. Prior main runs also failing.
- **Open PR:** [#124](https://github.com/drrozen-med/run-residency/pull/124) (draft, `codex/residency-program-landing` → main, mergeable) CI failing (resident-mcq, mcq-scripts). Notes "illustrative emergency case needs clinical review before publication".
- **Key open issues (reuse):** [#94](https://github.com/drrozen-med/run-residency/issues/94) admin "View as" lens lost on reload (demo); [#85](https://github.com/drrozen-med/run-residency/issues/85)/#86-#88 planner epic; [#30](https://github.com/drrozen-med/run-residency/issues/30) recurring Saturday quizzes; [#89](https://github.com/drrozen-med/run-residency/issues/89) accommodations; [#31](https://github.com/drrozen-med/run-residency/issues/31) class average; [#32](https://github.com/drrozen-med/run-residency/issues/32)/#33/#34 MCQ quality; [#96-#101](https://github.com/drrozen-med/run-residency/issues/98) UX/metrics/speed/notifications/drill-down; [#98](https://github.com/drrozen-med/run-residency/issues/98) visual check on PRs (free/self-hosted, different scope from fixing current main CI).
- **Owner records (local, stale 2026-11-06):** `~/.ccc-navigator/owners/run-residency/status.json` shows first BB slice built/pushed awaiting #3230 merge+second-model review, CI runner request open. `slice1-handoff.md`: BB branch `owner/run-residency-schedule-view` (490f5b09e) pushed to `drrozen-med/boardsBridge`, stacked on #3230, tests 13/13, no PR (BB was at 5-PR cap), needs second-model review. `supervisor-ticket-ci-runner.md`: historical billing/ubuntu-latest cause; **current** main failures are code/lockfile (jobs ran).
- **Cross-repo (fresh):** BB [#3230](https://github.com/drrozen-med/boardsBridge/pull/3230) **MERGED** 2026-11-07. BB branch `owner/run-residency-schedule-view` still exists; **no PR** found in boardsBridge for that branch (`gh pr list -R drrozen-med/boardsBridge --head owner/run-residency-schedule-view --state all` empty). `~/.ccc-navigator/owners/boardsBridge/pivot-plan-2026-11-06.md` exists (pivot home default = BB, wave 1 = 12 CA-1 cases, draft/faculty-review-pending labels).
- **Searches (no dupes found):** run-residency open/all issues for self-hosted runner/billing-actions, port-modify weekly curriculum, `residency_program` landing issue — none matching the gaps below (except #98 is adjacent UX visual-check, not main CI repair).

## Ordered plan (today, no Uri)
1. **Restore guardrail confidence:** fix main CI (resident-mcq typecheck + mcq-scripts lockfile) on a focused PR path/branch context is code work — **cannot do here**; but track as highest-priority actionable engineering issue (done below). Keep PR #124 disposition visible (needs clinical review before publish; currently draft/failing).
2. **Move BB pivot slice forward now that #3230 merged:** open a PR in `drrozen-med/boardsBridge` from `owner/run-residency-schedule-view`, request independent (second-model) review per standing authority, and decide how to expose `/curriculum/schedule` in the pivot landing — cross-repo coordination; tracked in run-residency issue below.
3. **Close goal-1 loop:** update `port-or-modify-2026-11-07.md` with post-#3230 schema/landing facts and the BB slice outcome; confirm with ABA owner where PDs log in (Q1). Documentation/coordination only.
4. **Reuse existing backlog:** #94 (View as lens) remains open; planner epic #85-#88 and #30/#89 are planned work — do not start new PRs while main is red / before CI is trustworthy.

## Existing issues/PRs to reuse
- CI/UX adjacent: [#98](https://github.com/drrozen-med/run-residency/issues/98) (visual check, self-hosted) — **not** a duplicate of main CI repair.
- Planner/curriculum program work: [#85](https://github.com/drrozen-med/run-residency/issues/85), [#86](https://github.com/drrozen-med/run-residency/issues/86), [#87](https://github.com/drrozen-med/run-residency/issues/87), [#88](https://github.com/drrozen-med/run-residency/issues/88), [#30](https://github.com/drrozen-med/run-residency/issues/30).
- Known bug: [#94](https://github.com/drrozen-med/run-residency/issues/94). Existing PR: [#124](https://github.com/drrozen-med/run-residency/pull/124) (draft, clinical review needed before publish).
- Cross-repo dependency (merged): BB [#3230](https://github.com/drrozen-med/boardsBridge/pull/3230).

## New issues created
- [#125 [CI] Restore green main: resident-mcq typecheck + mcq-scripts lockfile failures](https://github.com/drrozen-med/run-residency/issues/125)
- [#126 [Pivot slice 1] Open/review BB weekly schedule PR now that #3230 merged](https://github.com/drrozen-med/run-residency/issues/126)

## Deliberately not done
- No code changes, no agents launched, no commits/deploys, no messages, no spending, no Claude usage, no security/data-destructive actions, no clinical signoff.
- Did not modify `drrozen-med/boardsBridge` (no PR/branch edits there); tracked follow-up in run-residency issue #126.
- Did not treat stale local owner status (2026-11-06, "awaiting #3230") as current without fresh checks — #3230 merged, BB schedule branch has no PR.
- Did not create issues for work already covered (#94, #85-#88, #98, PR #124, merged #3230).
