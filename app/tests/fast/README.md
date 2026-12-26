# Fast DJ tests (three tiers)

One measurement used to be a real-time hour of Firefox plus 30 minutes of trance (`tests/lagscope`,
`tests/perf/perf.sh`): about two hours before anything was known, and with player and browser on one host
it never saw a network starve. These three tiers answer the same questions faster. One command each,
with `FAST_HOST=<user@host>` set (a Docker host with a player's data folder, `SRC_DATA`).

| tier | what | wall clock (2026-12-23, host load 13-19 on 4 cores from other jobs) | command |
|---|---|---|---|
| 0 | plan 20 sets, judge the plans (no audio) | ~2.5 min (20 plans, 2 at a time) | `bash app/tests/fast/tier0.sh [--only goloco,hiphop]` |
| 1 | every mix of 3 plans rendered offline by the real engine, lagscope's analysis | see "Tier 1" below | `bash app/tests/fast/tier1.sh [tier0.json] [--sets ...]` |
| 2 | ~15 min of a set in a browser over a throttled link | 15-16 min per link profile | `bash app/tests/fast/tier2.sh [mbit:rtt:jitter ...]` |

Everything heavy runs in throwaway containers on the test host (`djpro-fast0-*`, `djpro-fast1-*`,
`djpro-fast2-*`, at most 2 CPUs each, tier 1 at most 3 at once); the PC only drives. Tier 1 and 2 refuse to
start between minute :50 and :00 (tier 2 starts a profile only before :35 and stops it by :48).
`IGNORE_COOLDOWN=1` overrides.

## The library they plan on

`tier0.sh` makes a frozen copy of the test player's dbs once (`/tmp/djpro-fast/data` on the host: sqlite backup
from `SRC_DATA`, the source opened read-only, plus the stems manifest). Every later run of every
worktree plans on that same copy, so a "before" and an "after" differ only by code. `FRESH=1 bash tier0.sh`
copies again (then the before numbers must be made again too).

## Tier 0: the plans (`plan_check.py`)

The planner as the player runs it (keywords, no LLM, the learner from the copy), fixed seeds and
`PYTHONHASHSEED=0`, the path polish bounded by its passes only (`REFINE_SECONDS` off: on a loaded host it
stops early and the same seed plans another set), 20 sets
(`SETS`: go loco x2, techno, hard techno x2, trance x2, deep house dinner, house, hip hop x2, rnb, hardcore x2,
pop, dnb, lounge, 80s, industrial, warm-up). Per set:

| column | meaning | threshold (breach = exit 1) |
|---|---|---|
| start | first track's `play_from` against its first downbeat, in beats | <= 8 beats (the listener: "starting your DJ set half way a song") |
| dry/h | hard switches (cut, drop_in, chop) with nothing on the outgoing sounding into the switch: no transition `fx`, no transition effect or trick on the outgoing, no effect/trick of the track whose span (beats + tail) still covers the last half beat before `mix_out`, no tool/carpet/perc layer | <= 2 per hour (the listener: "transition just cut away the music") |
| lvl mixes | mixes whose `critic.level_faults` (= `levels.checks`, lagscope's level rule on the measured per-beat bands) fail | <= 1 per set |
| vocal | most beats of vocal over vocal in one mix (stems pass `vocal_activity`, or a `vocals`/`vocal_activity` field in the analysis when a build adds one); `n/a` when either track's vocals are unknown | <= 4 beats (one bar: a pickup) |
| variety 6 | distinct techniques in the first 6 mixes | >= 2 calm (dinner, lounge, rnb, warm-up), >= 3 club and hot |
| moves/h | effects + tricks + layers + jumps + key moves per hour | calm 0-30, club 2-90, hot (go loco, hard techno, hardcore, hip hop party, peak) 6-120 |

The table lives in `THRESHOLDS` in `plan_check.py`. Exit 2: a set could not be planned. Output: `tier0.md`, and
`tier0.json` with every plan (tier 1 renders those).

Limits: it judges the plan, not the sound. The level model is the planner's own (the planner already avoids
what it predicts), so `lvl` is nearly always 0; tier 1 measures what is heard. Vocal activity exists for 495 of
2513 tracks (none of the hip hop crate), hence `n/a` there.

## Tier 1: the mixes, offline (`bundle.py`, `render.py`, `offline.js`)

1. `bundle.py` (host container, NAS read-only): for each mix of the chosen plans, the two plan entries, the
   tracks' files as the player streams them, their analyses (`/api/dj/tracks/<id>`), layer sources and the
   stems hooks. `--pairs-from report.json ...` takes the pairs of real-time lagscope reports instead, each from
   the stored plan that ran (validation).
2. `render.py` (djpro-audit-runner: Chromium + numpy + scipy): per mix a fresh page on `http://127.0.0.1`
   (a secure origin: AudioWorklets on) served from the bundle by a local server inside the container. The page
   loads the player's own scripts (`dj_core.js` ... `dj_keys.js`, as `view.html`), lagscope's `probe.js`, and
   `offline.js`, which swaps the engine's AudioContext for an **OfflineAudioContext** and drives it with
   `suspend()`/`resume()`: 6 render quanta (16 ms) per step, the engine's `tick()` every 25 ms of context time
   (the engine's ticker replaced through `root.__djFastTicker`, the one marked test hook in `dj_engine.js`
   `start()`), the clock held while a fetch or a decode is under way. Track A starts 10 s before its planned
   mix (as `lagscope --replay`), the run ends 8 s after the mix.
3. The probe's recording (per-deck raw and post-fader taps, master, the tick log) goes through
   `lagscope.save` + `lagscope.analyze_run` unchanged: kick offsets per deck against track templates, drift,
   mix-made level steps and bass steps, holes, clicks, bass clash, master gaps, the same pass rule.
   Each track's samples come from the page's own decode (48 kHz). Kick templates are cached between runs in
   `/tmp/djpro-fast/cache` (keyed by track, beats and the code of `kicktime.py` + `analysis.py`).

Output: `tier1.md` (per mix: pass, kick median/max, mix step range, bass step, holes, clash, clicks, reasons;
per set: pass/fail counts; with `--pairs-from` the agreement with real time) and `tier1.json`.
Exit 1: a mix fails; 2: a mix could not be measured.

What tier 1 cannot see: the network (the clock waits for loads: tier 2's job), main-thread or audio-thread
starvation in a real browser (likewise), Firefox's decoder (it renders in Chromium), and state carried from
earlier mixes of the set (each mix starts fresh, as lagscope's replay). Its verdicts do not depend on the host's
load: the offline clock waits.

Speed: the render itself runs at ~1x real time per shard under the host load of 2026-12-23 (load 13-19 on 4
cores) and 3-4x when the host is quieter (47 s of a mix in 12 s at load 13); decoding a new track ~1 s; the
analysis 5-8 s per mix once templates are cached (first sight of a track adds ~3 s). the second host (`EXTRA_SHARDS`)
is wired in but only useful for a handful of mixes: the bundle must go through the PC (0.25 MB/s measured).

## Tier 2: the network (`shaper.py`, `tier2.sh`, `tier2_events.py`)

The worktree's own player (`PLAYER_SCRIPT`, its own data copy) behind `shaper.py`, a
TCP proxy on the host's loopback that gives both directions half the RTT plus jitter and the way down one
shared bottleneck (as one home uplink). lagscope (Firefox by default; Chromium otherwise) plays the first `MINUTES` (15) of `PLAN`
("techno set 1h go loco") through it without skipping. Profiles (default): `10:60:15` (10 Mbit/s, 60 ms RTT,
15 ms jitter) and `4:80:20`.

lagscope blocks the page's event posts, so `tier2_events.py` re-makes the view's `starve` and `gap` dj_events
from the probe's tick log exactly as `dj_view.js` `watchSound` makes them (audio clock behind the wall clock by
> 50 ms in one 100 ms step; main thread away > 350 ms; one event per 5 s). Reported with lagscope's own
acceptance of the mixes in the window, its stalls, starved sound (digital zero while heard) and master gaps,
and the stream's Mbit/s. Exit 0 only with no starve, no gap and every mix passing.

## Results at base 73be00f (2026-12-23, the "before")

Wall clock: tier 0 81-148 s; tier 1 36 mixes in 641 s and 66 mixes in 918 s with 3 renders of 2 CPUs
(before the 1-CPU cap: expect about twice that now); tier 2 1101 s for one profile (15 min play + analysis).

**Tier 0** (deterministic plans): 15 of 20 sets breach. start: 11 sets open 64-318 beats into the first song
(go loco 128, techno 318, hardcore 128-256); dry hard switches: go loco 9.8-11.7/h, hard techno 13.6-16.6/h,
industrial 19.9/h, hardcore 5.5-9.8/h (max 2); levels.checks: 0-1 faulty mixes per set; vocal over vocal
unknown for trance, hip hop, rnb, hardcore (no vocal curves), 0 beats where known.

**Tier 1**: go loco 21 mixes 18 pass (fails: loop_blend hole 6 beats, spinback +3.4 dB step, bass_swap +9.1 dB
bass step); trance 10 mixes 8 pass (2 bass_swaps with 11-12 ms flam); hip hop 35 mixes 29 pass (first run, plan
with the time-limited polish): scratch_in +5.4 dB / +19.5 dB bass step, 2 bass_swaps off by 12-44 ms, a cut with a
silence gap.

**Tier 2** (10 Mbit/s, 60 ms, 15 ms jitter, Firefox, go loco): 7 starve events (60-195 ms, 688 ms in all) in
17 min, 0 gaps; lagscope's own sound checks saw 0 starved, 0 stalls (as on the listener's listen: 14 starves that
lagscope never saw); 4 of 5 mixes pass. Not yet separated from CPU load (host load 13-20): a control run with
`1000:0:0` (no shaping) tells network from CPU. The 4 Mbit/s profile was not run (host overloaded).

## Validation of tier 1 against real time

The pairs of the real-time runs `f-goloco-v7` (Firefox, build 73be00f) and `f-trance-v6` (Firefox, 9082441),
each taken from the stored plan that ran (all 36 found), rendered by tier 1 at 73be00f:
**34 of 36 agree on pass/fail.** All 21 of go loco v7 agree, including its 3 fails with the same reasons and
numbers (hole 1 beat; chop -3.9 vs -4.2 dB step, -7.7 vs -7.6 dB bass step; bass_swap +9.2 vs +9.1 dB bass step).
The 2 that differ are trance v6 breakdown_swaps that failed on a bass clash at 9082441; 73be00f has fe07f44
("a breakdown swap hands the lows over"), which fixes exactly that, so tier 1 at its own build would be the
fair check (not run). The v6 go loco runs (f-, q-) were not rendered.
