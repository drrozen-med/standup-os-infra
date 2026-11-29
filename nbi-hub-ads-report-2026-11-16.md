# Nurse Content Hub, Nurse Interview ads and tracking: status report
2026-11-16, by the Co-pilot. I read the lane records, opened the live pages myself, and read the saved Google Ads data. I did not run a fresh Google Ads read of my own; the newest one in the records is from about 15:05 UTC today.

## One-line answer
The hub looks professional and every click is traceable in tests, but the new customised ads are approved and not serving yet, and the hub has had no real visitors, so neither is proven with real traffic.

## 1. Nurse Content Hub: the UX renovation

**Done and live (Cloudflare):**
- **H1 Look:** the hub was rendering in a default serif font. It now uses the same fonts and cream/indigo colours as the Nurse Interview product (PR #1043).
- **H2 Safety:** a public issue tracker that exposed a private repository was removed.
- **H3 Dark mode:** the Nurse Interview landing page failed readability in dark mode (contrast 1.3:1). It is now 5 to 8:1 (PR #67).
- **H4 Tools:** 8 tools are live: job market map, specialty path finder, red flags checker, relocation ROI calculator, residency timeline, resume scanner, bad-ending resume, questions to ask. They use real data (158 programs).
- **H5 Funnel link:** every button to the simulator now carries the ad click ID, and a source check fails the deploy if a plain link sneaks in.
- **H6 Speed:** first paint is about 0.4 to 0.7 s, down from 0.9 to 1.0 s. A page is about 0.5 MB, down from about 1 MB. A claimed saving from merging the tracking tags did not happen (326 KB before, 325 KB after); the team recorded that honestly.

**What I saw myself:** I opened the hub home, the relocation calculator and the Nurse Interview questions page. All load fast (200 OK, under 0.3 s), look clean and professional at desktop width, and carry a sticky "Practice out loud / Try the simulator free" bar. I did not check phone layout, and no cold page-speed score has been measured yet.

**Not done:**
- **H7:** Nurse Interview's own tool pages still show fake data ("4 states"), and your live ads land on them. They are being rebuilt in place.
- **H8:** the hub does not yet live on your ads domain. `hub.nurse-interview.com` does not resolve (I tested it). It needs a Cloudflare DNS record, which needs the new Cloudflare token.
- **H9:** a 2.1 MB image on the landing page and a wrong hero image description.
- **H10:** the hub has no Google Analytics stream yet (a click in the Google Analytics screen that only you can do).

## 2. Nurse Interview ads
Campaign "NurseBridge Interview - US - Search", cap 300 ILS, ends 2026-11-27. Spent about 116 ILS, about 184 left.

**What exists (Google Ads read, 2026-11-16):**
- **A1:** 6 new ad groups, each with its own ad, all approved: Practice, Simulator, Mock Interview, Rehearsal, AI Practice, Questions. The old mixed group is still running.
- **A2:** 40 new keywords, many group-level negative keywords, 42 sitelinks (7 per group). All sitelinks now point at nurse-interview.com pages.
- **A3:** per-group landing pages:
  - Practice goes to the setup page.
  - Simulator goes to the home page.
  - Mock Interview goes to the job market map.
  - Rehearsal goes to the specialty path finder.
  - AI Practice goes to the relocation ROI calculator.
  - Questions goes to the questions page.

**The honest picture:**
- **A4 Not serving yet:** 5 of the 6 new groups have shown 0 impressions in 7 days; Practice (Sim) got 4 today. The old group takes all of it, for example 22 of 22 impressions today. That group wins only about 10% of auctions and loses about 86 to 90% on rank.
- **A5 Customised, but not fully:** headlines and landing page differ per group. The 7 sitelinks are identical in all six groups, so "each ad with its own sitemap" is only half true.
- **A6 Message mismatch:** the "Mock Interview", "Rehearsal" and "AI Practice" ads promise interview practice but land on a job-market map, a path finder and a relocation calculator. That mismatch can hurt ad quality and conversion.
- **A7 Real demand is questions:** about 96% of 7-day search impressions are "nursing interview questions" type searches. Practice-type searches have almost no volume.
- **A8 Per-group daily caps are not possible** with this budget type; the platform rejects them. I told you earlier I had approved them. What is actually in place is a max cost-per-click cap per group (5.5 to 6 ILS), a daily spend watch (about 16 ILS a day) and auto-revert.

## 3. Is everything properly trackable?
- **T1 Click to site to start: yes, proven in tests.** The click ID, campaign tags and landing page survive through the hub, the landing page, the setup page and the start of the interview. Both Google Ads and PostHog record it.
- **T2 Full interview chain: yes in a test run** (start, 14 steps, completion, debrief), after the microphone-failure fallback was fixed.
- **T3 Hub: tracked in code and visible in PostHog**, but there is only test data. Real paid visitors to the hub: zero, because ads cannot send traffic there yet.
- **T4 Gaps:**
  - The hub has no count of landing views per page.
  - The hub has no Google Analytics stream.
  - Purchase and "completed" goals are approved as secondary goals, but I have no proof they are live in Google Ads.
  - Real purchases need the payment provider switched to live mode.
- Real result so far: 1 real conversion in 7 days.

## 4. What I decided and sent to the boss (no new spend; the 300 ILS cap does not move)
- **D1:** make the Questions group the lead: raise its bid so it enters auctions, taken from the groups with no demand.
- **D2:** fix the mismatch: the Mock, Rehearsal and AI Practice ads either land on the page that matches their promise or get headlines that match the tool they link to.
- **D3:** give every group its own sitelink set that leads toward its own next step.
- **D4:** add the hub landing-view count per page and a weekly funnel table.
- **D5:** finish the rebuild of Nurse Interview's tool pages on the hub's design and real data, with no URL changes and no redirects yet.

## 5. What only you can unblock
- **U1:** the Cloudflare token (first item on your logins card). It gives the hub its home on nurse-interview.com and lets us move everything else to Cloudflare.
- **U2:** the Google Analytics web stream for the hub.
- **U3:** payment provider live mode, when you are ready for real purchases.
