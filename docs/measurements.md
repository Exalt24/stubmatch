# Measurements

Every figure here was produced by a command in this repo on invented or generated data, and is reproduced by that command. Machine: Windows AMD64, Python 3.13.14, scipy 1.18.1, Tesseract 5.4.

## OCR (`python tools/ocr_measure.py`)

The sample schedule (7 trips) and statement (13 lines) are drawn with Pillow in DejaVu Sans at 12, 16 and 24 pixels on an off-white page with Gaussian noise (sigma 8 of 255), 5 noise seeds per size, review threshold 70. A trip or pay line counts as recovered only if it equals the true one exactly. "Told" means the line went to the review list or a parser or statement check failed; "silent" means it parsed with no warning and was still wrong.

Seeds 11 to 15, the ones the repair rules and the scaling size were developed against:

| | 12 px | 16 px | 24 px | all | told | silent |
| --- | --- | --- | --- | --- | --- | --- |
| trips | 17 of 35 | 35 of 35 | 35 of 35 | 87 of 105 (82.9%) | 18 | 0 |
| pay lines | 63 of 65 | 65 of 65 | 61 of 65 | 189 of 195 (96.9%) | 6 | 0 |

Seeds 21 to 25, held out (not looked at while choosing the rules; they did show one silent error early on, a lost trip header that merged two trips, which is why a trip with an unread line is now an error):

| | 12 px | 16 px | 24 px | all | told | silent |
| --- | --- | --- | --- | --- | --- | --- |
| trips | 13 of 35 | 31 of 35 | 35 of 35 | 79 of 105 (75.2%) | 26 | 0 |
| pay lines | 65 of 65 | 65 of 65 | 62 of 65 | 192 of 195 (98.5%) | 3 | 0 |

Threshold sweep on seeds 11 to 15 (`--sweep`): at 0 (no review step) 88 trips and 190 lines, at 60 88 and 189, at 70 87 and 189, at 90 21 trips and 185 lines, at 95 no trips and 1 line. Silent errors were 0 at every threshold. So 70 costs one trip and one line against no threshold on these pictures: it is a margin, not an accuracy gain.

What fails (`--failures` lists every item): mostly 12 px schedule lines where noise added or dropped a character the repair cannot fix (a date read as `O2MAR`, a registration as `NSOILK`) or damaged a trip header in 3 or more places (`TR1LOOS`). Each of those lines went to the review list, and a trip containing one is reported as unreadable instead of parsed. In the held-out set the 3 failed pay lines were all one 24 px per diem line (TR1001) sent to review. The pilot id and fleet name in the header are not repaired.

## Bidding optimizer (`python tools/bid_bench.py`)

Agreement: 300 generated instances of 12 to 18 open trips each gave the same best value as an exhaustive search over every subset, with no rule broken; 299 of them picked 2 or more trips.

| open trips | usual limits (85 h credit, 10 h rest, 10 days off) | loose limits (140 h credit, 4 h rest, no days off) |
| --- | --- | --- |
| 100 | 0.02 s, 8 picked | 0.01 s, 14 picked |
| 400 | 0.26 s, 7 picked | 0.10 s, 11 picked |
| 1,000 | 0.53 s, 10 picked | 0.39 s, 13 picked |
| 2,000 | 1.35 s, 9 picked | 1.49 s, 14 picked |

All were proven optimal (no time limit hit). Swaps: on 100 generated pairs of pilots (60 open trips a month, weights changed after the award), a swap that helps both existed for 7 pairs, and every roster after a swap passed the independent rule check. The first one, seed 280: pilot A held 7 trips and B held 7, one swap was applied, A's value went 26768 to 27161 and B's 24944 to 25249.

## Offline calendar (`python tools/pwa_check.py`)

Headless Chromium through Playwright: load once, wait until the page sets `data-offline-ready` (the worker has cached every file), set the context offline, read `navigator.onLine` (false), reload. The worker had cached `/`, `index.html`, `schedule.json`, the manifest and both icons. After the offline reload the page showed 7 trip sections, 31 calendar days and 2 layover hotels; a new tab opened offline showed 31 days; the cached `schedule.json` read back 7 trips; a fetch of a file that was never cached failed. The run prints `OFFLINE CHECK: PASS` and saves `docs/offline-calendar.png`.

## Model reader

Tests: `tests/test_llm.py` against `tests/fake_llm.py`, 41 tests (see [design-notes.md](design-notes.md) for the checks). Live run (`python tools/llm_live.py`, one run, invented data only): `data/schedule_messy.txt` to `openai/gpt-oss-120b` on api.groq.com, 3.5 s, `read by: llm`, complete, 7 of 7 trips and the header equal to the answer key. An earlier attempt with a different default model got HTTP 404 and the fallback put all 35 lines on the review list.
