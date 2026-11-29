## Outcome

A private-beta parent can start a paid subscription when pricing ships: one "Subscribe" CTA on `/start/trial` (the future paywall) opens a Paddle checkout, the family's entitlement is recorded server-side, and the parent can cancel or resume from Settings — with no billing state smuggled into `family_members` and no silent charge while the beta is free. Shipping this completes the revenue loop that #767 (pricing story) and #768 (funnel analytics) only prepare.

## Why / evidence (verified 2026-11-09)

- #767 locks the contract: private beta is free, no card, no trial; `/start/trial` becomes the paywall; `startTrial` is implemented or deleted (never left unused); the Settings billing card ships in the same PR as checkout. Today none of that is implemented: `getPaddleCheckoutConfig` (`src/lib/paddle.functions.ts:11`) has zero callers and `startTrial` (`src/lib/onboarding.functions.ts:68-78`) has zero callers, so `profiles.trial_started_at` is written by nothing.
- There is no entitlement model anywhere: no `subscriptions`/`entitlements` table in the Neon schema docs, no `entitlement` field on the family, and no server-side gate. The only "account" surface is #759 (Settings account section), which has no billing card.
- The Paddle webhook route exists but nothing can start a subscription, so revenue is currently $0 and unmeasurable.
- #768 ships funnel events but no subscription-lifecycle events, so even a working checkout could not be measured (tracked separately).

## Source of truth

Canonical SSOTs (routing: `docs/ssot/README.md`):
- `docs/FEATURE_SSOT.md` §"Beta Pricing And Paywall" (written by #767 — this issue is blocked on that section landing)
- `docs/ssot/platform/INFRASTRUCTURE_AND_SECRETS.md` §3 (Doppler `sleepysounds`, secrets handling)
- `docs/backend-ownership/NEON_SCHEMA.md` (schema discipline, migrations)
- `docs/ssot/privacy/DATA_LIFECYCLE_AND_PRIVACY.md` §14 (billing data, subprocessors)
- `docs/PAIRING_AND_REPO_BOUNDARY_SSOT.md` (entitlement must not be smuggled into `family_members`)

## Decisions locked

- Paddle is the processor (already wired in `paddle.functions.ts`); no new vendor.
- Entitlement lives in a dedicated Neon table `subscriptions` (family-scoped, RLS per #750), never in `family_members` or `profiles`.
- While `isFreeBeta` is true (per #767's `BETA_PRICING`), checkout is **not** reachable: the Subscribe CTA renders disabled with the beta copy; flipping `isFreeBeta` to false is a single config change that also enables the webhook handler and the Settings billing card.
- Webhook is the source of truth for entitlement state (idempotent on Paddle event id); the client never asserts "paid" from a redirect.
- Cancel/resume are self-serve from Settings and call Paddle's API; the local row mirrors Paddle's state, never the other way.
- No card data, no raw Paddle payloads, and no child/family IDs reach PostHog/Sentry (extends #768's forbidden-property list).
- Secrets (`PADDLE_API_KEY`, `PADDLE_WEBHOOK_SECRET`) come from Doppler `sleepysounds/prd` per #774; no hand-made `.env`.

## Scope

- In: `src/lib/pricing.ts` consumer gate (from #767), `src/lib/paddle.functions.ts` (wire checkout config + start subscription), new `services/sleepy-backend` (or Neon-backed server function) subscription endpoints + webhook handler, `subscriptions` Neon migration + RLS, `/start/trial` paywall CTA, Settings billing card (status, cancel, resume, manage), `src/lib/subscription.*.test.ts`, PostHog events `parent_funnel.subscription_started`, `..._cancelled`, `..._resumed` (allowlisted, no PII).
- Out: pricing copy (owned by #767), funnel step events (owned by #768), App Store/Play in-app purchase (out of scope — web checkout only for beta), dunning/email (future), refunds/disputes handling (future issue).

## Acceptance criteria

- [ ] Blocked on #767's §"Beta Pricing And Paywall" landing; this issue is not started before that merges.
- [ ] With `isFreeBeta=true`, the Subscribe CTA is disabled and no checkout can be initiated (test + manual).
- [ ] With `isFreeBeta=false` in a staging config, a test family completes Paddle checkout (sandbox) and the `subscriptions` row transitions `pending → active` via webhook, with idempotent replay (second webhook = no duplicate).
- [ ] Settings billing card shows status and offers cancel/resume; cancel sets `cancel_at_period_end=true` and the row mirrors it; resume reverses it.
- [ ] Entitlement gate: a server function refuses a paid-only action for a family whose `subscriptions.status != active` (test).
- [ ] No `family_id`/`child_id`/card data in PostHog or Sentry payloads (extends #768 redaction eval).
- [ ] Migration is reversible and RLS-tested (family A cannot read family B's subscription).
- [ ] Proof artifact: deploy SHA, API URL, migration version, redacted family id, Paddle sandbox transaction id.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
