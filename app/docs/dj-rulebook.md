# The Resident DJ rulebook

How the Resident DJ chooses a transition. The knowledge is written into the service
(`app/scripts/dj/rulebook.py`), so a fresh install mixes like a DJ who knows the genre.
Local listening (the learner, `learning.py`) only fine-tunes: it may reorder the moves the
rulebook allows for a pair of tracks, with a bounded weight, and it can never add a move
the rulebook left out. This page is the plain-English version of that file. Track order
(which song follows which) is a separate part of the planner and is not covered here.

## 1. Phrasing: when a mix starts

- Dance music is built in 4-beat bars, 8-bar phrases and 16/32-bar sections. A DJ starts a
  mix on the first beat of a phrase ("on the one") and makes every big change (bass swap,
  cut, drop) on a phrase boundary, never in the middle of one.
- The ideal overlap is the outgoing track's outro over the incoming track's intro: both are
  usually beat-only and DJ-friendly. The overlap is never longer than the room the two
  leave (the planner checks the outgoing grid and the incoming intro).
- Breakdowns: let a breakdown play out; do not start a new track over one, and do not throw
  a breakdown into another breakdown. If the mix point falls on a breakdown, mix over a loop
  of the last groove bars instead (loop blend).
- Do not drop from a high-intensity part straight into a quiet intro: a cut or echo-out
  enters where the incoming track already has its groove.
- Drum and bass DJs line up two drops on the same 32-bar count (the double drop). The
  service does not detect drops yet, so it does not plan double drops (see weak spots).
- Run-up: the player needs a few seconds to settle the incoming deck on the beat, so a
  beat-matched entry is never placed in the first 5 seconds of a file when a downbeat (or a
  phrase close to it) exists later in the intro.
- No level hole: a beat-matched mix does not end before the incoming track reaches its
  groove (the first bar at 60% of its loud level); the entry moves later until it does.
- Bassless outro: when the outgoing track's last bars have little low end, a bass swap
  has nothing to swap. A blend of the same length is preferred, or the swap happens early
  (`fx.swap_at` = 0.25 of the mix) so the floor is never without bass.

## 2. EQ: one bassline at a time

- Two basslines (or two kicks at full low end) at once are what makes a mix muddy, even
  when it is perfectly beat-matched. The incoming track comes in with its bass cut; at a
  phrase boundary the basses swap (outgoing low down, incoming low up). That is the
  **bass swap**, the default move for house, techno and drum and bass.
- Mids and highs are blended more slowly; with two busy tracks a filter sweep (high-pass
  the outgoing, open the incoming) clears space: the **filter** mix. A filter also hides a
  key clash better than a full-range blend.
- A plain **blend** (no EQ work) only suits long, sparse intros/outros, and the long
  64-bar blends of deep house, techno and trance.

## 3. Harmonic mixing (Camelot wheel)

| Move | Example | Use |
|---|---|---|
| Same key | 8A -> 8A | always safe |
| +-1, same letter | 8A -> 9A / 7A | safe, the most used move |
| Relative major/minor | 8A -> 8B | safe, a change of mood |
| +2, same letter (energy boost) | 8A -> 10A | a lift; once or twice a set, short mixes |
| +7, same letter (one semitone up) | 8A -> 3A | a lift; short mixes or a cut on the phrase |
| +-1 with the letter switched | 8A -> 9B | works in short mixes |
| anything else | 8A -> 2B | a clash |

The rulebook sorts these into three classes: **ok** (same, +-1, relative: any blend),
**near** (energy boosts, diagonal moves, or an unknown key: medium mixes up to 16 bars),
**clash** (no long melodic overlap: a filter mix, a short 8-bar swap, a chop in hard
techno, or a no-grid move such as an echo throw). Loops are never used over a near key
or a clash: a loop repeats the outgoing harmony under the whole mix.

## 4. Tempo

- Beat matching stretches one track to the other's tempo. Within about 3% that is
  inaudible over a long blend; up to about 6% it works for medium mixes (with key lock the
  sound starts to suffer past that, without key lock the key shifts by a semitone).
- So: blends of 32 bars or more need tempos within 3%, any beat-matched mix within 6%.
  Past 6%, or at half/double time (87 into 174 BPM), the DJ does not beat-match but uses
  a move that needs no shared grid: an echo throw, a spinback, a brake, a scratch-in, a
  reverb wash or a cut on the one.
- Over a set the tempo is ridden gradually (a few BPM per track), not jumped. That is
  part of track order.

## 5. Grid confidence

A beat-matched move needs a regular beat grid over the whole mix plus 8 bars of lead
(checked by the planner on the actual beats). The analysis also reports how sure it is of
the bar lines (downbeat confidence). Below 0.5 the bar lines are not trusted for house,
disco, trance or drum and bass: phrases would not line up. In straight 4/4 techno and
hard techno the kicks still meet when the bar estimate is shaky, so short moves (a chop
or an 8-bar swap) are still allowed from 0.3.

How the grid is made (analysis version 2): the model's beats are repaired first (extra
beats dropped, gaps filled). For 4/4 music the bar lines are then made regular: each
8-bar block votes for one of the four possible bar phases, from the model's downbeats plus
kick/bass energy lifts (below 150 Hz), and the phase may only change every 8 bars. Tracks
that are clearly not in 4 (a waltz: most model bars 3 beats long) keep the model's bar
lines. `downbeat_confidence` is then the share of model downbeats that agree with the
regular grid. Last, every 8-bar window of beats is nudged by up to 30 ms (1 ms steps) to
sit on the attacks of the audio, because the model only works in 20 ms frames.

## 6. The styles

Each playlist name maps to a style (first match wins): lo-fi/chill-out -> downtempo;
industrial, schranz, "zware", hardcore, gabber, tek -> hard techno; DNB/jungle -> dnb;
trance/euro -> trance; hip hop, rap, RnB -> hiphop; disco, funk, jazz, soul -> disco;
techno, acid -> techno (from 148 BPM hard techno); house, garage -> house; pop, rock,
commercial, latin, oldies -> pop; anything else -> other. When two styles meet, the more
cut-minded one decides (hip hop into house is mixed the hip hop way), an unknown playlist
follows the known side, and one hard track next to another style is mixed as techno. A
phase the planner marks hard (its name or most of its own playlists say hard/industrial
techno, or the description says so and the phase is not calm) is always mixed the hard
techno way, with short plays.

Moves are listed in the style's order of preference; the planner takes the first one
that fits the tracks (grid, room, loop region).

| Style | Beat-matched moves (in order) | When no beat-matched move fits | Accents (now and then) |
|---|---|---|---|
| house | 64-bar blend (64 bars of room, clean grid, not at the peak), bass swap 32, blend 32, bass swap 16, filter 16, loop blend 32, loop bass 16, bass swap 8 | echo throw, reverb wash (calm phases), cut | none |
| disco | bass swap 16, blend 16, filter 16, blend 32 (calm), loop bass 16, bass swap 8, loop blend 32 | echo throw, scratch-in (first on a lift), brake (on a drop), spinback, cut; 30% of the time one of the next two leads | scratch-in on a lift (20%), echo throw on a drop (15%) |
| techno | 64-bar blend, bass swap 32, loop bass 16, loop blend 32, bass swap 16, filter 16, blend 32, bass swap 8, chop 8 | echo throw, reverb wash, cut | none |
| hard techno | chop 8, bass swap 8, cut on the phrase, chop 16 | cut, echo throw, reverb wash | none |
| trance | 64-bar blend (also at the peak), blend 32, bass swap 32, bass swap 16, filter 16, loop blend 32, bass swap 8 | reverb wash, echo throw, cut | none |
| hiphop | blend 4, bass swap 4, cut on the one, bass swap 8, filter 8, loop bass 8 (a track plays 0.6 of the phase's play target: its best verse and hook) | scratch-in, echo throw, spinback (first on a lift), brake (on a drop), cut; half the time one of the next two leads instead | scratch-in (25%), spinback on a lift (20%), echo throw (10%) |
| dnb | bass swap 16, bass swap 32, filter 16, blend 16, loop bass 16, bass swap 8 | echo throw, spinback (first on a lift), cut | spinback (rewind) on a lift (15%) |
| pop | bass swap 8, blend 16, filter 8, cut | echo throw, brake (on a drop), cut, echo-out (calm) | echo throw (10%) |
| downtempo | blend 32, blend 16, filter 16, bass swap 16, bass swap 8 | reverb wash, echo-out, cut | none |
| other | bass swap 16, bass swap 32, blend 16, filter 16, bass swap 8 | echo throw, cut, echo-out (calm) | none |

Scratches and spinbacks are never used in a calm phase. A "lift" or "drop" is an energy
step of 0.2 or more between the two tracks.

Why these lengths: house and techno live on long phrase-matched blends (16-64 bars);
trance on long harmonic blends; disco and funk on tidy 8-16 bar mixes and edits on the
phrase (often live drums, so long overlaps drift); hip hop on short mixes, cuts on the
one, scratches, spinbacks and echo throws; drum and bass on decisive 16-bar mixes and
rewinds; hard and industrial techno on fast in-and-out cutting (chops: switching between
the two beat-matched tracks bar by bar), 8-bar swaps and hard cuts.

## 6b. Every kind of music

Not everything is club music. A good DJ (and a good radio or playlist curator) treats
each kind of music the way its listeners expect.

**How a track is played** (the play rule, `rulebook.play_rule`):

- **club**: mixed out on a phrase near the phase's play target, like a DJ edit
  (house, techno, trance, disco, hip hop, dnb, afro, reggaeton, pop, downtempo).
- **song**: the whole song up to its outro, then a short DJ mix (funk and soul, reggae
  and dancehall: selectors play the tune).
- **full**: from the very start to the real ending, never cut at a phrase (rock, metal
  and punk, country, salsa and bachata, jazz, classical, singer-songwriter and oldies,
  world, ambient). These have live drummers or rubato: the tempo floats, so they are
  never beat-matched, and their songs have real endings.

**Segue** (technique `segue`, for full songs): the song plays to its natural ending,
read from its bar energy at the end: a fade-out (the energy falls from the full level to
silence over 3 bars or more) or a hard ending (it stops within a bar or two). Over a
fade-out the next song comes in for the last few seconds (a crossfade in time, not on the
beat grid); after a hard ending there is a short gap. Per style (most crossfade seconds,
gap seconds): classical 0 / 2.5 (a pause between pieces, never a fade into a quiet
passage), jazz 4 / 1.5 (let the head out finish), ambient 20 / 0 (long washes), songs and
world 5 / 1, country 4 / 0.8, salsa and bachata 4 / 0.8, rock 3 / 0.5, metal and punk
1.5 / 0.3 (a hard cut at the song end, never a long overlap). Movements of one classical
work belong together and in order (`rulebook.same_work`, for track order).

| Style | Played | Moves | Accents |
|---|---|---|---|
| funk_soul (funk, soul, Motown, gospel) | song | bass swap 8, blend 8, filter 8, cut on the phrase; else echo throw, spinback on a lift, cut | none |
| afro (afrobeats, amapiano, gqom) | club | bass swap 32, bass swap 16, blend 32 (calm only: the log drum is the bass, one at a time), filter 16, loop bass 16, blend 16, bass swap 8 | none |
| latin_club (reggaeton, dembow, Latin trap, about 90-100 BPM) | club | bass swap 16, blend 8, bass swap 8, filter 8, cut on the phrase; else echo throw, spinback, cut | spinback on a lift 15%, a cut at the peak 15% |
| reggae (reggae, dancehall, dub, ska) | song | bass swap 8 (juggling on one riddim), cut, blend 8; else echo throw, spinback, cut | pull-up/rewind (spinback) 20%, dub echo 15% |
| rock, metal_punk, latin_live, jazz, classical, songs, world, ambient | full | segue; a club track going into one leaves on an echo throw or a reverb wash | none |
| country | full | segue; modern country-pop on steady drums (both tracks country, confidence 0.8, within 2%) may blend 8 bars | none |

K-pop and pop: phrase-aware 8-bar swaps or a cut on the phrase (the pop style).

**Mixed sets.** When two styles meet, a floating-tempo style on either side decides,
so nothing is ever beat-matched into or out of jazz, classical, rock and the others; of
two floating styles the gentler one (the longer pause) decides. Between club styles the
more cut-minded side decides (hip hop into house is mixed the hip hop way). Jazz into hip
hop, a classic DJ move: the jazz track finishes, the beat comes in after it.

## 6c. Checked against pro sets

Three recorded sets were measured transition by transition (DJ Rush at Awakenings 2018,
techno; DJ Promo's Thunderdome 25 years mix, hardcore; Brutalismus 3000's reworked live set,
industrial). The numbers, the method and what is still apart are in
[dj-pro-reference.md](dj-pro-reference.md); the rulebook keeps them in `PRO`.
Skills per genre (house, tech house, UK garage and the others the rulebook has no reference
for), learned from mixes with or without cues, are in [dj-skills.md](dj-skills.md). What changed:

- **v8 (2026-12-23): hard switches only where they land.** The pro cut shares below were heard by the
  owner as the music being cut off. Since v8 a cut or drop-in needs the outgoing at a phrase end (or in
  its breakdown, for a drop-in), the incoming on its drop on the downbeat, matching energy and level, an
  effect leading in, and at most two an hour; otherwise the style's effect exits (echo throw, reverb wash,
  echo out, spinback) take its place. See `rulebook.HARD_SWITCHES` and `critic.switch_lands`.
- **Pros cut or blend long, rarely in between.** About half the transitions in all three sets
  are cuts on the one (into the incoming's groove, the downbeat kept); a quarter to a third
  are 17-32 bar blends or bass swaps, mostly over a breakdown; 8-bar mixes are rare (5%).
  So hard techno now leads with a cut on the phrase in 30% of transitions (`HARD_CUT_SHARE`,
  chops stay first: the owner asked for short in/out cutting), and gets 16- and 32-bar bass
  swaps (lengths up to 32). Techno leads with a cut in 25% of peak transitions
  (`TECHNO_PEAK_CUT_SHARE`); elsewhere it keeps its long blends.
- **Tempo.** The techno set held one tempo for 100 minutes (134.3 to 134.8 BPM). The hardcore
  mix jumped tempo at more than half its changes (3-20%), always with a cut, never a bend.
- **Beat matching.** In the pro overlaps the two kicks are as tight as one: about 3 ms of
  extra spread (`PRO_KICK_SPREAD_MS`) and no flam in 14 of 17. The player's target is under
  5 ms heard offset (`BEAT_MATCH_TARGET_MS`).
- **A DJ set is not a track.** Recorded sets and mixtapes stay out of the pool
  (`is_dj_mix`: over 20 minutes, or named as a set, live set, mixtape or megamix, or in a set
  folder such as "Setjes in de mix").

No pro reference yet for house, minimal, disco or the other styles.

## 7. Effects and when not to use them

- **Echo throw**: a beat-synced delay (3/4 beat, medium feedback) on the outgoing's last
  phrase-end beat; the incoming drops on the next downbeat under the tail. The standard
  way out when tempos are too far apart. Not as a habit when a blend fits.
- **Echo-out** (long echo fade): only in calm, downtempo or pop moments; elsewhere the
  echo throw replaces it.
- **Reverb wash**: the outgoing sent into a long reverb while its dry signal fades over a
  bar. For trance, techno and calm house; not in hip hop.
- **Filter sweep**: busy tracks, key clashes, building tension. Not on every mix.
- **Spinback**: the outgoing spun backwards, the incoming on the next downbeat. Hip hop,
  drum and bass (rewinds), disco and UK garage, best into a lift. Never in calm phases;
  rare in house, techno and trance.
- **Brake**: the outgoing slows to a stop like a turntable switched off. A move for a drop
  in energy, a change of genre or the end of a section. Rare.
- **Scratch-in**: a short scratch of the incoming's first downbeat sample, then it plays.
  Hip hop and disco/funk; never in a calm phase, rare elsewhere.
- **Cut**: on the one, on a phrase. Native to hip hop, pop and hard techno; elsewhere the
  last resort.
- **Loops**: an 8- or 4-bar loop of the outgoing's last groove bars extends a short outro
  (loop blend) or carries its bass until the swap (loop bass). Only on a clean grid,
  close tempo and a clean key.

## 8. Energy across a set

- Build the energy in steps, keep the peak short, give the floor a rest after it.
- Energy-boost key moves (+2, +7) and the accents above are seasoning: one or two boosts
  a set, scratches and spinbacks now and then (the shares above), never the same move
  every time (the bass loop also leads a quarter of the time where it fits).
- Calm phases get longer blends (and the long echo or reverb fades); the peak gets
  shorter swaps and no 64-bar blends (except trance).

## 8b. The transition critic: listening to the placed mix

The rules above say which moves fit a pair; `app/scripts/dj/critic.py` then listens to each
placed move the way a DJ would, from the two tracks' bar energy, and gives it a score that
joins the rulebook's order (one place in the order is worth 0.15). Among the placements of
one move (earlier or later start, another entry) the one that sounds right wins. It hears:

- **Where the outgoing is left.** At the end of a section, never a few bars after its drop
  or after it came back from a breakdown (-0.6 under 4 bars, -0.3 under 8). The mix-out point
  itself (`mix_points`) also avoids those phrases. The outgoing must not drop back in from a
  breakdown inside the mix, nor fall into one while the incoming is still quiet.
- **Drop on the one.** The incoming's drop lands on bar 0, 8, 16 ... of the mix, best on the
  swap point or the mix end (+0.15); half a phrase costs 0.15, off the phrase 0.4. The
  planner also tries entries that put the drop on the mix end.
- **Phrasing of both decks.** Section boundaries and fills (one or two quiet bars at a
  phrase end) near the mix must fall on the mix's 8-bar grid. A loud snare-roll bar before a
  drop moves the drop onto the track's own 8-bar count.
- **The level you hear.** No hole (both decks quiet), not two full tracks without EQ for 8
  bars or more, and the incoming has its groove when the outgoing is gone.
- **An invisible blend.** A blend-type mix should not be heard: the outgoing leaves where it
  thins out (outro, end of a section). Taking it away mid-groove at full energy costs 0.35
  (0.1 on the end of a section). A cut or chop must land on the incoming's groove or drop.
  (A 4-bar hip hop blend is a quick move on the one and is heard on purpose.)
- **Rapper over rapper.** In vocal styles (hip hop, pop, funk/soul, reggae, latin club, afro)
  bars where both decks are in their vocal part cost 0.15 each past the first. No vocal
  analysis yet: the vocal part is everything between intro and outro.
- **Key.** A clash only under moves that hide it (chop, filter, cut, drop-in, the no-grid moves).
- **Even bars.** Uneven bar lengths where the decks are locked flam.

`python -m dj.tools.critique --library ... --store ... --plan <id>` prints, per transition of
a stored plan, the critic's notes on the move as played and what the planner picks now.

### Breakdown moves: using the beatless parts

Techno, house, trance and EDM DJs use the parts without a kick as the place to change
tracks: nothing to beat-match, so nothing can flam. Found from the bar energy (a run of 4+
bars without groove, mean under half the loud level, that builds into a drop):

- **drop_in** (1 bar): the outgoing plays its breakdown; on the downbeat where it would
  drop back in, the incoming starts on its own drop. The outgoing's tail fades over one beat.
  Engine: the outgoing plays to `start`, the incoming starts at `play_from` (its drop
  downbeat) at full level at `start`; a cut with a 1-beat fade of the outgoing.
- **breakdown_swap** (4 bars, 2 in hard techno): four bars into the outgoing's breakdown
  the two beatless parts cross over (equal-power crossfade over `bars` bars of the outgoing,
  full range, no EQ), and the incoming builds and drops on its own. `play_from` is the start
  of the incoming's breakdown or beatless intro; it runs at its own tempo (`tempo`).
  Keys must be ok or near (pads and vocals are all you hear).
- **intro layer** (`shape: "intro_layer"` on a blend or bass swap): the outgoing's groove
  carries the incoming's beatless intro, and the incoming drops exactly on the mix end.

Both new moves need no shared grid (`tempo` = the incoming's), join the style's order at
place 1 (`BREAKDOWN_PLACE`) only where they can be placed, and the beam search counts them
as good as beat-matched. An engine without them plays them as a cut on `start` into
`play_from`, which is already close for a drop-in.

The critic judges the moves only. Tricks (8c) are placed after it, on the finished set,
and never move a transition; a transition technique does count for their spacing.

## 8c. Tricks: inside a track and on a transition

A DJ does more than transitions: a throw on the last beat of a phrase, a filter dip into the
next section, a scratch fill in hip hop, a loop roll into a drop. `app/scripts/dj/tricks.py`
places all of them in ONE step after the set is built (`place_tricks`), walking the set in
time, with one spacing for both kinds:

- **In a track** (`track["tricks"]`): a budget per hour per style (`BUDGET`; techno: about
  8 echo throws, 4 bass kills, 2 filter dips, 1-2 loop rolls, a riser, a gater, a slicer an
  hour; hip hop: 3 scratch fills, 3 throws, 2 vocal chops, 2 bass kills, a word cut-up, a
  censor; house: 3 filter dips, 2 throws, a bass kill, a ping-pong, a vocal chop; disco:
  filter dips, throws, a scratch fill; none in jazz, classical, rock and the other full-song
  styles), scaled by the phase energy (a calm phase 0.3, the peak 1.15, credit carries over
  between tracks). A calm phase gets no loud tricks (rewind, rolls, slicer, riser, gater).
- **On a transition** (`transition["tricks"]`, at most one): the style rules (`STYLE_TRICKS`,
  section 7 of `dj_tricks.md`): the hip hop scratch promise (party: one at least every 3
  transitions, chill: a light one every 4), loop rolls into techno drops, vocal chops, an
  acapella over a long intro. A `scratch_in` technique gets its pattern in `fx` instead.
- **Spacing for both:** never the same family twice in a row (echo throw / ping-pong /
  echo-out, scratch fill / scratch-in, bass kill / EQ kill ...; the transition technique
  counts), one big trick per 150 s, any two at least 30 s apart, nothing in a track's first
  16 bars nor its last 4 before the transition. Slip tricks (scratch fill, word cut, slicer,
  censor, rewind, rolls) never replace a known vocal.

Positions come from the critic's sections (bar energy): a throw, ping-pong or censor on beat
4 of the bar before a section change or after a fill; a bass kill, slicer (1 bar) or filter
dip (2 bars) before a groove section; a loop roll, gater, ramp delay (2 bars), pitch roll (1)
or noise riser (8) into a drop; a scratch fill in the last bar of a 16-bar phrase; a vocal
chop on the two beats before a section; a word cut-up in the bar a known hook starts; a
rewind 8 bars after a drop, back 24 bars; a flanger over a breakdown's first 8 bars.

Engine contract (each entry of `track["tricks"]`): `name` (a `DJTricks.perform` name),
`at` (file seconds on the deck's own clock), `bar`, `beat` (beats into that bar), `beats`
(length), `land`, `big`, `bpm`, `why`, and perform's parameters (`delayBeats`, `feedback`,
`type`, `to`, `hold`, `snap`, `pattern`, `order`, `step`, `hook`, `find`, `restart`, `level`
...). `DJTricks.performPlanned(ctx, trick, deck, at)` plays one of either kind. The earlier
critic names map as: eq_kill -> bass_kill, riser -> noise_riser, scratch (in a track) ->
scratch_fill; echo_throw, filter_dip, loop_roll, vocal_chop keep theirs. An engine that does
not know a trick skips it.

## 9. The learner's place

- The rulebook's order gives each placed move a rank; the learner's technique score
  (-1..1, from local listening) adds at most 0.6, and nothing at all under 0.2 (weak
  evidence). Each place down the order costs 0.15, so a clearly liked or disliked move can
  move a few places, a faint one none.
- Exploration (a small share of on-purpose experiments) only picks among the placed moves.
- Learned overlap lengths (from scanned DJ mixes) replace the rule's length for blends and
  bass swaps, kept inside the style's range (hard techno 8-16 bars, house 8-64, ...).

## 10. Experiment: how two records sound (off by default)

Track order knows tempo, key, energy and what the learner saw. It never hears what a record
sounds like. The vibe sorter does: it keeps one audio vector per track. As an experiment
(card 31) the order search can count those vectors as one more score for "b after a"
(`app/scripts/dj/sound.py`). It is off unless you set it:

| Setting | Meaning |
|---|---|
| `DJ_SOUND_WEIGHT` | `0` (default) = off. `1.0` is a fair first try: the term then weighs about as much as a good tempo step. |
| `DJ_SOUND_SHAPE` | `close`, `contrast` (default) or `drift`, see below. |
| `DJ_SOUND_DIR` | The sorter's data folder, when it is not the sorter's own setting (`VIBE_DATA_DIR`, `/app/data/vibe`). |

The shapes, each a score from -1 to 1 times the weight:

- **close.** The more alike two records sound, the better: a smooth set.
- **contrast.** A middle distance is best. A near-twin in sound costs, and so does a far
  jump. The band is not a fixed number: it lies between the 35th and 70th percentile of how
  alike two records of one playlist are in this library.
- **drift.** Stay in one of the playlist's kept groups (the sorter's sub-groups) for 3
  records, then move to the nearest other group. A record in no kept group, or a playlist
  without kept groups, is scored as `contrast`.

What it does and does not touch:

- The term counts in the order search and in its polish (`refine_path`), with the same
  score in both. A pair where a record has no vector, or where the two vectors come from
  different models (another backend or another length), scores nothing: the planner decides
  as before. Without any vectors, or with weight 0, a plan is exactly the plan of today.
- A download finds its vector by its YouTube id (read from the file's tags by the library
  scan), an own file by the sorter's file key (name, size, modification time). Records the
  sorter has not embedded yet take no part.
- The set-flow rules that run after the search know the term when it is on. `setflow.ripen`
  (tempo blocks from calm to hot) lets neighbours about as hot stand the way round that
  sounds better, and when a re-order would cost the set more than a margin of sound score it
  only applies its hard rules: half-time records first, and a top or the final ending on
  its hottest record. `setflow.arc_repair` always clears an arc fault (the hard rule) and
  never adds key clashes for sound; a swap that only betters the heat placement is left
  when it costs more than the margin, and among swaps that are equal on arc faults and key
  clashes the better sounding one is taken. So part of what the search found is still given
  up where the arc rules need it. The other steps (a tail tucked into the climb, level
  faults, runs of one move, the ending) do not know the term.
- A hot club request is built by construction (`setflow.build_peak`), not by the search.
  There the term is a bounded bonus (at most 0.15 per unit of weight, weight counted up to
  2) on picks that already keep a slot's rules: the warm-up and lift runs, a top's fillers
  under its anchor, and the breath. The last record, its mate and the tops' anchors are
  picked as before. In a small crate the rules leave little to choose, and the effect is
  small.
- The vector is one 60 s snippet from the middle of the track. A transition plays an outro
  over an intro, which may sound different from the middle.

To hear what it does, plan one event four ways with one seed:

    python -m dj.tools.sound_compare --library /data/library.db --store /data/dj/dj.db \
        --vibe /data/vibe --seed 3 --weight 1.0 "deep house dinner 90 min"

It prints, for off / close / contrast / drift: how many records had a vector, how many
places differ from the plan without the term, the mean and spread of the similarity between
neighbours, the term's own mean score for the plan without the term (`plain`), after the
search (`search`) and in the plan as it plays (`shape`), and the critic's mean score. Below that the four orders side by side, a `*` where a place differs:
those are the transitions to listen to. It only reads; nothing is written back.

## Sources

- Mixed In Key: "Harmonic Mixing Guide" and "Energy Boost Mixing: Official Tutorial for DJs"
  (Camelot moves, +2 and +7 energy boosts, use boosts sparingly).
- Mixed In Key book: "Control The Energy Level Of Your DJ Sets" (let breakdowns finish, no
  breakdown into breakdown, no high intensity into an intro).
- Pioneer DJ blog: "We uncover the mixing techniques behind every major genre" (genre
  by genre: house phrase swaps, techno seamless blends and FX, hip hop cuts, scratches and
  backspins, disco pitch riding and quick mixes, trance long harmonic blends, drum and bass
  8/16-bar mixes, double drops, spinbacks).
- Native Instruments blog: "5 basic DJ transitions to keep your music in the flow" (fade,
  cut on the one, single phrase beatmatch over 16/32 bars, bass swap, filter fade).
- Digital DJ Tips: "The Only Five DJ Transitions You'll Ever Need", "Why Your DJ Mixes
  Sound Muddy (And 2 Easy Ways To Fix It)", "How To Dropmix Like A Pro Hip Hop DJ".
- DJ TechTools: "How To DJ 101: Why You Must Understand Phrasing", "Phrasing The Perfect Mix".
- We Are Crossfader: "Mix Like A Techno DJ - 3 Ways To Mix Techno" and "Mastering the Art
  of Drum & Bass Mixing".
- DJ.Studio: "How To Mix Drum And Bass: DJing Guide" (8-16 bar mixes, 32 bars for double drops).
- zZounds blog: "Improve your mix with a well placed backspin".
- Thomann blog: "The 5 most important DJ Transitions".
- Wikipedia: "Harmonic mixing" and "Gapless playback" (classical and live albums run on
  without a gap; crossfades alter them).
- Primare knowledge base: "Gapless and Crossfade Playback Explained".
- James Cridland: "Music streaming services, and cross-fading songs, and decent segues"
  (a considered segue instead of a blind crossfade).
- Social Dance Community: "Latin Music DJ: Your Guide to Becoming a World-Class Salsa and
  Bachata Mixer" (dancers want whole songs, clean starts and endings); Stanford Social
  Dance: "DJ tips".
- TIDAL Magazine: "So What's a Soundboy? The TIDAL Dancehall Dictionary"; Mixmag: "How
  Jamaican soundsystem culture changed dance music forever"; Red Bull: "A brief history of
  Jamaican soundsystem culture" (selectors, juggling on one riddim, pull-ups and rewinds).
- Splice: "What is amapiano music? An in-depth guide with Kooldrink" (log drum, 110-115 BPM,
  slow builds).
- Digital DJ Tips: "How Pro DJs Know Where To Transition" and "Over To You: How Can I Mix
  Well Between Different Genres?" (songs without beat-mix room: cut on the phrase or at the
  song end).
- DJ forum consensus on pitch range (about +-6% before key lock artefacts or a key shift;
  many DJs keep to 3-4%), e.g. Serato and DJ TechTools forum threads on key lock.
