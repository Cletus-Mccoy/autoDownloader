# dj_stretch.js: the key-lock deck

A deck that plays a decoded track at any tempo with the pitch unchanged
(key lock), scheduled on the AudioContext clock and sample-exact. Own code, no
third-party parts, no network at runtime. Served as `/dj/assets/dj_stretch.js`;
the worklet code is inside that one file (it is loaded from a Blob URL).

## Use

```js
// once per AudioContext (also works on an OfflineAudioContext)
const deck = await DJStretch.createStretchNode(ctx, { channels: 2 });
deck.connect(trimNode);                        // an ordinary AudioNode output
await deck.load(audioBuffer);                  // decodeAudioData result, same sampleRate as ctx

deck.setRate(130 / 128);                       // before start: the rate it starts with
deck.start(ctx.currentTime + 0.1, 32.5);       // file second 32.5 is heard at exactly that time
deck.setRate(1.0, t);                          // tempo change at context time t (pitch stays)
deck.seek(t2, 64.0);                           // from t2 on, file second 64.0 is heard at t2
deck.stop(t3);                                 // silent from t3, sample-exact
deck.setPitch(1);                              // key shift +1 semitone from the next frame (tempo stays)
deck.setPitch(0, t4);                          // back to the own key at t4 (a 93 ms glide)
```

| Member | Meaning |
|---|---|
| `createStretchNode(ctx, {channels, frame, tolerance})` | async; loads the worklet once per context. `frame` 2048 (4096 above 64 kHz), `tolerance` frame/4. Leave both. |
| `load(audioBuffer)` / `loadChannels([Float32Array...])` | Promise, resolves when the worklet has the track. Both copy the track over in half-second pieces, a few on the way at once (one message with a whole track holds the audio thread for 0.4-0.7 s in Firefox: every deck of the context goes silent). Resolves null when a newer load or `dispose` came first. `loadChannels` lets go of the caller's arrays once sent (detached, so the memory goes at once, not at a GC); `load` leaves the AudioBuffer as it was. The worklet frees each piece after copying it and the last track on the next load or `dispose`, and `read` moves its copy to the page. |
| `start(when, offset = 0)` | file second `offset` is heard at context time `when` (rounded to the nearest sample). If already playing it is a `seek`. |
| `seek(when, offset)` | jump. The jump is a crossfade one frame long (46 ms at 44.1 kHz) centred on `when`; the timeline jumps exactly at `when`. A beat-exact loop (seek back by whole bars on the bar line) sounds seamless: both sides put their downbeat on the same sample. |
| `setRate(ratio, when?)` / `setRatio` | tempo ratio (new bpm / file bpm), 0.5..2, from `when` on. Without `when`: as soon as safely possible (`currentTime + minLeadSeconds + 20 ms`). |
| `setPitch(st, when?, {glide, taps})` | key shift in semitones (-12..12; the DJ uses -2..2), from context time `when` on (default: the next frame). The tempo and the timeline do not move: a kick still sounds on its timeline sample. While the deck plays, the change glides over `glide` frames (default 8 = 93 ms at 44.1 kHz; 0 = a hard switch); before it plays, at once. Kept across load, start, seek and stop. `st` 0 is the original path, bit for bit. Promise of true. |
| `pitch` | the key shift last asked (semitones). |
| `setAnchors(beats)` | the track's beats (file seconds, ascending) from a grid that sits on the kicks' attacks; a frame holding one locks to it, so every kick is on time even where the transient detector misses it. `null` clears. Send after `load`; `load` clears them. |
| `stop(when)` | sample-exact silence from `when`; `start` again afterwards is fine. |
| `sourceTimeAt(t)` | file second heard at context time `t` (NaN when silent). |
| `contextTimeAt(src, after = currentTime)` | context time at which file second `src` will be heard (first time after `after`), with everything scheduled so far. |
| `latencySeconds` | **0**. Output at context time `t` is the file at `sourceTimeAt(t)`. Device output latency (`ctx.outputLatency`) applies as for any node. |
| `minLeadSeconds` | (frame/2 + 256)/sampleRate = 29 ms at 44.1 kHz. A start/seek/rate event must reach the worklet this long before its time. Schedule at least ~50 ms ahead. |
| `onshift({kind, time})` | an event arrived too late and was moved to `time`; a start or seek keeps its timing (the file moved on by the missed samples, so the samples after `time` are where they were asked), a rate change starts later. The page-side timeline has already followed, so `sourceTimeAt`/`contextTimeAt` stay right. |
| `onended({time})` | the file's last sample is heard at `time`. |
| `rate`, `length`, `duration`, `active`, `frame` | state. |
| `sync()` | Promise: the worklet has every message sent so far. |
| `stats()` | Promise `{frames, anchored, searched}` (for tests). |
| `read(from, seconds)` / `readFrames(from, n)` | Promise of `[Float32Array per channel]`: a copy of part of the track (seconds, or whole samples). Keep reads short (the copy runs on the audio thread): the engine reads a second at a time. |
| `dispose()` | free the worklet's copy of the track and disconnect. |

The timeline (`deck.tl`, `DJStretch.Timeline`) is the same code on both sides
(the worklet gets a copy of its source), so the page knows exactly which file
sample is heard at any context time: `sourceTimeAt` is exact, not an estimate.
The deck's phase for beat-matching is therefore pure maths: no ring recorder or
heard-lag measurement is needed for a stretch deck.

## How it works (WSOLA locked to transients)

- Output is built from Hann frames of `frame` samples, a new one every frame/4.
  Each frame is an unchanged copy of the file, so the pitch never moves.
- Frame k (output samples o..o+frame) is taken from the file around p(o + frame/2),
  where p is the timeline (output sample -> file position, piecewise linear).
- Between transients a frame may move up to `tolerance` samples (11.6 ms at
  44.1 kHz) to where it continues the previous frame best (no phasey smear).
  This offset never accumulates: every frame is placed relative to p again.
- A frame that holds a transient (block energy jump in full band, highs, or
  below 150 Hz; a kick outranks a hat) is placed so that the transient sounds
  at exactly the output sample n where p(n) = its file position. All frames
  holding it agree, so a kick is one clean copy on the right sample: no flam,
  no pre-echo, no drift. An error d in where the transient was found moves it
  by only d * (1 - 1/rate).
- Given beats (`setAnchors`), a frame holding a beat locks to the beat nearest its
  middle instead of a detected transient (the engine passes an analysis v4 grid).
- The node owns the whole file, so frames read ahead freely: no latency.
- rate 1 is bit-exact passthrough (every frame continues the last exactly).
- **Key shift** (`setPitch`): a shifted frame reads N * f file samples (f = 2^(st/12)) and
  resamples them to N through an 8-tap Kaiser-windowed sinc (2048 phases, cutoff 0.94 of the lower
  Nyquist, so shifting up does not alias; flat to about 16 kHz, -3 dB at 18 kHz in the worst
  phase). The frame centred on output sample n still reads around p(n), so the timeline and every
  transient lock stay as they are: a transient at file s is placed at output n with p(n) = s.
  The search continues the previous frame at its own rate and refines its pick between samples
  (a parabola), so a shifted sine is cleaner than the unshifted WSOLA at rate 1.03. A shifted frame
  picks its transient on the nominal frame and skips the search when it locks to one (cheaper).
  Shift 0 never enters this path: the code at pitch 0 is the code of 5ca0153.
- Analysis (energies, transients, a 4x-averaged copy for the search) is done
  lazily, 2048 samples at a time, only where the deck plays: no decode-time pass.

## Measured (dj_stretch_test.html, headless Chromium, test host)

See the commit message / the agent report for the latest numbers. In short:
click onsets land within 0.011 ms of the timeline (60 s, 128 -> 130/124 bpm,
44.1 and 48 kHz, drift < 0.002 ms/min, also through tempo changes, a seek and a
late event); a 440 Hz sine stays at 440.0 Hz; tempo changes every 0.37 s give
no clicks and no level dips; three decks use about 11% of the real-time budget.
On a real techno track kicks land within 0.4 ms at 1.6% stretch and 1.2 ms at
4.7% (a track's transients can be closer together than one frame; only one per
frame sits exactly, the next is off by its distance * (1 - 1/rate)).

Key shift (dj_pitch_test.html, headless Chromium on the second host, 2026-12-21): pitch 0 renders the
same samples as 5ca0153 in 4 scenarios (0 of 6.9 M samples differ); a sine shifted +-1, +-2 and
0.5 st at rate 1/1.03/0.97 is within 0.01 cents, spurious energy -54 dB or lower (the unshifted
WSOLA at 1.03: -46 dB), level ripple 0.27 dB; techno kicks at +-1/+-2 st on the beat grid sit at
most 0.045 ms off the timeline (0.136 ms without the grid), shape correlation >= 0.99, residual of
the kick at its own sample -41 dB or lower on the grid; a move glides without a level dip (0.5 dB)
and clicks stay on the timeline through it; three shifted decks cost 1.07x the unshifted ones on a
techno loop (a pad without transients searches every frame: more, about the cost of rate != 1).

## Limits

- Memory: the worklet holds a Float32 copy of the track (about 21 MB per
  stereo minute at 44.1 kHz, ~150 MB for a 7-minute track) plus about 17% for
  its analysis (filled only where it played). `loadChannels` frees
  the caller's arrays once the pieces are out; after `load`, drop the
  AudioBuffer to avoid holding the track twice. The engine's StretchPlayer lets go of the decoded
  file after the load and keeps nothing of it in the page but
  the part a planned trick reads (`want`, read back a second at a time
  15 s ahead) and the scratch-in sample.
  A finished deck unloads at the end of its mix.
- Between transients (pads, vocals) the sound can sit up to `tolerance` off the
  timeline (measured: median 0.3-0.9 ms, max 6.4 ms on a real track at 4.7%).
- Large ratios (beyond about 0.85..1.2) work but sound like any WSOLA: grainy
  on sustained tones. DJ range (±8%) is the design point.
- A seek is a 46 ms crossfade, not a hard cut; for a hard cut use a fader.
- `read` / `readFrames` return the file as it is, not shifted: tricks that read the deck's audio
  (scratches, chops) play it in its own key.
- A key shift beyond about 2 semitones sounds like any resampled WSOLA (formants move).
