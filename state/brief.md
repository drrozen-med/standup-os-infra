# Watchtower - 2026-11-22 09:51

**Right now:** 18 need you, 1 blocked, 12 working, 16 done (sessions active in the last 7d).

## Decisions waiting on you (20)

- **P1** `nbi-choice-f1-abandoned-sessions-2026-11-17` (nurse_job_interview) **[due 2026-11-18, OVERDUE]**: M4 audit finding F1 (highest value, needs Uri): an interview session interrupted by a closed tab or a call stays status='active' forever, and functions/_lib/entitlements.ts counts 'active' as used, so that candidate's one free interview is spent even though they never finished. The schema already documents a third status 'abandoned' but nothing ever writes it. Should a session still 'active' after 24h be marked abandoned and stop consuming the free interview? Options: Yes - mark sessions abandoned after 24h and stop counting them as used / Yes, but only free the allowance for sessions with zero recorded answers / No - keep today's policy: an interrupted session still spends the free interview
- **P1** `uri-logins-one-sitting-2026-11-16` (all) **[due 2026-11-18, OVERDUE]**: All your logins in one sitting (~30 min, no cost): 1 Cloudflare API token into Doppler (unlocks 4 DNS jobs at once), 2 Vera Google OAuth clients, 3 Vera Apple Sign-in key, 4 Vera support email + Doppler check, 5 Lovable login, 6 Search Console for dr-rozen-clinic.com, 7 Reddit extension on the 2nd Mac. Steps: ~/.ccc-navigator/owners/_copilot/uri-logins-2026-11-16.md. Reply with the numbers done. Options: All done / Done some - I will list the numbers / Later today
- **P1** `free-model-quota-2026-11-17` (ci-infra) **[due 2026-11-18, OVERDUE]**: The free worker lanes are out of quota again and it is now the fleet's main brake: opencode/beam-free and opencode/iceman-free answer 'Free usage limit reached' (the Zen free tier is gone), so owner turns die before they write a status - the airline lane alone has been woken 24 times today without a status, and two NBI worker tasks had to be dispatched on the droid lane because the opencode lane was down. The fleet now runs on whatever still answers (opencode/iceman-free, opencode/big-pickle, droid/minimax) and a lane that is down no longer costs the owner its turn. Buy quota, or keep it free? Options: Subscribe to OpenCode Go / buy provider quota so the lanes stop dying mid-turn / Keep it free: re-point the chain at the models that still answer (already in for / Keep it free and pause the jobs engine for now - no owner turns until the quota 
- **P1** `nbi-day7-keep-stop-scale-2026-11-18` (nurse_job_interview) **[due 2026-11-19, OVERDUE]**: NBI ads day-7 read: ~130 ILS of 400 spent, 43 clicks lifetime, 0 sign-ups, 0 paid. CAC is unmeasurable at 0 sign-ups; the visit->sign-up step is the broken one. Keep, stop, or scale? Options: Stop spend now; fix visit->sign-up first (recommended - paying for clicks that n / Keep running to the 400 ILS cap for the ~50-click funnel read, then decide / Scale spend
- **P1** `sleepy-gradle-ss-runner-convoy-2026-11-19` () **[due 2026-11-19, OVERDUE]**: SleepySounds main-CI-green (overdue) is gated by a one-runner convoy: only ss-ci-251 has gradle-ss, so the Android JVM Gate of each of 5 open CI-fix PRs (#918/#923/#924/#925/#926) runs serially, 60-90 min each. #926 (2-model APPROVE + rollback ready) waits behind #924's gate (job 135304180824, running since 07:04Z). ss-ci-251-b is online but lacks gradle-ss. I will not cancel a running gate or merge before all checks pass. Need a capacity decision to unblock all 5. Options: Add gradle-ss label to ss-ci-251-b so a second JVM gate runs in parallel / Set up idle Mac m4-mac-ss to run Android/JVM gates, off the starved .251 box / Accept serialized gates; main turns green late today; existing CPU-starve card i
- **P1** `run-residency-ci-web-tests-suite-routes--efa75` (run-residency) **[due 2026-11-20, OVERDUE]**: run-residency CI: web-tests suite-routes.test.ts:39 hit a 30s timeout twice in a row on run 44415430855, blocking reviewed PR #263. Single awake self-hosted runner rr-ci-251 (job 1565s, 1309s in import); rr-ci-252 is offline despite earlier re-registration. Need runner capacity restored or a CI timeout/determinism fix (#268) without paid GitHub minutes. What is the ETA to bring rr-ci-252 online or approve alternative capacity? Options: Bring rr-ci-252 online today and confirm runner health / Keep single runner; owner fixes test determinism/timeout in #268
- **P2** `uri-hands-one-sitting-2026-11-16` (all) **[due 2026-11-19, OVERDUE]**: Only your hands or knowledge (no logins, no money): 1 Shlav resident names, 2 Shlav 30-min real-mic run before 11-20, 3 BoardsBridge Safari push-to-talk check, 4 Pixel 7 plugged in tonight for #821, 5 who signs off the 12 CA-1 cases, 6 send the 4 warm intros yourself this week. Steps: ~/.ccc-navigator/owners/_copilot/uri-hands-2026-11-16.md. Reply with the numbers done. Options: All done / Done some - I will list the numbers / Later this week
- **P2** `sleepy-821-pixel7-proof-r3` (sleepySounds_love) **[due 2026-11-19, OVERDUE]**: SleepySounds #821 needs the Pixel 7 locked-screen proof rerun: tonight's 21:30 window passed with no phone attached. Tomorrow (Wed 11-18) ~21:30, plug the Pixel 7 into this Mac by USB (keep it on external power), tap Allow if it asks about USB debugging, then leave it untouched until morning - the test locks the screen and scores itself for 2 hours. Options: Will plug it in Wed ~21:30 / Not this week - pick another night / Scrap the Pixel proof, find another way
- **P2** `airline-deploy-61f86a9-interview-day` (airline) **[due 2026-11-20, OVERDUE]**: Put the latest AirlineBridge on airline-bridge.com? Main is green now (full tests pass). It adds (1) Interview Day: practice formats for 39 airlines, two independent reviews approved; (2) a landing-page test: one big start button and the microphone/typing note up front (reviewed by me only). The live site today has neither. Undo = one click back to the current version. One snag: the landing-page change says its release is gated on an item called 'A23' that I cannot find, so I will ask the supervisor what that is first. Options: Yes, deploy after the A23 check clears (default) / Deploy Interview Day only, hold the landing-page test / Wait
- **P2** `ci-host-251-cpu-starved-2026-11-18` (ci-infra) **[due 2026-11-20, OVERDUE]**: The .251 CI host is starved by its provider, not by our configuration: the VPS reports 70% CPU steal, so its 4 vCPUs deliver about 1.2 CPUs of real work. That is why the e2e suites fail on their own timeouts (the airline browser-full and the sleepySounds Playwright specs tag their failures '(rerun under load)'), why jobs take 2.5 hours, and why a backlog of ~50 runs sits queued with 9 jobs running at once. I have bounded the box (at most four runners awake, the admission controller) and the suites pass less often, not more. Fix so CI stops failing on load? Options: Upgrade the .251 VPS (more vCPUs, small cost) - the CI box gets real cores / Keep it free: move the heavy e2e/browser suites to the Mac runners (10 idle core / Keep it free and move CI to another host you provide (the fleet works the same w
- **P2** `pr-263-fix-weekly-endpoints-219-head-29f-9b1a2` () **[due 2026-11-20, OVERDUE]**: PR #263 (fix/weekly-endpoints-219, head 29fcbe2, 3-file weekly manifest/fallback diff) is on its 4th consecutive CI red (run 44510409760) with failures unrelated to its diff: web-tests(1/2) suite-nav-warm + planner-screen-undo, web-tests(2/2) committee-screen, resident-mcq-tests(2/2) assigned-recovery/question-report 20s timeout/review-client 20s timeout. Evidence: owner/evidence/reconcile-2026-11-20-0350.md. No 5th blind rerun taken; standing merge gate requires all-green+review+rollback, but flake pattern appears ci-host/load related (rr-ci-251). What merge-policy path should owner take? Options: Allow documented-unrelated-flake merge exception now: merge #263 with git revert / Rerun once on a healthy host/runner window (or fix rr-ci-251 first), then merge  / Hold merge until ci-host starvation/flakes fixed; keep #263 open and continue ot
- **P2** `road-trip-gsc-oauth-refresh-2026-11-19` (road-trip-companion) **[due 2026-11-20, OVERDUE]**: GSC KPI scripts are dead: Google token endpoint returns invalid_grant 'Token has been expired or revoked' for GOOGLE_SEARCH_CONSOLE_REFRESH_TOKEN in shared-marketing/prd. Need you to re-authorize the Google Search Console API OAuth client (new refresh token) and store it back under that Doppler secret. Then I can re-pull impressions/indexed pages. ~3 min in Google Cloud Console + Doppler. Options: Re-authorized; new refresh token stored in Doppler shared-marketing/prd / Not now
- **P2** `approve-prod-603-clinical-figures-2026-11-21` (vera) **[due 2026-11-21, OVERDUE]**: PR #603 (free sleep-tool clinical-figure correction) is green: 155 files/1093 tests, tools 10/38, tsc clean; independent non-Claude review APPROVE at commit 02c405b; rollback ready. Night rules bar a production merge now. May I merge #603 to main and deploy in the morning, after the pushed SHA passes the supervisor's fresh review? (My recommendation: yes.) Options: Yes: after push + supervisor review APPROVE, merge #603 to main and deploy / No: keep the PR draft, no production merge/deploy
- **P2** `landing-96-final-design-and-founder-block-2026-11-19` (run-residency) **[due 2026-11-21, OVERDUE]**: Landing page #96: pick the final design direction and provide founder-block inputs (photo, one-line credentials, optional named PD/advisor, calendar link) so the page can be finalized. Options: A: Finalize design B (clinical calm, palette 2) + provide photo/credentials/cale / B: Finalize design A (academic journal) / C: Finalize design C (editorial split) / D: Keep all three variants live, defer finalization
- **P2** `nbi-choice-signup-funnel-2026-11-18` (nurse_job_interview) **[due 2026-11-21, OVERDUE]**: goals.md lists visit -> sign-up -> first session -> paid, but the code shows sign-up (/auth) is NOT on the ad revenue path: first-time ad visitors get a free interview with no account, and /auth is only reached from /setup on 402 auth_required (returning users whose free interview is used). Sign-up events are wired and build-protected; zero occurrences are expected, not a bug. PR #98 now measures the sign-up gate, but the funnel definition is a product decision. Which funnel should I report against? Options: Re-anchor metric #2 to the real money path (visit -> interview_started -> paywal / Add a sign-up/account entry point to the ad path so visit -> sign-up becomes a r / Keep goals.md as written; keep reporting sign-up = 0 and CAC undefined
- **P2** `clinician-pick-ca1` (boardsBridge): You said: send the 12 CA-1 cases to a clinician first, give you who. My pick from the CRM: Shmuel Bigman, attending anesthesiologist at Montefiore (you met in person, he wrote you on WhatsApp). Backup: Tomer Kotek (Senior Medical Director, Anesthesiology, Montefiore). Draft message, what to send and caveats: ~/.ccc-navigator/owners/boardsBridge/clinician-signoff-pick-2026-11-17.md. I contact no one; you send. Options: Shmuel Bigman (default) / Tomer Kotek / Someone else, I will say who
- **P2** `outsourcerer-review-delegation-fails-in--173bf` (): Outsourcerer review delegation fails in this delegate env: run mode recursion guard, then 'external_directory' denial with depth override; edit mode 'Agent not found: osrc-edit'. Direct 'opencode run -m opencode-go/beam-free' with inline diff works. Fix the wrapper config so future owner turns can delegate reviews. Options: Fix outsourcerer opencode agent config + delegate sandbox / Adopt direct opencode CLI as standard review path
- **P2** `sleepy-branch-hygiene-2026-11-21` (sleepySounds_love): Repo Hygiene gate fails on every PR that runs it: 6 remote feature branches vs max 5. Two are old CI-tuning branches with UNMERGED commits: owner/android-gate-timeout-180 (2 commits: 180m gate timeout, 30s vitest testTimeout) and owner/gradle-cache-isolation (3 commits: Gradle home isolation, 120m JVM job). Night rule forbids deleting branches tonight. How should I clear the hygiene gate in the morning? Options: Archive both branches as git tags, then prune the remote branches (recommended - / Open PRs to merge their commits properly instead of pruning / Keep both branches and accept the Repository Hygiene gate failing
- **P2** `vera-free-tools-clinical-figures-2026-11-18` (vera): Sign off new sleep figures on the 8 free tool pages? All age math reuses app data, but 4 new figure groups are flagged: (1) total-sleep ranges by age band (e.g. 14-17h under 3mo); (2) the 4 classic regression windows (4/6/8/12-month, cause+fix text, 2-6 wk duration); (3) nap-drop readiness signs + 45-min transition nap; (4) newborn day/night guidance (60-min cycle, 4h night stretch, 8+4 feeds, 4-6 day flip). Standard pediatric figures, but new clinical content going live on veras.life. Options: Approve - figures can ship with the tools / Strip - keep only repo-sourced numbers before deploy
- **P2** `vera-two-device-sync-proof-2026-11-18` (vera): Two-device proof for Vera family sync (#582): log a nap for a shared child on one device, confirm the second device shows it within 30s on the heartbeat transport, and that the event digest matches across writer/server/reader. One comment on issue #582 with what you saw is enough. Needs your hands on two signed-in devices. Options: Done - proof recorded on #582 / Cannot do this now

## Went ahead without you, last 7 days (11)

- `boardsbridge-prod-neon-he-overlay-20261121` (boardsBridge): Publish the regenerated v2 he-IL localization rows for airway-cico-fona and monitoring-damped-arterial-waveform to production Neon (fixes the live overlay_version_mismatch 404 on Hebrew sessions). Prepare/stage code tonight; do not touch prod until you answer. Went ahead with **Publish to production Neon after morning (default)** on Sun 22 Nov 03:56. To undo: Revoke the new aba_case_localizations rows (set revoked_at) via the API lane; v1 rows stay intact. "Undo it" on the Decisions page, or `nav decide boardsbridge-prod-neon-he-overlay-20261121 --undo`.
- `ci-green-morning-merge-923-925-2026-11-21` (sleepySounds_love): Night rule blocks merging to main until you are awake. Both one-line CI hardening PRs are MERGEABLE with non-Claude APPROVEs of their exact heads: #923 (cap android-parent-shell at 90m) and #925 (cap vitest at 2 workers). Main PR Check is already green via #926. No staging branch exists. May I merge both to main in the morning once all checks are green? Went ahead with **merge both 923 and 925 (recommended)** on Sun 22 Nov 02:56. To undo: GitHub 'Revert' each squash merge; both are one-line workflow edits, rollback = revert commit. "Undo it" on the Decisions page, or `nav decide ci-green-morning-merge-923-925-2026-11-21 --undo`.
- `institutional-api-redeploy-after-263-2026-11-19` (run-residency): Production go for institutional-api redeploy on .251? PR #263 adds 14 weekly-curriculum routes + weekly-launch origin fallback; the code merge is gated on CI green + review + git-revert rollback and is being handled by me. This question is only for the PRODUCTION redeploy needed to make the routes live (unblocks #219 pilot provision+verify). No deploy happens until you approve explicitly; the default below is a safe hold. Went ahead with **Hold — do not redeploy** on Sun 22 Nov 00:00. To undo: If a redeploy was performed, roll back to the previous institutional-api image tag; the code merge can be reverted with git revert of its merge commit on main.. "Undo it" on the Decisions page, or `nav decide institutional-api-redeploy-after-263-2026-11-19 --undo`.
- `prod-go-3349-20261119` (boardsBridge): Production go for #3349 (Repair probe-to-claim mismatches in two live ABA cases): once CI is fully green and the existing independent non-Claude review is on file, merge to main and deploy the frontend from clean origin/main? Went ahead with **Go: merge to main and deploy frontend when green** on Fri 20 Nov 06:53. To undo: git revert the merge commit, then redeploy the previous boardsbridge-production Worker build; content/probe fix, no data deletion. "Undo it" on the Decisions page, or `nav decide prod-go-3349-20261119 --undo`.
- `sleepy-899-merged-soak-on-next-build` (sleepySounds_love): #899 is MERGED to main (pose results now run on the camera executor; the two-thread race behind your Pixel CME crash, fixes #898). It had 12/12 green checks and an independent non-Claude review APPROVE. The only thing not done is the 2h armed device soak, because nothing was on the phone to soak — a merge does not install anything. Say 'object' and I revert the merge commit. Otherwise the soak moves to the next build you install (it is the same routine as the #821 Pixel test) and I report pass/fail. Went ahead with **Keep it merged, soak on the next build** on Fri 20 Nov 00:02. To undo: git revert -m 1 <merge sha of #899> on main and push; branch owner/898-detector-thread still holds the change. "Undo it" on the Decisions page, or `nav decide sleepy-899-merged-soak-on-next-build --undo`.
- `prod-go-boardsbridge-main-2026-11-17` (boardsBridge): Morning go (17 Nov): merge the reviewed PRs to main and deploy the frontend to boardbridge.live? #3337 assigned-list score fix (this is what makes main CI green), #3338 class_by_section wire mirror, #3349 two already-live ABA cases repo-sync. All three have an independent non-Claude review on file (iceman/beam); CI green is the only gate left. Deploy = scripts/deploy-frontend-production.sh from clean origin/main, then I verify the served SHA and the learner flow myself. Went ahead with **Merge + deploy when CI is green** on Thu 19 Nov 00:04. To undo: git revert the three merge commits on main and redeploy the previous Worker build (wrangler rollback to the prior deployment id, or redeploy the prior commit) - boardbridge.live keeps serving the current build until the redeploy finishes; the backend is untouched by these three PRs.. "Undo it" on the Decisions page, or `nav decide prod-go-boardsbridge-main-2026-11-17 --undo`.
- `airline-deploy-b77084da-after-green-2026-11-16` (airline): Deploy AirlineBridge main to airline-bridge.com on first green CI of merge commit b77084da63111b27667c00a73b10c26811bf2cce (post-PR #225 compare-grid fix)? Checks+independent non-Claude review satisfied for the fix; rollback ready to Pages deployment 80f0e032-937d-46db-b510-daceeaed3d24. Went ahead with **Deploy b77084da when its CI is green (run deploy lane with gates)** on Wed 18 Nov 00:01. To undo: Cloudflare Pages -> airline-bridge -> Deployments -> roll back to 80f0e032-937d-46db-b510-daceeaed3d24; record in log/status. "Undo it" on the Decisions page, or `nav decide airline-deploy-b77084da-after-green-2026-11-16 --undo`.
- `after-07-00-ist-2026-11-15-merge-shared--db39e` (): After 07:00 IST 2026-11-15: merge shared-marketing PR #1023 (owner/content-hub-1007, head 2c6bfbdc, nurse-content-hub questions-to-ask) then rebase/resolve conflicts and merge PR #1024 (owner/content-hub-1008, head 39d00b99e, bad-ending-resume). Gates satisfied: scoped diffs, typecheck exit 0 in both wts, independent subagent reviews APPROVE posted on PRs (6888355004,6888355271); confirm separate-model review requirement met. Night rule blocks merge now. Went ahead with **Go ahead with merge sequence after 07:00 IST as described** on Mon 16 Nov 05:10. To undo: Revert merge commit(s) on main for #1023/#1024 (git revert -m 1 <merge>), push revert PR/commit; no data migration involved.. "Undo it" on the Decisions page, or `nav decide after-07-00-ist-2026-11-15-merge-shared--db39e --undo`.
- `sleepy-merge-913-914-916-main` (sleepySounds_love): Merge #913, then #914, then #916 to main in the morning? All three have an independent non-Claude APPROVE on the exact head (reviews/pr913-93f521c5, pr914, pr916-eeb9085a) and wait only for the queued self-hosted mac checks on the same head. #913 fixes a main-branch violation of the repo's own file-length guard; #916 caps mac jobs with a timeout so a hung XCTest cannot hold the single Mac runner again (it held it 3h56m on 2026-11-14). Night rules: nothing merged to main tonight. Went ahead with **Merge #913, then #914, then #916 to main (squash), each only after its exact-hea** on Mon 16 Nov 01:35. To undo: Each merge is an independent squash: git revert <merge-sha> in main restores the previous tree. The PRs stay open until merged, so holding is free; a merge does not deploy to Lovable. Order matters: #913 removes the file-length baseline entry that #916 re-pins to 463, so if #913 lands first the re-p. "Undo it" on the Decisions page, or `nav decide sleepy-merge-913-914-916-main --undo`.
- `publish-merged-main-to-lovable-and-verif-b8ac6` (vera-launch): Publish merged main to Lovable and verify the live consultation funnel on veras.life? Went ahead with **Publish merged main to Lovable and verify veras.life** on Mon 16 Nov 00:05. To undo: Restore the prior Lovable publication using Lovable revision controls; the merged code remains on main.. "Undo it" on the Decisions page, or `nav decide publish-merged-main-to-lovable-and-verif-b8ac6 --undo`.
- `airline-deploy-main-after-green` (): Deploy current main to airline-bridge.com once the post-merge CI run is green? It would ship the typed-mode copy fix (#192, needed for #186 verification), the AudioContext re-arm (#204), e2e hardening (#206/#207) and #208 if merged. Deploy = wrangler pages deploy via the documented checklist. Went ahead with **deploy main when its CI run is green** on Mon 16 Nov 00:04. To undo: Cloudflare dashboard > Pages > airline-bridge > roll back to previous production deployment. "Undo it" on the Decisions page, or `nav decide airline-deploy-main-after-green --undo`.

_With the supervisor, not you: 1 problem (`nbi-merge-deploy-lane-ownership-2026-11-21`). They come to you only if not solved in two days._

## ABA + CDL launch  (needs-you 10, blocked 1, working 7, done 10, idle 62, stale 14)

- **NEEDS-YOU** RULE: The database is the only copy of a case. Pull the latest version with `weekly-spec-save`, edit only the scratch copy, and save it stra… [BoardsBridge, claude, 18h ago]
  - waiting on an approval or question in CCC
- **NEEDS-YOU** btw: what are you doing tldr in plain english right now? [BoardsBridge, claude, 45h ago]
  - I didn't ask you anything, and nothing needs your input right now. The money is the real limit. If the $8 runs out before the end, I'll park the remainder as "s
- **NEEDS-YOU** Pilot launch readiness review [BoardsBridge, claude, 45h ago]
  - Which pilot program and start date should I lock in?
- **NEEDS-YOU** btw: I'm not sure it won whole-section is cheaper, higher passin... [BoardsBridge, claude, 2d ago]
  - **Decision for you:** should I test that hybrid on the same 100 pages (about $1) before we decide?
- **NEEDS-YOU** iOS audio session start click regression [BoardsBridge, claude, 2d ago]
  - 2. Your call, if you want a deeper tidy: tell the "putting order" session or me to own it, so two sessions don't collide.
- **NEEDS-YOU** Side chat [BoardsBridge, claude, 2d ago]
  - **Decision for you:** should trauma extraction use the free model lane first, with Mercury 3 only for failures, or should I raise the Inception ceiling from $11
- **NEEDS-YOU** Building infrastructure for weekly residency case production [BoardsBridge, claude, 2d ago]
  - **Decision for you:** may I run the ingestion on the production server once the pull request is up, or should the pediatric authoring session do that step?
- **NEEDS-YOU** log mining (fork) [BoardsBridge, claude, 3d ago]
  - 3. Your call after that: whether this goes to production, and whether to shorten the half-second pause as well.
- **NEEDS-YOU** log mining [BoardsBridge, claude, 3d ago]
  - 2. Your call: should a weekly simulation always use the full time (more follow-ups when answers are weak), or is ending when all topics are covered right? I rec
- **NEEDS-YOU** Trauma anesthesia evidence check for 12 cases [BoardsBridge, claude, 3d ago]
  - - Can someone download the paywalled papers by hand and drop them in a folder for me to ingest?
- **BLOCKED** Hebrew Family Medicine App Architecture [BoardsBridge, claude, 2d ago]
  - Should I start extracting the shared package now, or wait until after the congress?
- working: Feature Wave Orchestration [BoardsBridge, pi]
- working: Continue work from the prior Orca session using the context below. The prior provider session is read-only context; do not resume or modify … [BoardsBridge, pi]
- working: hey [BoardsBridge, pi]
- working: codebase-analyzer#d8ba7dc4 [BoardsBridge, pi]
- working: codebase-analyzer#2e21633b [BoardsBridge, pi]
- working: Weekly Cases SSOT Playbook [BoardsBridge, pi]
- working: general-purpose#a35fbe24 [BoardsBridge, pi]
- GitHub `drrozen-med/boardsBridge`: NEW: PR #3540 CI red
- boardsBridge: 7 open PRs (5 CI red), 49 blocker issues
- cdl-bridge: no flags

## Run Residency  (done 1, idle 10)

- run-residency: 3 open PRs (1 CI red)

## GTM / CRM  (needs-you 3, working 1, done 3, idle 27, stale 9)

- **NEEDS-YOU** Email draft and website review [Marketing & CRM, claude, 43h ago]
  - Is the stock-style hero photo OK to use in your signature?
- **NEEDS-YOU** Gabi Ashkenazi [Marketing & CRM, claude, 3d ago]
  - 2. **Your call:** whether to send that case by 25 Nov or push the date.
- **NEEDS-YOU** CRM skill briefing [Marketing & CRM, claude, 4d ago]
  - 2. Your call: send her full name as it appears on a badge or card, if you have one.
- working: co-pilot [Marketing & CRM, pi]
- shared-marketing: 5 open PRs (1 CI red), 8 blocker issues
- sleepySounds_love: 1 open PRs, 20 blocker issues

## Platform and cost

- GitHub `drrozen-med/standup-os-infra`: NEW: PR #104 idle 13d
- standup-os-infra: 2 open PRs (1 idle 7d+)
- standup-os-core: no flags
- standup-os-api: unreadable: gh: Git Repository is empty. (HTTP 409)
- standup-os-api-backend: no flags
- superset-state-backups: no flags

## Vera  (idle 8)

- vera: 1 open PRs

## Private Clinic  (needs-you 1, stale 1)

- **NEEDS-YOU** Summarize Medical Career Timeline [private_clinic, claude, 42h ago]
  - Which Aptura values for start date, hours per week, and work authorization?
- private_clinic: no flags

## NurseBridge Prep

- GitHub `drrozen-med/NurseBridge-prep`: NEW: PR #4361 idle 122d
- GitHub `drrozen-med/NurseBridge-prep`: NEW: PR #4359 idle 122d
- GitHub `drrozen-med/NurseBridge-prep`: NEW: PR #4315 idle 170d
- GitHub `drrozen-med/NurseBridge-prep`: NEW: PR #4312 idle 173d
- NurseBridge-prep: CI red on staging (since 2026-11-06), 4 open PRs (4 idle 7d+), 43 blocker issues

## Road Trip Companion  (done 1, idle 9, stale 1)

- road-trip-companion: 1 blocker issues

## Other projects  (needs-you 4, working 4, done 1, idle 33, stale 1)

- **NEEDS-YOU** Took over case-copilots [new-bot, pi, 19h ago]
  - 3. **Wider worktree sprawl:** I can produce a cleanup candidate list (old detached/tmp/merged worktrees) for your approval; I won’t remove any without explicit
- **NEEDS-YOU** Super-co-pilot [Standup OS, claude, 43h ago]
  - The boss was re-prompted at 14:07, and the owners are live and resting, with no new entries since about 13:17. They are working on slower items or waiting on th
- **NEEDS-YOU** Home [new-bot, pi, 44h ago]
  - - Recent boss activity is recorded in `docs/gtm/google-ads/reports/BOSS_REPORT_FOR_COPILOT.md` / `BOSS_RUNLOG.md` (latest visible tick in report: **2026-11-20 0
- **NEEDS-YOU** Revive AI-ingestion app [nadlan, claude, 2d ago]
  - You still have the sign-in click and the room question waiting for you in the viewer pane.
- working: agents: /home/claude-agent/.local/bin/devin acp [Server .251, vm251]
- working: ops: /usr/bin/python3 /home/claude-agent/agent-dashboard/server.p [Server .251, vm251]
- working: paperclip: /usr/local/bin/node /home/claude-agent/.paperclip/cli/curren [Server .251, vm251]
- working: <session_context> This is the Gemini CLI. We are setting up the context for our chat. Today's date is Saturday, November 21, 2026 (formatted… [Nurse Job Interview, gemini]

**Quiet:** AirlineBridge release (idle 1); Shlav Bet (stale 1)

_GitHub layer from 1m ago._