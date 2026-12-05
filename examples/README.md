# Examples

**`run-2026-12-04-cli-output.txt`** — command-line output of a real search on 4 December 2026 (10–12 Feb 2027, 2 adults, 2 agents at a time). Live-view links are replaced with `<link>` because they expire, and local paths are shortened.

This run used an earlier version that still included Lukimbi Safari Lodge (it could not set the dates and was later removed) and read one Tintswalo price from the "1 adult" line (fixed since). It predates the Performance tab, so it has no diagnostics section; current versions also save an HTML report with results and performance together.

Run your own with `python cli.py --checkin 2027-02-10 --checkout 2027-02-12 --adults 2`, or without a key using `TINYFISH_MOCK=1`.
