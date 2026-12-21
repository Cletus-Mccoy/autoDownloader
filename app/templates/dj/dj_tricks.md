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
| scratch | a sample scratched over the mix (no duck) | beats 2, pattern 'baby' or routine `[[name, beats], ...]`, cue or find `[from, to]`, sampleLen, level |
| scratch_fill | the deck's own next word scratched in its place (slip) | beats 4, pattern transformer+flare |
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
