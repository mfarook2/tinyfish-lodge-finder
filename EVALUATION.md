# Evaluation

What I measured while building Lodge Finder on TinyFish's Agent API, what changed between versions, and what I would feed back as product input. Everything here comes from runs on 4 December 2026 against live public booking pages, 2 agents at a time.

## Goal

Could web agents reliably give a small tour operator a comparable price list across lodges that have no API — at a cost and speed that beats doing it by hand — and what does it take to get there?

## Iterations

| # | Change | Lodges | Outcome | Steps | Time | Cost |
|---|---|---|---|---:|---:|---:|
| 1 | All runs sent at once; agents use each date picker; 9-night March trip | 10 | 2 finished (49 and 33 steps). 8 cut off by the app's 480 s timeout — at least 4 never left TinyFish's queue | — | 8 min+ | — |
| 2 | Queue-aware runner (2 at a time) + per-run `max_steps` | 3 | All 3 refused at start: account not enabled for custom max steps. Nothing charged | 0 | 2 s | $0 |
| 3 | Refused settings dropped automatically; **dates in the NightsBridge link** | 3 | 3/3 priced | 11 | 1 min 46 s | ≈ $0.18 |
| 4 | Same, remaining lodges | 7 | 7/7 returned prices, but 3 lodges priced for 1 adult, sold-out rooms listed as available, one price unreadable | 110 | 7 min 46 s | ≈ $1.76 |
| 5 | Price for the trip's adults; skip sold-out rooms; dates in Benson links; trip totals in code | 10 | 9/10 priced. Lukimbi failed (43 steps). One Tintswalo price read from the wrong line | 147 | 11 min 18 s | ≈ $2.35 |
| 6 | Lukimbi removed; Benson told to use only the "2 Adults" line; currency cleaned; diagnostics | 9 | Current version | | | |

Cost is TinyFish steps × $0.016.

## Accuracy

Four prices were checked by hand against the lodges' own pages for the same dates and matched: Elephant Plains (Honeymoon Suite, R22,700 per night), Africa on Foot (R12,710 per night for 2 guests), Garonga (MCH Camp, ZAR 38,450 per night for 2 adults), Pondoro (ZAR 49,200 for 2 nights).

The errors found were all about **which number on the page** the agent reported, not about reading it:

- "From" prices on room cards are often for 1 adult or are the lowest rate, not the price for the group.
- Sold-out rooms still show a "From" price (Garonga showed 2 sold-out rooms that the agent listed as available).
- Single-occupancy rate plans sit next to double rates (Pondoro).
- The same booking system words prices differently per lodge ("/ Night" at Garonga, "/ For 2 Nights" at Tintswalo).

Each was fixed with one explicit instruction in the goal and a field in the output schema (`priced_for_guests`, `basis_type`), with the arithmetic moved into code.

## What worked well

- **Goals in plain English were enough.** No selectors, no scripts; one set of steps per booking system covers six lodges.
- **Structured output.** With `output_schema`, every completed run returned parseable JSON.
- **Dated links cut steps the most.** NightsBridge lodges went from 33–49 steps (date picker) to 3–8 once the dates were in the link. Finding the link parameters took a few minutes per booking system in a browser.
- **Clear failures.** Refused settings, invalid keys and agent give-ups came back with readable messages and categories.
- **Live browser view per run** made it fast to see where an agent got stuck.

## Friction and suggestions

Each point is what I observed, then what would have helped.

1. **Start-up time per run.** Runs waited about 35–37 s between being sent and starting, even when the account had a free slot; the first pair in one search waited about 100 s. In the 10-lodge run, waiting to start added up to about 4.5 of the 11 minutes.
   *Suggestion:* document expected start-up time, and expose the reason a run is `PENDING` (queued behind the account limit vs starting a browser).

2. **Concurrency limit is not visible to the API.** I inferred a limit of 2 from behaviour. Runs over the limit queue silently (by design, no 429), which is friendly but made my first version time out.
   *Suggestion:* return the account's concurrency limit and current usage (a header or an account endpoint), or a queue position on `PENDING` runs.

3. **Plan-gated settings.** `agent_config.max_steps` was refused with a clear message ("not enabled for custom max steps"). `max_duration_seconds` was accepted, but runs of 257 s and 261 s were observed with a 240 s cap.
   *Suggestion:* list in the docs which `agent_config` options each plan supports, and whether the duration cap is enforced.

4. **Step actions are free text only.** To count clicks, typing and scrolls I classify each step's `action` sentence with keywords.
   *Suggestion:* add an action type (click, type, navigate, scroll, extract) to each step. It would make cost and loop analysis straightforward for every customer.

5. **Shape of `result`.** The app searches the `result` object recursively for the expected JSON, because I could not find the exact wrapper documented.
   *Suggestion:* a documented example of `result` for a run that used `output_schema`.

6. **Cost per run.** Cost has to be calculated from `num_of_steps`.
   *Suggestion:* return the billed amount per run.

7. **Expiring links.** Recording links expire after about 15 minutes, which makes it hard to keep evidence of a run in a saved report.
   *Suggestion:* a way to fetch a fresh link later by `run_id`, or a longer-lived option.

8. **Reusable site recipes.** Many sites share the same third-party engine (six of these lodges use NightsBridge). The most valuable artefact of this project is the per-engine steps and dated-link format.
   *Suggestion:* a way to save and share goal "recipes" per site or engine, so the second customer on NightsBridge starts where the first finished.

## Lessons for similar use cases

- Look for a deep link with the inputs in the URL before writing any agent steps. It was the biggest single saving in steps, time and cost.
- Write steps per underlying engine, not per site.
- Ask the agent to report what the page says (basis, guest count, rate name) and do calculations in code.
- Keep only as many runs in flight as the account allows, and time out from when a run starts.
- Measure every run. Most of the improvements above came from reading step counts and step logs, not from guessing.

## Open questions

- Would a warm browser pool or a different `browser_profile` reduce the ~36 s start-up?
- How far does accuracy hold across a larger set of lodges and engines?
- Would trade-rate portals behind operator logins (credential vault) be as reliable as public pages?
