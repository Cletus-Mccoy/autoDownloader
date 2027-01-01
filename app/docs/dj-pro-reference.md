# What pro DJ sets measure: the reference numbers

Measured 2026-12-20 on recorded sets from the owner's own collection, to check the rulebook
(`app/scripts/dj/rulebook.py`, section "learned from pro sets") against what professionals
actually do. Only the knowledge is kept: no audio, no per-set data in the service. The
transition critic (`critic.py`) and the audit can use these numbers as targets.

| Style | Set | Length | Tempo |
|---|---|---|---|
| techno | DJ Rush live at Awakenings 2018 (Area Y) | 102 min | 134.3-134.8 BPM |
| hardcore | Thunderdome 25 years mix by DJ Promo | 55 min | 150-200 BPM, median 164 |
| industrial techno | Brutalismus 3000, "Goodbye Salo" reworked live set | 13 min | 150 BPM, constant |

No pro reference of this kind yet for house, minimal, disco or any other style. Since then the
measurement is in the repository (`app/scripts/dj/setstats.py`, run through
`python -m dj.tools.mix_ingest measure`), and what it gave for other genres, together with
transition skills per genre read from mixes with on-screen cues, is in
[dj-skills.md](dj-skills.md). The script that made the numbers below was a one-off; `setstats.py`
follows the same method and is the one to use for a new set.

## How it was measured

Plain numpy on the analysis building blocks of `app/scripts/dj/analysis.py`, in a throwaway
container (2 CPUs, nice 19):

1. Beats and downbeats with Beat This (the service's ONNX tracker) over the whole set, beats
   repaired and made into regular 4/4 bars the way the analysis does; every beat moved onto
   the kick attack of the low band (below 150 Hz, 1 ms steps).
2. Track changes: per bar a 48-band spectrum and a chroma vector; a change of track is where
   the 16 bars before and the 16 after (also 8 and 8, for short plays) are unlike each other
   but each alike within, and the bars after a candidate do not return to the earlier sound
   (that would be a breakdown); plus every tempo step of 5% or more between two stable
   tempo stretches (a DJ does not ride the pitch 5% inside one track).
3. Per change, the bars around it are fitted as `a * outgoing + c * incoming` (spectra of the
   two tracks' own bars before and after), in full band and in low, mid and high bands. From
   the incoming share per bar: where the mix starts (15%) and ends (85%), the length in bars,
   and the technique: **cut** (one bar or less), **bass swap** (the low band hands over within
   two bars while the rest overlaps longer), **filter** (the high band of the outgoing leaves
   4+ bars apart from its low band, in a mix of 8+ bars), else an **EQ blend**.
4. Context: bars without a kick (low-band onset strength under a quarter of the set's usual)
   inside the mix (**breakdown in the mix**) or just before it (**after a breakdown**).
5. Phrase: each track's 8-bar grid from where its timbre and level change; the low-band
   handover bar is "on the phrase" when it falls on that grid (exactly, or within one bar).
6. Tempo: line fits of the kick attacks over 8 bars before and after the mix.
7. Beat-match tightness, two ways: (a) the average kick attack in the overlap fitted as the
   outgoing's kick plus the incoming's shifted by 3-35 ms; a shift counts as a **flam** only
   when it fits clearly better (20% less error) than both kicks together; (b) the spread of
   the kick attacks around a straight grid in the overlap against the spread in either track
   alone: any beat-match error adds to it.

Doubts: track changes found blind (no track list); one change in four to six may be a section
change inside a track, or a slow blend may be missed. Lengths count from where the incoming
is first audible in the spectrum: a hi-hat intro under a full groove is heard later than it
starts, so long blends read a little short. The industrial set has only 5 transitions: a hint,
not a rule.

## The numbers

### Hardcore (Thunderdome 25 years mix, DJ Promo)

- **40 tracks an hour** (38 found); a track is heard **1.0 minute** (quartiles 0.6-1.4).
- Mix length in bars: **52% cuts** (a bar or less), 15% 5-16 bars, **33% 17 bars or more**
  (long bass swaps or filter blends, most over a breakdown).
- Technique: cut 52%, bass swap 33%, filter 10%, EQ blend 5%. 29% of the mixes run through
  or right after a breakdown.
- Phrase: the low-band handover sits on the outgoing's 8-bar grid in 73% (within a bar; 40%
  exactly; chance would be 37% and 12%). The downbeat stays on the one in 76%.
- Tempo: the tempo moves all the time (150-200 BPM across the hour). **56% of the changes are
  tempo steps over 3%**, the median step is 3.2%, one in ten is over 11%: these are made by
  cutting on the one into the new tempo, never by a long bend.
- Tightness: no flam in 7 of 9 measured overlaps; 2 showed a second attack 27 and 34 ms off
  (deliberate layering or a loose mix). The kick attacks in the overlaps spread 7.0 ms (RMS)
  around the grid against 6.3 ms in the tracks alone: **about 3 ms added**.

### Industrial techno (Brutalismus 3000 reworked live set)

- 5 transitions in 13 minutes (about 23 an hour; tracks 1-3 minutes, a live set of their own
  tracks). 3 are cuts on the one, 2 bass swaps of 9-10 bars; 3 of 5 run through or come right
  after a breakdown (beatless bars are 22% of the set). Tempo constant at 150 BPM, the
  downbeat always kept. Kick spread 6.6 ms in the overlaps against 6.0 ms alone.

### Techno (DJ Rush, Awakenings 2018)

- At least **18 tracks an hour** (31 changes found; long stretches of 9-14 minutes surely hide
  more, so this is a lower bound); a track is heard **1.9 minutes** (quartiles 0.6-4.6).
- Mix length: **47% cuts**, 11% 2-4 bars, only 5% 5-8 bars, 11% 9-16, **26% 17-32 bars**: the
  pro either cuts on the one or blends long, hardly ever the 8-bar mix in between.
- Technique: cut 47%, bass swap 21%, filter 16%, EQ blend 16%. 27% of the mixes run through or
  right after a breakdown (beatless bars are only 7% of the set).
- Phrase: the mix ends on the outgoing's 8-bar grid in 69% (within a bar); the downbeat stays
  on the one in 89%.
- Tempo: **one tempo all night**: 134.3 BPM for 70 minutes, then 134.8; no tempo step over 3%,
  the median step between tracks 0.06%.
- Tightness: no flam in 7 of 8 overlaps (one 35 ms); kick spread 5.3 ms in the overlaps against
  4.4 ms in the tracks alone: **about 3 ms added**, the same as the hardcore mix. The grid
  before the mix, carried on through it, still meets the incoming's kicks within 9 ms (median
  of 12; an upper bound, it includes the fit error over 16-32 bars).
- One DJ: DJ Rush is known for fast cutting between three decks. A long-blend techno DJ would
  show fewer cuts; take the cut share as the top of the range, the long blends as the floor.

## Ours against the pros

Our planner on the real library (neutral learner, seeds 1-3, `python -m dj.tools.plan_stats`
and the same counts per transition), before the changes:

| | Pros | Ours (before) |
|---|---|---|
| hardcore ("old hardcore gabber 1h") | 40 tracks/h, 1.0 min; 52% cuts, 33% bass swaps (a third 17+ bars) | 40 tracks/h, 1.5 min (78-102 s); chop 8 bars 97%, cut 3% |
| industrial ("industrial hard techno fast mixing 1h") | ~23/h live, 1.7 min; 3 of 5 cuts, 2 bass swaps of 9-10 bars over breakdowns | 41 tracks/h, 1.5 min; chop 8 bars 100% |
| techno ("techno warehouse 2h") | 18+ tracks/h, 1.9 min; 47% cuts, 26% 17-32 bars, 5% 5-8 bars; one tempo | 17 tracks/h, 3.7 min; chop 52%, bass swap 25%, loop blend 21%; 8 bars 60%, 16 bars 40% |

## What changed in the rulebook

**v8 (2026-12-23), replaces the cut shares below.** The owner heard a drop-in and a cut in a go loco
techno set as "the music cut away" and stopped the test. The measured shares stay here as data, but they
are no longer a target: `HARD_CUT_SHARE` and `TECHNO_PEAK_CUT_SHARE` are 0, the 1-bar bucket of
`planner.LENGTH_SHARES` is 0.10-0.12 (was the cut share), and a cut or drop-in is played only where it
lands (`critic.switch_lands`: the outgoing ends a phrase or plays its breakdown, the incoming starts on
its drop on the downbeat, energies and level match), at most `rulebook.HARD_SWITCH_HOUR_MAX` (2) an hour,
25 minutes apart, each with an effect leading in (`fx` lead-ins). Where no beat-matched mix fits, the way
out is an echo throw, reverb wash, echo out or spinback (`rulebook.EXITS`). Chops: hard techno only, last
in its order, at most `CHOP_HOUR_MAX` (3) an hour; techno has none.

- **Techno**: at the peak a cut on the phrase leads in 25% of the transitions
  (`TECHNO_PEAK_CUT_SHARE`); outside the peak techno keeps its long blends and no accents.
- **Hard techno / hardcore**: a cut on the phrase leads in 30% of the
  transitions even when a beat-matched move fits (`HARD_CUT_SHARE`; the pros cut half the
  time, kept lower until the critic can hear the drop it lands on). Bass swaps of 16 and 32
  bars join the moves (32 not at the peak), and learned lengths may now reach 32 bars.
  Chops stay first: the owner asked for continuous short in/out cutting in industrial techno.
- **Beat matching**: the target for the player is under 5 ms heard offset between the two
  kicks (`BEAT_MATCH_TARGET_MS`); the pros add about 3 ms of spread (`PRO_KICK_SPREAD_MS`)
  and show no flam in nearly every overlap. That is the number the audit should score against.
- **Pool**: recorded DJ sets and mixtapes (over 20 minutes, or named as a set, live set,
  mixtape or megamix, or in a set folder such as "Setjes in de mix") never enter the pool
  (`rulebook.is_dj_mix`): a 2-hour set is not a track.

After the changes (same texts and seeds): "old hardcore gabber 1h" cut 25%, chop 75%;
"industrial hard techno fast mixing 1h" cut 31%, chop 69%; "techno warehouse 2h" cut 17%,
chop 43%, bass swap 24%, loop blend 16%. Play times did not change (planner constants).

## Still apart, for the planner and the critic (not rulebook constants)

- **Long mixes are missing.** Pros put a quarter to a third of their mixes at 17-32 bars,
  mostly over a breakdown; our hard and techno plans have none over 16 bars (the 16/32-bar
  bass swaps are now allowed in hard techno but chop 8 fits first). The critic's breakdown
  moves are the place to bring them in: lead with a 16-32 bar bass swap where one track has a
  breakdown in the window.
- **No 8-bar habit.** Pros hardly mix in 5-8 bars (5% techno, 5% hardcore); 50-80% of ours are
  8 bars. Either a cut on the one or a long blend.
- **Play time.** Techno pros play a track about 2 minutes (quartiles 0.6-4.6), ours 3.7
  (`PLAY_PEAK_SECONDS` 180, `PLAY_CALM_SECONDS` 300); hardcore pros 1.0 minute (0.6-1.4),
  ours 1.5 (`PLAY_HARD_PEAK_SECONDS` 90 could be about 70).
- **Tempo.** Techno: one tempo for the night (within 0.5% over 100 minutes); the set-flow
  search could hold a techno set to steps under 1%. Hardcore: tempo steps over 3% are made by
  a cut (`HARD_MATCH_GAP`): applying that to the hard moves needs the set-flow search to count
  a hard-techno cut on the phrase as matched, else it trades the hottest peak tracks for close
  tempos (a planner test caught that).
- **Phrase.** The pro hands the bass over on the phrase (73% within a bar in hardcore, the
  mix ending on the phrase in 69% in techno) and keeps the downbeat on the one (76-100%).
