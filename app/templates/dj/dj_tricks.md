# dj_tricks.js: performance tricks

Scratches, loop rolls, vocal chops, acapella layers, in-track tricks and FX,
played on exact AudioContext times. Own code, no third-party parts. Served as
`/dj/assets/dj_tricks.js` (global `DJTricks`). The planner (`scripts/dj/tricks.py`)
decides where they go; the engine only plays what the plan says.

## Wiring (once per deck)

```js
const ins = DJTricks.createInsert(ctx);   // neutral when idle
deckSource.connect(ins.input);            // the stretch deck (or any deck source)
ins.output.connect(trim);                 // the rest of the strip: trim -> EQ -> hp -> lp -> fader
const deck = {
  insert: ins,
  src: audioBuffer,                       // the decoded track, or a part of it: {channels, sampleRate, from}
                                          // (from = file sample of channels[c][0]; outside the part it reads silence)
  sourceTimeAt: t => stretch.sourceTimeAt(t),      // file second heard at context time t
  contextTimeAt: f => stretch.contextTimeAt(f),    // context time of file second f
  bpm: currentTempo,                      // the deck's tempo now (update it on tempo changes)
};
```

The insert holds: `gate` (gain: gater, slip ducks), `low` (low shelf 200 Hz, dB:
bass kill), `hp` / `lp` (filter dips), `flanger`, `dry` (send tap) and `overlay`
(where rendered tricks are summed in, after the gate). Do not automate these
yourself; tricks give them their idle values back when they end or `stop()`.

## Playing the plan

```js
// transition tricks: plan.tracks[i].transition.tricks[] (beats of the transition)
for (const t of tr.tricks || []) {
  const d = t.deck === 'in' ? deckIn : deckOut;        // whose audio
  const dest = t.deck === 'in' && t.at_beat < dropBeatOfFader ? deckOut.insert.overlay : undefined;
  handles.push(DJTricks.performPlanned(ctx, t, d, beat => beatWall(beat), { dest, hookSrc }));
}
// in-track tricks: plan.tracks[i].tricks[] (file seconds of that track)
for (const t of track.tricks || []) handles.push(DJTricks.performPlanned(ctx, t, deckOfTrack, null, {}));
```

The plan has exactly these two fields: `track.tricks` (in a track: `name`, `at` file
second, `bar`, `beat`, `beats`, `land`, `big`, `bpm`, `why` + perform's params) and
`transition.tricks` (on a transition: `name`, `deck`, `at_beat`, `beats`, `drop_beat`
+ params). Both come from one planner step (`tricks.place_tricks`, rulebook section
8c) with one spacing. performPlanned ignores `bar`, `beat`, `big`, `why`. There is no
`track.accents` any more; the critic's old names map as eq_kill -> `bass_kill`,
riser -> `noise_riser`, scratch -> `scratch_fill`.

- `beatWall(beat)`: context time of beat `beat` of the transition, counted from its
  first downbeat (the same count as `fxSpec`'s beats; negative = before it).
- `dest`: an incoming-deck trick heard before the incoming fader opens (a scratch
  of its first word over the outgoing's last beats) must go to an audible channel:
  pass the outgoing deck's `insert.overlay`.
- `hookSrc`: when `t.hook.file` exists, the decoded hook file (fetch it ahead);
  otherwise the hook is read from the track itself (`t.hook.start..end`).
- A null result means "cannot play here" (no sample found, deck not playing):
  just skip it. Handles: `{name, start, end, stop(t)}`; call `stop(now)` on skip,
  stop or re-plan. A rewind handle has `restartAt`: seek the deck to `t.restart`
  at that time.
- Schedule at least ~100 ms ahead (the render takes a few ms per beat).
- `scratch_in` (technique): `fx.pattern` and `fx.scratch_beats` now reach
  `fxSpec`; `fxScratch` renders them with DJTricks when this file is loaded.

## Any trick by name

`DJTricks.perform(ctx, name, deck, when, params)` (`DJTricks.TRICK_NAMES`):

| name | what | main params (defaults) |
|---|---|---|
| scratch | a sample scratched over the mix (no duck) | beats 2, pattern 'baby' or routine `[[name, beats], ...]`, cue or find `[from, to]`, sampleLen, level; maxOpen, human, seed, relDb (below) |
| scratch_fill | the deck's own next word scratched in its place (slip) | beats 4, pattern transformer+flare; maxOpen, human, seed, relDb |
| juggle | two copies of the break juggled on the grid (slip) | pattern double/stutter/build/spin or slots, bars 2 |
| backspin_in | the deck spun back by hand into silence on the drop | beats 1, peak 4.5, holdBeats 1 |
| loop_roll | 1 -> 1/2 -> 1/4 -> 1/8 beat repeats, HP 20 Hz -> 2 kHz, +1.5 dB, released on `drop` (slip) | bars 1, drop, sizes, stageBeats, gapBeats, hpTo, liftDb |
| pitch_roll | loop roll rising up to +12 st | pitchUp 12 |
| vocal_chop | hook chops on the grid over the mix | hook {start, end, bpm}, pattern stutter/stutter_word/wordloop/cutup/chop332/call/pulse/roll16, repeat |
| word_cut | the deck's own word cut on beats 1-3 (slip) | pattern 'cutup' |
| acapella | a hook looped over N bars, stretched with the pitch kept, HP 160 Hz | hook, bars 8, level 0.85 |
| slicer | the bar cut in 8ths and replayed (beatmasher, slip) | order masher/stutter/backbeat/skip/gap or a list, bars 1 |
| censor | the deck backwards at 1x (slip) | beats 1 |
| vinyl_start | from standstill onto the deck's position (slip) | beats 1, cue |
| rewind | fast spin back then silence; `restartAt` for the engine | beats 2, back |
| noise_riser | white noise band-pass sweep 300 Hz -> 9 kHz, cut on `drop` | beats 16, drop, level 0.12 |
| gater | deck chopped on 16ths | beats 4, step 0.25, duty 0.5, depth 1 |
| bass_kill | bass out, back on the 1 | beats 4, db -40 |
| filter_dip | LP (or HP) down and back | beats 4, type 'lp'/'hp', to 400/800 Hz, hold 0.5, snap |
| flanger | short modulated delay | beats 16, sweepBeats 8, depthSec 0.002, feedback 0.5, wet 0.7 |
| echo_throw | a word or snare into a beat echo, the deck plays on | beats 0.5 (send open), delayBeats 0.75, feedback 0.55, tailBeats 4 |
| ping_pong | the same, echoes left/right | delayBeats 0.5 |
| ramp_delay | delay time shrinks to 1/32 beat into the drop, cut there | beats 8 |

Slip tricks duck `insert.gate` from `when` to their end; the deck runs on
underneath and is fully back on the trick's last sample.

## Turntablism (dj_scratch_test.html, scratch.py)

Patterns (`DJTricks.PATTERNS`, mirrored in `scratch.PATTERN_NAMES` and
`tricks.SCRATCH_PATTERNS`): baby, forward, backward, release, chirp,
transformer, transform (32nd taps), tear, stab, drag, flare1, flare / flare2
(2-click), flare3, orbit (2-click on both strokes), crab, twiddle, scribble
(~20 tremolo turns a second around the middle of the word), hydroplane (the
speed dips 30 times a second, 25% deep), twinpeaks (Hansen & Bresin's combo).
A pattern may be a function `(16th seconds, reach) -> cycle`; a stroke may
carry `{osc: true}` or `{mod: {hz, depth}}` (a computed stroke: a position
table integrated from its speed, exact speed = pitch).

Options of `scratchPattern` (the plan's `max_open`, `human`, `seed`; perform
takes either spelling):
- `maxOpen` (plan: 0.5 s): an opening longer than that gets a 22 ms cut that
  ends on the latest stroke boundary (a turn), so a new push's attack is whole.
- `human` + `seed`: the record hand of a human, seeded (the same plan always
  sounds the same). Per cycle the reach varies +-10%; a push-pull turn comes
  2-5% of the pair late (+-4 ms), so pulls are faster; a pull home goes
  5-15% further back (behind the cue, outside the sound, at most 15 ms) and
  the next push starts that much earlier, so the record still crosses the
  cue on the 16th. The fader keeps its rhythm on the grid; its off-grid edges
  move +-3 ms. Nothing goes over 5x.
- `relDb` (plan `rel_db`): the scratch's level where the fader is open, set
  against the track around its sample (or the deck's track for a hook file).

`scratchStats(p)`: clicks a second, longest opening, sound share, turns and
heard turns (fader open 10 ms either side, record > 20 ms into the sound),
tremolo turns, push/pull speeds. Vinyl gain is quadratic near standstill (no
corner at a turn: no tiny clicks).

`renderJuggle(src, srcAt, srcBeatSec, when, beatSec, sr, opts)`: slots
`[beats, beat of the break, kind]` from the juggle's first downbeat; a slot
that does not carry on from the last is the other copy; `spin`: the copy just
heard spun back by hand, heard. Slot starts on their grid samples, 1 ms in /
2 ms out (the crossfader cut). `backspinProgram(dur)`: catch (1x -> 0 in
25 ms), flick back to -4.5x, friction decay, fader shut 3 ms before the end;
the deck hands over on the trick's first sample (the same record) and stays
shut a beat past the drop.

Measured (dj_scratch_test.html, 239 checks, 90 and 120 bpm, human hand on):
record position p90 0.000 ms; every push from the cue within 0.7 ms of its
16th; 702 fader edges within 0.001 ms; no step over a 110 Hz sine (max second
difference <= 0.009 against 0.02); routines 3.75-5.4 clicks/s with 1/9-3/13
turns heard; scribble 20 turns/s, hydroplane 30 dips/s; pulls 1.1-1.6x the
push speed; scratch level within 0.8 dB of rel_db; juggle slots 0.011 ms off
the grid (rounding), positions exact, the deck back exactly after it;
backspin silent 3 ms before the drop, peak -4.5x, the take-over a 1.5 ms crossfade (on a 220 Hz tone no step over 5x the tone's own). Planner (test_dj_scratch.py): peak hip hop 10.1 scratch moments an hour (6-12), juggles 0.64 an hour, backspins on ~4% of transitions.

## Timing guarantees (dj_tricks_test.html, headless Chromium)

Every rendered trick starts on the sample nearest `when`; grid times inside it
are on their own nearest samples (from the context's sample 0). Loop roll
repeats within 0.37 ms of the grid, the drop within 0.04 ms; chops within
0.6 ms; slicer 0.34 ms; scratch record position exact on its sample, pitch =
speed within 0.3%. No step larger than the source's own at a repeat edge
(1 ms fade in, 2 ms out). 165 checks.

## Demo

`app/tests/js/dj_tricks_demo.html`: pick a file (bpm, a downbeat), renders
every trick on it, 8 bars each, to play or download.
`tricks_demo_render.py <chrome> <file> <bpm> <downbeat> <out>` does it headless.
