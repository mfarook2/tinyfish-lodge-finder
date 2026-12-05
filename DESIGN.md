# Design

How Lodge Finder is built, which TinyFish APIs it uses, and why it is built that way.

## Overview

```mermaid
flowchart LR
    A[Trip request<br/>dates, adults, lodges] --> B[Build one task per lodge<br/>booking link + goal]
    B --> C[Runner<br/>N runs at a time]
    C -->|POST run-async| T[(TinyFish<br/>web agents)]
    T -->|GET runs/id| C
    C --> D[Parse JSON per lodge<br/>normalise currency]
    D --> E[Trip totals<br/>cheapest per lodge]
    D --> F[Diagnostics<br/>latency, steps, quality, cost]
    E --> G[Web app / CLI]
    F --> G
    E --> H[Reports<br/>HTML, CSV, JSON]
    F --> H
```

| Module | Responsibility |
|---|---|
| `lodges.yaml` | The 9 lodges: name, area, booking system (`engine`), public booking URL with date placeholders |
| `lodgefinder/tinyfish.py` | REST client for the three TinyFish calls below; 429 back-off; typed errors |
| `lodgefinder/search.py` | Goal template and per-booking-system steps, `output_schema`, the runner, result parsing, currency, trip totals |
| `lodgefinder/diagnostics.py` | Per-lodge and per-search metrics and tuning hints |
| `lodgefinder/report.py` | HTML / CSV / JSON reports and search history |
| `lodgefinder/mock.py` | Fake client with realistic queueing, steps and timestamps (tests, demos without a key) |
| `app.py`, `cli.py` | Flask web app on localhost and a command line, both on the same search code |

## TinyFish APIs used

Only the **Agent API**, over plain REST (no SDK, so every call is visible). Every request sends the `X-API-Key` header.

| Call | Used for | Where |
|---|---|---|
| `POST https://agent.tinyfish.ai/v1/automation/run-async` | Start one agent run per lodge; returns a `run_id` immediately so runs can be managed in parallel | `TinyFishClient.start_run` |
| `GET https://agent.tinyfish.ai/v1/runs/{run_id}` | Poll status every 3 s (`screenshots=none&html=none` to keep responses small); one final fetch with `screenshots=url` for the step log | `TinyFishClient.get_run` |
| `POST https://agent.tinyfish.ai/v1/runs/{run_id}/cancel` | Stop a run that exceeds the app's safety timeout | `TinyFishClient.cancel_run` |

### Request fields sent (`run-async`)

| Field | Value | Why |
|---|---|---|
| `url` | The lodge's booking page **with the dates (and adults, where supported) already in the link** | Skips the date picker — the largest saving found |
| `goal` | Plain-English task: trip, steps for that booking system, read-only rules, JSON fields to return | See *Goals* below |
| `output_schema` | JSON Schema for `status`, `dates_shown`, `currency`, `rooms[]`, `notes` | Structured output; if refused, the app retries without it and relies on the goal |
| `browser_profile` | `"lite"` | Public pages, no bot protection seen |
| `agent_config` | `max_steps` (30), `max_duration_seconds` (240) | Stop stuck agents early. If the account refuses one of them, it is dropped for the rest of the search and recorded. On the test account `max_steps` was refused; `max_duration_seconds` was accepted, but runs of 257 s and 261 s were observed, so the app keeps its own timeout as well |
| `api_integration` | `"lodge-finder-demo"` | Identifies the integration |

### Response fields read (`GET /v1/runs/{id}`)

| Field | Used for |
|---|---|
| `status` (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`) | Run lifecycle: queued → running → done |
| `result` | The agent's JSON answer (searched recursively, because the wrapper shape can vary) |
| `num_of_steps` | Cost estimate and diagnostics |
| `streaming_url` | "Live view / browser view" link per lodge |
| `created_at`, `started_at`, `finished_at` | Queue wait and agent time, more exact than polling |
| `steps[]` (`timestamp`, `action`, `duration`, `status`, `screenshot`) | Step log; clicks, scrolls, waits etc. are counted by classifying the free-text `action` |
| `error` (`code`, `category`, `message`) | Failure reason; `SYSTEM_FAILURE` / `AGENT_FAILURE` / `BILLING_FAILURE` give different hints |
| `profile_hint` | Shown if TinyFish suggests a bot challenge or login wall |
| `video_url` | Recording link (expires after about 15 minutes) |

Not used yet: the synchronous and streaming run endpoints, Search, Fetch and Browser APIs, browser profiles, proxies and the credential vault. See *Next steps*.

Docs: [run-async](https://docs.tinyfish.ai/api-reference/automation/start-automation-asynchronously.md) · [get run](https://docs.tinyfish.ai/api-reference/runs/get-run-by-id.md) · [concurrency](https://docs.tinyfish.ai/examples/bulk-requests-sync)

## Run lifecycle

```mermaid
stateDiagram-v2
    [*] --> waiting: lodge selected
    waiting --> queued: slot free → POST run-async
    queued --> running: status RUNNING
    queued --> failed: still PENDING after 20 min → cancel
    running --> done: COMPLETED + JSON found
    running --> failed: FAILED / no JSON / over time limit → cancel
    done --> [*]
    failed --> [*]
```

- **waiting** is held in this app, not at TinyFish. TinyFish queues runs beyond an account's concurrency limit instead of rejecting them, so sending everything at once only moves the wait into TinyFish's queue and, in the first version, caused timeouts. The runner keeps at most `TINYFISH_MAX_CONCURRENT` runs at TinyFish.
- **The safety timeout counts from `running`**, never from when the run was sent, so queue time cannot cause a timeout.
- **Slowest booking systems are sent first** (Benson, then SiteMinder, then NightsBridge), so the search does not end waiting on one slow lodge.
- **Refused settings:** a 4xx mentioning steps, duration or schema drops that setting for this and later lodges and retries (up to 4 times). Recorded in `settings.refused_by_account`.

## Goals

One goal template, plus a short block of steps per booking system — not per lodge. Six of the nine lodges share NightsBridge, so one set of steps covers them all.

**Rules every agent gets:** read public pages only; never log in, type personal details, add a room or submit a form; reject cookie banners; skip sold-out rooms and rates too small for the group; report the price for the trip's number of adults; return `date_restriction` for minimum-stay or closed-date rules (try once more at most); copy prices exactly and never calculate; stop as soon as the results are read.

| Booking system | Lodges | Dates in the link | What the agent does | Steps (measured) |
|---|---|---|---|---|
| NightsBridge | Elephant Plains, Inyati, Nkorho, Umlani, Africa on Foot, Senalala | `?startdate=YYYY-MM-DD&nights=N` | Wait for results; open each room's "View rates and book" list (inline, no booking) and read the "*N* Guests" daily rate | 6–8 |
| SiteMinder | Pondoro | `check_in_date`, `check_out_date`, `number_adults` | Read each room and rate plan that allows *N* guests (prices are for the whole stay) | 4 |
| Benson | Garonga, Tintswalo | `arrivalDate`, `departureDate`, `numberOfAdults` | Skip sold-out rooms; "Show Rates"; read only the "*N* Adults" line | 28–29 |

How the dated links were found: by opening each booking page in a browser and reading which URL parameters its script reads (NightsBridge, Benson) or trying the parameters it uses (SiteMinder). ResRequest's widget (Lukimbi) also reads dates from the URL but needs internal property and rate IDs it caches in the browser, so Lukimbi was dropped rather than relying on a fragile link.

## Output and prices

The agent returns, per room: `room_name`, `rate_name`, `price_text` (exactly as shown), `price_amount` (number), `basis_type` (`per_room_per_night`, `per_room_total_stay`, `per_person_per_night`, `per_person_total_stay`, `not_stated`), `price_basis` (the page's words), `priced_for_guests`, `max_guests`, `notes`.

**Trip total** is worked out by this code, never by the agent:

| Basis | Trip total | Condition |
|---|---|---|
| per room per night | amount × nights | priced for the trip's adults |
| per room total stay | amount | priced for the trip's adults |
| per person per night | amount × adults × nights | — |
| per person total stay | amount × adults | — |
| not stated / wrong guest count | none — the row is flagged | — |

Currency is normalised in code (`R`, `ZAR`, `ZAR (R)` → `ZAR`), with a fallback to the symbol in the price text. **Cheapest per lodge** is the lowest trip total among that lodge's rooms.

Outcomes: `available`, `no_availability`, `date_restriction`, `no_public_availability` (enquiry form only), `could_not_complete`.

## Diagnostics

Worked out after each run from TinyFish's response plus the app's own timings (`diagnostics.py`):

- **Latency:** queue wait (`started_at − created_at`), agent time (`finished_at − started_at`), time to first action, time on steps vs between steps, API call times (start and each status check).
- **Behaviour:** steps by type (click, type, scroll, navigate, wait, read, other — classified from the action text), repeated identical actions back to back (loops), failed steps, three slowest steps.
- **Quality:** rooms, comparable prices and why the rest are not, whether `dates_shown` matches the request, whether the schema was used.
- **Cost:** steps × price per step, per lodge, per comparable price, per booking system.
- **Search level:** timeline, waiting share of slot time, slot use, rough total time at 4 or 8 runs at a time, breakdown by booking system, generated hints.

All of it is in the Performance tab, the HTML report, `…-performance.csv` and the JSON.

## Responsible use

Public pages only, one read per lodge per search, no logins, no personal data, nothing submitted. Prices are shown as each lodge displays them with a "check before quoting" note.

## Testing

`pytest -q` runs offline against the mock client: every lodge link and goal is filled in; dates are in every link; currency normalisation; trip-total rules; JSON extraction from different wrappers; action classification; an end-to-end mock search with queueing; slowest-first ordering; and dropping a setting the account refuses. GitHub Actions runs them on Python 3.9 and 3.12.

## Limitations

- Prices are the lodges' public rack rates, not the trade (net) rates tour operators actually pay.
- The lodge list is hand-picked and checked by hand; booking pages change.
- Step counts per action type depend on the wording of each step's free-text action.
- Browser-view, recording and screenshot links expire.

## Next steps

| Idea | TinyFish feature |
|---|---|
| Find lodges with public booking pages in a region automatically | Search API, Fetch API |
| Operator-owned trade-rate portals (each operator connects their own logins) | Credential vault, browser profiles |
| Re-check availability for saved quotes on a schedule | Same Agent API calls, run on a timer |
| Stream progress instead of polling | `run-sse` endpoint |
