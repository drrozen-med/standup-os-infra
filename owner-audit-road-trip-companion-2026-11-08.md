# Temporary Project Owner Audit — road-trip-companion (2026-11-08)

**Repo:** `drrozen-med/road-trip-companion` (https://github.com/drrozen-med/road-trip-companion)  
**Role:** Temporary project owner for Uri's 2026-11-08 morning routine  
**Owner context reviewed:** status/log/today plan provided in task (possibly stale; audited fresh).  
**Constraints honored:** no code changes, no agents launched, no commits/deploys, no messages, no spending, no Claude usage, no security/data-destructive actions, no clinical signoff. `gh issue create` used only if a distinct gap was found.

OSRC::PROGRESS#c14d6316 1/5 Plan and evidence gathering

## Plan
1. Gather fresh evidence in parallel: `gh repo view`, open issues/PRs, CI workflow runs on `main` and open PRs, and targeted issue/PR searches for SEO/guide/Search Console/funnel/Routes gaps.
2. Reconcile stale owner context (2026-11-06): check #168/#165 state and failure causes, main CI health, and whether any claimed state changed.
3. Identify gaps for TODAY (no Uri): find distinct, substantial, immediately actionable work not already covered by an open issue/PR.
4. Search before creating: for each candidate, search existing issues AND PRs; reuse existing. Create 1–3 NEW `gh issue` items only if truly missing.
5. Verify and report with links/evidence, ordered plan, and deliberate non-actions.

OSRC::PROGRESS#c14d6316 2/5 Fresh evidence

## Fresh evidence (2026-11-08)
- **Repo/main:** default branch `main`, head SHA observed on recent uptime runs `e62043af44c79f32ec77bc493314e8af5c97e142` (repo updatedAt 2026-11-06T10:15:02Z via `gh repo view`).
- **Uptime (main):** latest 5 `uptime` workflow runs on 2026-11-08 all **success** (e.g. https://github.com/drrozen-med/road-trip-companion/actions/runs/42453240259). This indicates production/uptime checks passing; it is **not** the same as the full `ci` workflow.
- **`ci` workflow (recent):** recent `ci` runs show **failure/cancelled** states on PRs/main pushes (e.g. #168 run https://github.com/drrozen-med/road-trip-companion/actions/runs/42201261018 failed; main push after #167 merge cancelled https://github.com/drrozen-med/road-trip-companion/actions/runs/42201205385). Treat “main CI green” from stale context as **not current** without a fresh green `ci` run on current `main`.
- **Open PRs (2):**
  - **#168** `CI: drop the slow GitHub npm cache (saves ~9 min per job)` — https://github.com/drrozen-med/road-trip-companion/pull/168 — OPEN, MERGEABLE/UNSTABLE. Latest `ci` run **FAILURE** (check+db failed, e2e skipped): https://github.com/drrozen-med/road-trip-companion/actions/runs/42201261018. Failure causes from logs: (1) `scripts/check-workflow.test.mjs > RT-012: ci workflow > uses Node 22 with npm cache` asserts `/cache:\s*npm/` but #168 intentionally removed npm cache config (direct contract mismatch). (2) `src/routes/-design-kit.test.tsx` had 2 tests time out at 30000ms (`supports theme, field, filter and saved-place interactions`, `has no automatically detectable critical or serious accessibility violations`) — 68/70 files passed, 450/453 tests passed overall; these timeouts appear runner/load-sensitive on shared infra and should be treated as a merge-risk signal, not assumed caused by #168.
  - **#165** `Guide: Spain Andalusia road trip` — https://github.com/drrozen-med/road-trip-companion/pull/165 — OPEN, MERGEABLE/UNSTABLE. Latest recorded run **CANCELLED** (check+db cancelled, e2e skipped): https://github.com/drrozen-med/road-trip-companion/actions/runs/42196837634, head `6488d25`. Stale-context lesson still applies: after CI workflow changes, PRs need a fresh run reflecting the 45-min workflow; stale/cancelled runs are not evidence of code failure.
- **Open issues (selected, relevant):** #169 RT-059 guide authoring/publish safety (P1, open, updated 2026-11-07) https://github.com/drrozen-med/road-trip-companion/issues/169; #49 RT-027 real drive/walk times (P1, Routes API blocked on Uri) https://github.com/drrozen-med/road-trip-companion/issues/49; epics/older audit issues remain open. No open issue found specifically for Search Console property verification/DNS TXT tracker, per-guide OG images, or automated structured-data/OG validation across published guides.
- **Searches performed (existing issues/PRs):** `OG image/open graph/og:image/structured data/JSON-LD validation` (all states) — no dedicated OG/metadata-validation issue/PR found; #169 covers JSON-LD correctness in the new authoring/publish flow but not sitewide OG image coverage/CI validation for existing guides. `Iceland/Ring Road/Tuscany/Amalfi/Provence/Alps guide` — no dedicated open issues; #169 is the guide pipeline umbrella. `design-kit timeout/check-workflow cache/CI flake` — only tangential (#33/#34 closed); no open issue for current design-kit timeout flake or workflow-contract update after nocache. `Search Console/DNS TXT/verify property` — no open tracker.

OSRC::PROGRESS#c14d6316 3/5 Gap analysis

## Stale context reconciliation (high confidence)
- “PostHog wiring merged; funnel live…” from 2026-11-06 context: **plausible but not re-proven today** (no production analytics read access used); uptime is green. Treat as *previously reported*, verify via real visit/PostHog UI when Uri/anyone can.
- “CI speed fix #168 and Spain guide #165 queued”: **still open and not green**. #168 has a concrete failing contract test caused by its own change plus 2 slow-runner timeouts; #165 is cancelled/stale-run state.
- “Main CI green”: **stale/false for `ci` workflow** — recent `ci` conclusions include cancelled/failure; only `uptime` is green on 2026-11-08.
- Uri blockers remain external: Search Console DNS TXT for wayfare.fun (no DNS-capable token noted), Routes API enablement for Maps key (#49). Ads parked.

OSRC::PROGRESS#c14d6316 4/5 New issues (if any)

## New issues created
- **#170 RT-060: Add guide OG images and CI validation for guide metadata/JSON-LD** — https://github.com/drrozen-med/road-trip-companion/issues/170  
  Created because searches found no existing open issue/PR covering sitewide per-guide OG image coverage plus automated metadata/JSON-LD validation for already-published guides (distinct/complementary to #169’s authoring/publish-safety scope). Immediately actionable without Uri.

OSRC::PROGRESS#c14d6316 5/5 Final report

## Ordered plan — furthest progress TODAY without Uri
1. **Unblock merge queue by fixing existing PR #168 (highest leverage, no Uri):** update `scripts/check-workflow.test.mjs` (and any mirrored deploy/workflow contract tests) to reflect the intentional removal of `cache: npm` on self-hosted runners, keeping the performance intent documented in the test name/assertion. Separately address the 2 `src/routes/-design-kit.test.tsx` 30s timeouts (raise timeout only if justified by measured runner behavior, or deflake/optimize) so they do not randomly block merges. Re-run CI; merge #168 only when green. Evidence: #168 PR + failed run logs above.
2. **Get Spain guide #165 to a fresh green CI run and deploy path (after CI is stable):** refresh #165 against current `main`/45-min workflow as needed so it executes the current CI contract, obtain green check+db and required e2e signal, merge, then deploy and verify `https://wayfare.fun/guides/spain-andalusia-road-trip` returns 200 and appears in sitemap. Use existing PR #165/#169 pipeline; no new issue.
3. **Resume guide throughput under #169:** once CI/queue is healthy, draft the next highest-value guide as a validated, reviewed PR-sized change (Iceland Ring Road or next planned destination), with migration/content verification and no public test data. Track under #169 rather than creating duplicate per-guide issues.
4. **Ship guide SEO metadata/validation gap (new issue, if created):** add/verify `og:image` (and complete social/meta tags where missing) for published guide pages and add automated JSON-LD/structured-data checks so regressions fail CI. This improves shareability and organic acquisition without Uri.
5. **Routes API (#49) prep only, blocked on Uri:** keep implementation ready behind the existing issue; do not claim real drive times until Uri enables Routes API on the Maps key/project. Evidence: #49.
6. **Search Console verification/submission — Uri-only blocker:** when Uri provides the DNS TXT (or adds it himself), add record/verify property and submit sitemap; I did not create a blocker-tracker issue unless clearly missing and useful, because the action cannot proceed independently.

## Existing issues/PRs to reuse (not duplicated)
- PR #168 https://github.com/drrozen-med/road-trip-companion/pull/168 — CI nocache fix (needs contract-test + stability fixes before merge).
- PR #165 https://github.com/drrozen-med/road-trip-companion/pull/165 — Spain Andalusia guide (needs fresh green CI + merge/deploy).
- #169 https://github.com/drrozen-med/road-trip-companion/issues/169 — guide authoring/publish safety and pipeline umbrella.
- #49 https://github.com/drrozen-med/road-trip-companion/issues/49 — real drive/walk times via routing API (Uri enables Routes API).

## Deliberately not done
- No code changes, no agents launched, no commits/deploys, no messages sent, no money spent, no Claude usage.
- No GitHub issues created as placeholders; no worker instructions to message real people, spend money, delete data, change security, or perform clinical signoff.
- Did not mutate production, DNS, Doppler secrets, Google Cloud, PostHog, or Search Console.
- Did not treat stale owner logs or old CI claims as current without fresh evidence.
