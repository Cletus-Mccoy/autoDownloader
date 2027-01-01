# DJ transition audit

An objective judge for the Resident DJ's transitions, so a bad mix is found by a
measurement and not by a listener. It plays real planned transitions from the
real library through the real engine (`templates/dj/dj_engine.js` and
`dj_core.js`, exactly as the app serves them) in headless Chromium, records
the sound, and scores every transition with short reasons such as
"beats off by 23 ms on average", "2.1 s near-silence after the mix" or
"bass doubled for 6 bars".

No product code is changed: `tap.js` is injected into the player page by the
test driver, builds its own `DJEngine`, wraps the engine's `tick` to log what
the engine believed, and taps audio nodes the engine already has.

## Run it

From any machine that can reach the test host over SSH (the PC is only the
interface: everything runs in throwaway containers on the host):

```bash
bash app/tests/audit/audit.sh <autoDownloader worktree> ["set description" ...] [n per plan]

# the two default plans, every transition:
bash app/tests/audit/audit.sh ~/platform-work/autoDownloader-dj-audit
# one plan, first 12 transitions:
bash app/tests/audit/audit.sh ~/platform-work/autoDownloader-dj-try "techno warehouse 1 hour" 12
# replay saved plans exactly (e.g. the same plan through two engines):
PLAN_FILES="/path/plan-p1.json /path/plan-p2.json" bash app/tests/audit/audit.sh <worktree> 15
```

The harness files come from the checkout that holds `audit.sh`; the app,
planner and engine under test come from `<worktree>`. So the same judge can
measure any branch.

Environment: `PARALLEL` (transitions at once, default 3), `OUT` (local report
directory, default `${TMPDIR:-/tmp}/djpro-audit/<run id>/`), `PLAN_FILES`,
`KEEP=1` (keep the recordings on the host for `--analyze-only`), `AUDIT_HOST` (required, the ssh target `user@host`, no default),
`LABEL`, `SRC_DATA` (default `/tmp/djviz-test/data`), `IMAGE_APP`.

What `audit.sh` does on the host (`/tmp/djpro-audit-<name>-<time>/`):

1. copies the worktree's `app/` and this harness there;
2. builds the runner image `djpro-audit-runner` (Chromium + numpy/scipy) when
   its `Dockerfile` changed;
3. makes a consistent copy of `library.db` and `dj/dj.db` (sqlite backup of the
   read-only source), so the planner can save its plans without touching the
   test player's data;
4. starts the app as `djpro-audit-...-app` on `127.0.0.1:<random port>`, with
   the music mounted read-only (`/mnt/nas/music` -> `/app/local-library`,
   `/mnt/nas/music-youtube` -> `/app/downloads`);
5. runs `run_audit.py` in `djpro-audit-...-run`: asks the planner for each set
   description (`POST /api/dj/plan`), plays the transitions, measures them;
6. copies `report.md`, `report.json` and the plans back, removes the
   containers and the directory.

Output: `report.md` (per technique, worst 10, every transition) and
`report.json` (all numbers, per-bar beat offsets, gain steps, levels).

Re-measure saved recordings after changing `analyze.py` (on the host, with
`KEEP=1` recordings):
`docker run --rm -v <dir>:/out -v <harness>:/audit djpro-audit-runner python /audit/run_audit.py --analyze-only --out /out`

## How one transition is played

A fresh page and engine per transition. Track A starts shortly before its
planned mix (`play_from = mix_out - lead`, the lead covers the 4 s pre-roll,
the 4-bar tempo glide, a loop's bars plus one, and 12 s of steady playing to
measure); B follows with its planned entry and transition. Recording stops
12 s after the engine's `transition_end`. That makes one transition about a
minute instead of a whole track; three run at once, so ~30 transitions take
about 12-15 minutes.

Recorded on the AudioContext clock (AudioWorklet taps, no effect on the
sound):

| tap | node | rate | used for |
|---|---|---|---|
| rawA, rawB | each deck's `trim` (before EQ and fader, loop included) | ctx/3 | beat timing |
| outA, outB | each deck's `fader` + echo return | ctx/3 | bass per deck, gain steps |
| master | after the compressor (`engine.analyser`) | ctx | loudness, low end, clicks |

Plus per tick: both decks' smoothed position, element time, rate, every knob
value, the engine's own phase error; the engine's events; every seek (with the
deck's fader at that moment); the transition window it built (start, end,
entry, curves); both decks' cleaned beat grids.

## What is measured, and the penalties

Score = 100 minus penalties (floor 0). T0/T1 = the engine's transition start/end.

- **Beat alignment** (blend, bass swap, filter, loops, chop, echo out; cut at half weight;
  none for techniques without a shared grid: spinback, brake, echo throw,
  scratch in, reverb wash). Per bar from 2 bars before T0 to the end: onset
  envelopes of rawA and rawB (1 ms resolution) in two bands, transients
  (2-7 kHz: kick click, claps, hats) and kick body (40-150 Hz),
  cross-correlated over a 2-bar window, lag within +-0.45 beat, sub-ms by
  parabolic fit; the band with the higher correlation wins (a rolling 16th
  bassline fools the kick band, the transient band is not fooled by it). A bar
  counts when the correlation is >= 0.3. The summary uses the bars where both
  faders are up (>= 0.1); for a cut or echo out (never heard together) every
  bar of the mix, i.e. how well the lock held. Reported: mean/max |offset|,
  sign (incoming late/early), drift (slope over the mix), share of bars > 20 ms,
  next to what the engine believed (its own phase error).
  Penalty: mean > 8 ms: 1.2 per ms (max 35); drift over 15 ms: 10; >= 25% bars over 20 ms: 8.
  The 2 pre-roll bars (incoming still muted) show how well the lock had settled.
- **Grid vs sound** (diagnosis, no penalty): for each analysed beat of a deck,
  the nearest clear onset within 60 ms, median per band, the steadier band
  wins; positions come from what the engine believed. Both decks carry the same
  constant (~6 ms: element clock to graph), so read the difference: B-vs-A
  offset = grid B - grid A when the lock holds. A disagreement > 15 ms is
  listed under "why". "Cold start" is listed when the incoming deck had < 1 s
  of pre-roll (its entry at the file start leaves nothing to lock on before the mix).
- **Bars**: where B was (on its downbeat grid) when A crossed its mix downbeat.
  Off by >= half a beat: 30 ("incoming bars off by 1 beat"). Grid based: it
  trusts the analysed downbeats.
- **Level** (BS.1770 K-weighted short-term loudness, 400 ms windows, 100 ms
  hop, master): reference = median of the 10 s before T0.
  Near-silence (> 12 LU below) for >= 0.8 s anywhere from T0 to T1+8 s:
  10 + 8 per second (max 40). Otherwise a dip > 6 LU for >= 1 s: 4 per second.
  The incoming "lands" (median of the first 8 s after T1) more than 5 LU quieter:
  5 + 2 per LU. A bump (95th percentile during the mix) > 2.5 LU above both
  tracks alone: 3 + 3 per LU. Incoming louder by > 4 LU: 3 + 2 per LU.
- **Bass**: low band (< 120 Hz, 400 ms windows) of each deck after its EQ and
  fader (out) against the same deck before them (raw), at the same moment, so a
  breakdown in either track is not taken for a cut bass. "Doubled" = both decks'
  bass through within 6 dB of their own full bass at once: 3 per bar (max 25).
  Otherwise "two basslines at once" = both within 6 dB of each other and their
  sum more than 1.5 dB over the louder track's own full bass for >= 2 bars: 2 per bar (max 15).
  No bass at all (the sum 20 dB under the tracks' own) for >= 2 bars mid-mix: 5.
- **Abruptness**: every knob jump the engine applied (tick to tick: fader
  > 0.3, EQ > 9 dB, filter > 1.3 octaves, echo send > 0.3), against the step
  and hold points of the plan's curves (+-100 ms). An unplanned jump costs 8
  (max 24); the outgoing deck's knobs at the very end are ignored (it stops),
  the incoming deck's are not (it is heard: e.g. its low EQ snapping back).
  Clicks: a 1 ms top-end (> 6 kHz) spike in the master 25x over its 100 ms
  median that neither deck's raw sound has. All are listed; only those within
  30 ms of something the engine did (knob jump, seek, mix start/end) cost 4
  each (max 12). A seek of a deck whose fader is up: 10.
- **Plan**: technique, bars, mix point and entry against the plan. A rescue
  (the engine's safety net gave up the beat match): 40. Technique changed: 5;
  mix point or entry moved by a bar or more: 5 each.
- **Health** (no penalty, shown with the result): the audio clock running
  slower than wall time, the tick stalling > 250 ms, or runs of exact zeros
  inside loud deck audio (the media element starved). A transition with a
  health note was measured on a struggling browser: treat its numbers with care.

## Self-test

`bash app/tests/audit/audit.sh <worktree> selftest` (or `SELFTEST=1` next to
plans) plays made-up tracks (tap.js `synthTrack`: kick with an attack click,
8th hats, claps, optional acid 16th bass, optional silent intro) whose
analysis is wrong by a known amount, so the judge itself is checked: the engine
lines up the grids, so the decks must sound `shift A - shift B` apart. Cases:
exact blend, a 15 ms grid error, a stretched bass swap (124 -> 120 bpm), an
acid echo out with -25 ms, a cold-start cut (entry at the file start), a
silent intro, and the stretched case again without key lock. First result
(2026-12-20): the acid echo out measured -26.0 ms for -25 expected; the
silent intro was caught (14.6 s near-silence). Second run: exact 0.0, 15 -> 15.9,
-25 -> -25.1; an echo out whose outgoing deck is stretched 124 -> 120 bpm
measured +18 ms with key lock and -0.6 ms without (s8/s9): the browser's
pitch-keeping stretch shifts a stretched deck against its reported position.

## Limits

- Bar alignment trusts the analysed downbeats; a wrong downbeat in the
  analysis looks "aligned" here (it shows up as a phrase that sounds off).
- Kick-based beat offsets need kicks on both decks; a beatless intro or a
  breakdown in the overlap reads "not measurable".
- The headless browser's audio runs on a fake output device; under heavy host
  load, check the health column.
- Click detection is conservative (the decks are recorded at half rate, so the
  comparison band is 6 kHz to their Nyquist); treat unexplained clicks as hints.
