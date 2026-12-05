# Lodge Finder

**Live room availability and prices for 9 safari lodges in South Africa's Greater Kruger area, read from each lodge's own public booking page by [TinyFish](https://tinyfish.ai) web agents running in parallel.**

![Lodge Finder demo: 10 lodges searched by TinyFish agents, cheapest room per lodge, every room](docs/media/demo.gif)

<sub>20-second cut of a 16-minute run, recorded on an earlier version (10 lodges). [MP4](docs/media/demo.mp4)</sub>

---

## The problem

A small safari tour operator gets a request: *"Greater Kruger, 10–12 February, 2 adults."* To quote it, someone opens 8–10 lodge websites one at a time, enters the dates into each booking page, and copies prices into a spreadsheet — 30 to 60 minutes per request.

These lodges have no shared API. They use at least four different booking systems (NightsBridge, SiteMinder, Benson, ResRequest), each with its own date picker, room cards and price wording ("From R12,710", "Lowest rate for 1 adult … / Night", "for 2 Nights").

### Where the idea came from

TinyFish's [Google Hotels customer story](https://www.tinyfish.ai/customers/google-hotels-japan) shows web agents turning the public booking pages of small, independent hotels — properties with no API or channel connection — into structured availability and prices for a travel search engine.

Lodge Finder applies the same pattern to a different customer: an **independent tour operator** quoting a safari trip. Instead of listing properties for travellers, it answers one operator question — *"which lodges in this area have rooms for these dates, and what will this trip cost?"* — across lodges that share no API and use four different booking systems.

This project is independent and not affiliated with TinyFish, Google or any lodge named here.

## What it does

Enter dates and number of adults once. The app starts one TinyFish agent per lodge, a few at a time. Each agent opens the lodge's public booking page, reads every available room and the price for that number of adults, and returns structured JSON. The app then:

- works out a **trip total** per room — only when the page makes the basis clear (per room per night, total stay, per person) and the price is for the right number of adults; anything else is flagged, not guessed
- shows the **cheapest room per lodge**, then every room
- records **how each run performed** — queue wait, agent time, steps, clicks, failures, cost — with tuning hints
- saves a self-contained **HTML report** plus CSV and JSON

Agents only read public pages. They never log in, enter personal details, add rooms to a booking or send an enquiry, and no lodge was contacted.

## Results from a real run

4 December 2026 · 10–12 Feb 2027 · 2 adults · 2 agents at a time ([full output](examples/run-2026-12-04-cli-output.txt))

| Lodge | Cheapest room | Trip total (2 nights) | Steps |
|---|---|---:|---:|
| Africa on Foot | Hardekool Family Chalet | ZAR 25,420 | 6 |
| Umlani Bushcamp | Hut 1 Rhino – Eco Hut | ZAR 35,700 | 6 |
| Elephant Plains Game Lodge | Honeymoon Suite | ZAR 45,400 | 8 |
| Senalala Safari Lodge | King Chalet | ZAR 45,996 | 8 |
| Pondoro Game Lodge | Hardekool Chalet | ZAR 49,200 | 4 |
| Nkorho Bush Lodge | Standard Chalet | ZAR 55,780 | 8 |
| Inyati Game Lodge | Family Chalet | ZAR 74,000 | 7 |
| Garonga Safari Camp | MCH Camp | ZAR 76,900 | 29 |

**9 of 10 lodges priced · 147 agent steps · ≈ $2.35 · 11 min 18 s** (about 4.5 minutes of that was TinyFish start-up, ~36 s per run, with 2 runs at a time). Four prices were checked by hand against the lodges' pages and matched.

That run used an earlier version that still included a tenth lodge (Lukimbi, which failed) and read one Tintswalo price incorrectly; both are fixed in this version — see [EVALUATION.md](EVALUATION.md).

## Quick start

Python 3.9+.

```bash
git clone https://github.com/mfarook2/tinyfish-lodge-finder.git
cd tinyfish-lodge-finder
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then put your key from agent.tinyfish.ai/api-keys in .env
```

**Web app** (runs on your machine only):

```bash
python app.py                   # open http://localhost:8000
```

**Command line:**

```bash
python cli.py --list
python cli.py --checkin 2027-02-10 --checkout 2027-02-12 --adults 2
python cli.py --checkin 2027-02-10 --checkout 2027-02-12 --lodges pondoro,elephant-plains   # cheaper first try
```

**Without an API key** — fake runs, clearly labelled MOCK DATA:

```bash
TINYFISH_MOCK=1 python app.py
```

Reports are saved in `reports/`: `…html` (results + performance in one file), `…-rooms.csv`, `…-performance.csv`, `…json`.

## How it works

```
trip request ──► one TinyFish agent per lodge (N at a time) ──► JSON per lodge ──► trip totals ──► results + diagnostics
```

- **Dates go in the booking link** for all 9 lodges, so no agent has to use a date picker. This was the single biggest improvement: 33–49 steps per lodge down to 3–8.
- **One goal per booking system**, not per lodge: plain-English steps plus read-only rules, and a JSON `output_schema`.
- **Queue-aware runner:** only N runs at TinyFish at once; timeouts count from when the agent starts, not from when it was sent.
- **Settings the account refuses** (for example a custom step limit) are dropped automatically and noted in the report.

Details, including every TinyFish API call and field used: **[DESIGN.md](DESIGN.md)**. What I measured and learned: **[EVALUATION.md](EVALUATION.md)**. A 5-minute walkthrough: **[DEMO.md](DEMO.md)**.

## Performance & diagnostics

Each search has a **Performance & diagnostics** tab (and the same section in the saved report):

- latency: queue wait and agent time from TinyFish's own timestamps, time to first action, API call times
- agent behaviour: steps, clicks, typing, scrolls, waits, repeated actions (loops), failed steps, slowest steps, full step log
- result quality: comparable prices and why others are not, whether the page's dates match the request
- cost per lodge, per comparable price and per booking system
- a queue-vs-running timeline, a breakdown by booking system, and generated tuning hints
- **Past searches** to compare runs after changing prompts or settings

## Configuration

Set in `.env` or the shell (see [.env.example](.env.example)):

| Variable | Default | |
|---|---|---|
| `TINYFISH_API_KEY` | — | required |
| `TINYFISH_MAX_CONCURRENT` | 2 | agents at once; set to your plan's limit |
| `TINYFISH_MAX_STEPS` | 30 | per-run step cap (dropped automatically if your plan refuses it) |
| `TINYFISH_MAX_RUN_SECONDS` | 240 | per-run time cap |
| `TINYFISH_PRICE_PER_STEP` | 0.016 | cost estimate only |
| `TINYFISH_MOCK` | 0 | 1 = fake runs |

Lodges live in [`lodges.yaml`](lodges.yaml). To add one, check by hand that its booking page shows prices without a login or enquiry form, then add it with one of the existing booking systems.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q          # offline: no API key, no network
```

## Responsible use

- Public booking pages only, at the volume of a person checking a few dates. No logins, no personal data, nothing submitted.
- Prices are copied as each lodge shows them and may change; check the lodge before quoting.
- Not affiliated with, or endorsed by, any lodge or booking-system provider named here.

## Repo layout

```
app.py, cli.py            web app and command line (same search code)
lodges.yaml               the 9 lodges and their booking links
lodgefinder/
  tinyfish.py             TinyFish REST client (3 calls)
  search.py               goals, output schema, runner, prices and trip totals
  diagnostics.py          latency, step and quality metrics, tuning hints
  report.py               HTML / CSV / JSON reports, search history
  mock.py                 fake client for tests and demos without a key
templates/                web pages and report
tests/                    offline tests (run in GitHub Actions)
examples/                 output from a real run
```

## Licence

MIT
