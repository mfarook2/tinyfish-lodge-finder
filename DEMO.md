# Demo walkthrough (about 5 minutes)

A full search of 9 lodges takes about 10 minutes at 2 runs at a time, so the live part uses 3 lodges and a saved report covers the rest.

**Before:** `python app.py` running, one finished 9-lodge search open in a second tab, its HTML report saved.

## 1. The problem — 30 s

A tour operator gets "Greater Kruger, 10–12 February, 2 adults". Today that means opening each lodge's booking page, entering dates, copying prices: 30–60 minutes per request. No shared API, four different booking systems.

## 2. Start a search — 1 min

On http://localhost:8000 pick 10–12 Feb 2027, 2 adults, and three lodges with different booking systems: **Elephant Plains** (NightsBridge), **Pondoro** (SiteMinder), **Garonga** (Benson). Click **Search lodges**.

Point out: one TinyFish agent per lodge, plain-English goals, read-only rules (no logins, no forms, no personal details).

## 3. Watch it run — 1 min

- Statuses move from *waiting* → *in TinyFish queue* → *running* → result.
- Open a **live view** link to watch an agent on the booking page.
- Each link already contains the dates, so the agent goes straight to the results.

## 4. Results — 1 min

- **Cheapest per lodge:** trip total for 2 adults, worked out in code from what each page shows.
- **All rooms:** price exactly as shown, what it covers, number of guests, flags for anything not comparable.
- Downloads: HTML report, rooms CSV, performance CSV, JSON.

## 5. Performance & diagnostics — 1 min

Switch to the finished 9-lodge search:

- Timeline: grey (waiting to start, ~36 s each) vs green (agent working).
- Steps, clicks, repeats, cost per lodge and per booking system.
- Open one lodge's run details: step log, the exact goal, settings sent, links.
- Tuning hints, then **Past searches** to compare versions.

## 6. What was learned — 30 s

- Dates in the link: 33–49 steps → 3–8.
- Accuracy problems were about which number the agent picked, fixed with explicit instructions and arithmetic in code.
- Biggest remaining time cost is start-up per run; more concurrent runs would cut a 9-lodge search to about half.

See [EVALUATION.md](EVALUATION.md) for the numbers.
