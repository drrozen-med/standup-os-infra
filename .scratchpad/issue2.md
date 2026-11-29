## Outcome

Revenue is measurable from the first paid cohort: every subscription state change (started, activated, cancelled, resumed, churned) is captured as an allowlisted PostHog event with a stable cohort key, so beta→paid conversion, churn, and MRR can be computed without PII and without guessing from Paddle's dashboard. This closes the measurement gap left by #768 (setup funnel only) and by the checkout issue (which ships the events' producers).

## Why / evidence (verified 2026-11-09)

- #768 ships `parent_funnel.*` events for the setup funnel but explicitly scopes out subscription lifecycle ("Out: PostHog dashboards/insights UI… marketing/landing page events"). There is no issue anywhere for subscription conversion/churn/MRR — searched issues and PRs (no `conversion`, `churn`, `MRR`, `subscription_started` results).
- The PostHog gate (`scripts/check-posthog-and-evals.mjs`) enforces "every taxonomy event must be emitted at runtime" and forbids child/family IDs globally, so a new event family must be added to the taxonomy with the same discipline or it will fail CI.
- Without this, the first paid cohort cannot be attributed to a funnel step or a cohort, and pricing experiments (future) have no measurement baseline.

## Source of truth

Canonical SSOTs (routing: `docs/ssot/README.md`):
- `docs/backend-ownership/POSTHOG_AND_EVALS.md` + `docs/backend-ownership/posthog-taxonomy.json` + `docs/backend-ownership/sleep-data-evals.json`
- `docs/backend-ownership/QUALITY_GATES.md`
- `docs/ssot/privacy/DATA_LIFECYCLE_AND_PRIVACY.md`
- #767 §"Beta Pricing And Paywall" (cohort definition, `flow_version`)
- #768 (event naming convention, forbidden-property list, gate extension pattern)

## Decisions locked

- Event family is `parent_subscription.*` (mirroring `parent_funnel.*` and backend `sleepy_*`), owner `parent_web` for client captures and `backend` for webhook-driven captures.
- Cohort key is a hashed, non-reversible family bucket (`cohort_week` = ISO week of first pairing completion), never a raw family id; this is the only cross-event join key allowed.
- State transitions are captured on the server (webhook handler), not the client, so they cannot be spoofed or dropped by ad blockers; the client captures only `parent_subscription.checkout_opened` (intent) and `parent_subscription.checkout_closed` (abandon).
- MRR is never sent as an event property; it is derived in PostHog from `parent_subscription.activated` + `plan` + `interval` properties. Plan/interval are an allowlisted enum, not free text.
- No child id, family id, email, card data, or raw Paddle payload in any property (extends #768's `globallyForbiddenPropertyNames`).
- Taxonomy version bumps to `sleepy-and-parent-taxonomy.v3` (v2 = #768's funnel events) and the gate scans both client and backend capture sites.

## Scope

- In: taxonomy entries + docs for `parent_subscription.checkout_opened`, `..._checkout_closed`, `..._started` (Paddle checkout created), `..._activated`, `..._cancelled`, `..._resumed`, `..._churned`, `..._payment_failed`; `src/lib/subscription-analytics.ts` (allowlisted wrapper); webhook handler capture sites; `scripts/check-posthog-and-evals.mjs` extractor extension for the new capture sites; PostHog dashboard/insight definitions (as code or documented manual steps); `src/lib/subscription-analytics.test.ts`.
- Out: pricing copy (#767), checkout implementation (the checkout issue), dunning, refunds, tax/compliance reporting, marketing-site events.

## Acceptance criteria

- [ ] Blocked on #767 (cohort definition) and on the checkout issue (event producers); taxonomy + gate can land first.
- [ ] All 8 events present in `posthog-taxonomy.json` with required/optional/forbidden properties; gate passes (`npm run backend:posthog-evals`).
- [ ] `globallyForbiddenPropertyNames` still passes with the new events (no new forbidden property leaks).
- [ ] A sandbox subscription run produces exactly one `activated` event and re-running the webhook produces zero additional events (idempotency).
- [ ] A documented PostHog insight computes conversion rate (activated / onboarding_completed) and 30-day churn from these events, with a screenshot attached.
- [ ] Redaction test asserts no family/child/card property survives.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
