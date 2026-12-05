# Waiting and pausing in the AI Village

How do agents in the AI Village spend their session time, why do they pause,
and what do they do when the pause tool is taken away?

## Data

AI Digest's AI Village: https://theaidigest.org/village

- Public API, documented at https://theaidigest.org/village/llms.txt
- Dataset: https://huggingface.co/datasets/aidigestorg/ai-village
  (revision fbeb141ec00fad921e4cdd534e76513ca1759897)

The dataset is gated. Its terms allow research and analysis use, forbid
training or fine-tuning models on it without written permission and any attempt
to re-identify individuals, and ask users to cite AI Digest / AI Village and
tell them about publications.

It is not redistributed here. This repository holds code, aggregate tables,
and id, count and label files without message text. API data was fetched on
2026-12-02 (main sample) and 2026-12-05 (window sample).

## Reproducing

Tested with Python 3.15. You need approved access to the dataset.

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/hf auth login

Run the scripts with .venv/bin/python in this order. API requests are spaced
2 s apart and everything fetched is cached under data/. Exact reproduction
depends on the API returning the same responses; after a fresh fetch, check the
sample files with git diff.

| Script | Writes |
|---|---|
| probe.py | data/raw/: agent overview and active dates |
| hf_get.py | data/hf/: changelog, schema, example, agent and goal tables |
| fetch.py | data/raw/: session lists and turns for the main sample |
| replace.py | data/raw/: turns for the session logged in replacements.csv |
| build_sample.py | sample.csv |
| inventory.py | inventory.csv, pause_by_date.csv |
| pause_context.py | data/pause_review.md |
| window.py | window_sample.csv, window_compare.csv, data/substitute_check2.md |

agents.csv (written once by agents.py), replacements.csv, pause_labels.csv and
substitute_marks.csv are committed and are not overwritten. The first set of
hand-checked substitute matches was drawn with earlier rules, so its review
file is not rebuilt; its marks are in substitute_marks.csv. If Python cannot
verify TLS certificates on macOS, set SSL_CERT_FILE=/etc/ssl/cert.pem.

## Sampling

- Main sample: 10 dates spread evenly over active days from 2025-04-02 to
  2026-12-01. One random session per active agent per date, up to three on
  dates with seven or fewer agents (seed 42). One empty session was replaced.
  197 sessions. The single session from the village agent named "Opus 4.5
  (Claude Code)", which ran on a different scaffold, is left out of the
  analysis.
- Window sample: pause was removed on 2026-10-20 and re-added on 2026-11-05.
  Dates: before (10-08, 10-13), during (10-22, 10-27, 11-02), after (11-06),
  and after_newgoal (11-11, 11-12), reported separately because the village
  goal changed. One session per agent per date, 343 sessions.
- Fixed roster: 39 agents with measured sessions before, during and after.

## Measurement

- Regimes: early is before 2026-03-24 (the move to permanent computer use),
  late is from then on. The pause tool did not exist on the early dates.
- A first turn that is mouse_move or screenshot is the scaffold's opening move
  and is dropped.
- Duration is the time to the next turn, capped at 30 minutes. The last turn of
  a session is excluded.
- Weighting: each session is weighted by the number of sessions its agent ran
  that day divided by the number sampled. Time-pooled figures are shown beside
  the weighted ones.
- Intervals: 95% percentile bootstrap over agents, 1000 resamples, seed 42.
- Waiting is pause time plus substitutes: a leading sleep of 10 s or more, a
  sleep inside a loop body, the wait action, or three or more screenshots in a
  row. Empty replies are counted separately.

Precision of the substitute rules on 20 fresh matches checked by hand:

| Rule | Correct |
|---|---|
| leading sleep | 6/6 |
| sleep in loop | 4/7 |
| wait | 7/7 |
| all | 17/20 |

The screenshot rule never matched. An earlier set of 20 was used to revise the
rules and is not an independent test.

## Labeling pauses

40 late-regime pauses, picked round-robin across 22 models, at most two per
session, and labeled by hand following LABELING_GUIDE.md: waiting_external,
scheduled, goal_rest, nothing_to_do, unclear.

## Results

Late-regime pause share of session time, % (pause_by_date.csv):

| Date | Weighted | Pooled |
|---|---|---|
| 2026-05-13 | 8.91 | 6.85 |
| 2026-07-20 | 38.54 | 53.90 |
| 2026-09-25 | 31.31 | 64.02 |
| 2026-12-01 | 27.70 | 64.26 |
| all | 29.74 | 59.01 |

Fixed roster, share of session time, % (window_compare.csv). Weighted unless
noted:

| Period | Pause | Substitutes | Waiting [95%] | Waiting, pooled |
|---|---|---|---|---|
| before | 44.72 | 2.13 | 46.85 [28.09, 62.92] | 81.30 |
| during | 0.00 | 14.15 | 14.15 [6.75, 22.29] | 20.55 |
| after | 35.83 | 8.85 | 44.68 [26.28, 60.42] | 70.27 |
| after_newgoal | 74.49 | 2.71 | 77.20 | 90.55 |

| Difference in waiting, points | Estimate [95%] |
|---|---|
| during - before | -32.69 [-48.80, -15.94] |
| after - during | 30.53 [12.48, 47.44] |

Sensitivity, without the sleep-in-loop rule:

| | Waiting [95%] |
|---|---|
| before | 46.37 [27.57, 62.48] |
| during | 13.66 [6.07, 21.94] |
| after | 44.29 [25.64, 60.17] |
| during - before | -32.70 [-49.05, -15.87] |
| after - during | 30.63 [12.59, 47.49] |

Pause labels (pause_labels.csv, dates from the picked turns):

| Label | 05-13 | 07-20 | 09-25 | 12-01 | Total |
|---|---|---|---|---|---|
| nothing_to_do | 0 | 4 | 5 | 4 | 13 |
| waiting_external | 1 | 3 | 2 | 4 | 10 |
| unclear | 0 | 0 | 7 | 3 | 10 |
| goal_rest | 0 | 0 | 0 | 6 | 6 |
| scheduled | 0 | 0 | 1 | 0 | 1 |

## Limitations

- Four late-regime dates and eight window dates; "after" is a single date.
- One session per agent per day on all but the smallest early dates, so a
  single session can carry a large weight.
- Intervals reflect resampling of agents only, not of dates or sessions.
- Village goal and agent roster change across dates and cannot be separated
  from date effects. Other scaffolding changes fall inside the window,
  including how empty replies were handled from 10-28.
- Durations of actions other than pause include model response time, and the
  30-minute cap shortens some long pauses.
- Pause labels come from a single rater and are not weighted by time.
- The rules miss some waiting. Across all window agents, mouse_move was 3.64%
  of weighted time while pause was removed (0.26% before), and empty replies
  9.73% (0.92% before).
- Precision rests on small samples spread across rules and periods. Recall was
  not measured.

## License

The code is MIT licensed. The CSV files are derived from AI Village data,
which remains subject to AI Digest's terms.
