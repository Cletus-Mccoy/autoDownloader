# Transition skills per genre: learned from mixes

The rulebook (`app/scripts/dj/rulebook.py`, [dj-rulebook.md](dj-rulebook.md)) orders the moves
per broad style. A **skill** is finer: one named way of making a transition in one genre, with
the parameters the Resident DJ needs to play it and the evidence behind it. Skills are learned
from mixes: recorded sets, and clips that show and name what the DJ does.

Status 2026-12-29: the pipeline works end to end and the first skills are in
`app/scripts/dj/skills.py`. They are **described, not proven**: every genre has one or two
shown transitions behind it, so no skill leads the planner yet (`skills.MIN_LEAD`). The planner
does not read the skills yet either; see "What is not wired".

## One path for any mix

`python -m dj.tools.mix_ingest` (run it in the image, at low priority):

| Step | What it does |
|---|---|
| `fetch URL... --out DIR [--video]` | downloads with the service's own yt-dlp: audio, or a small picture for reading cues. `@file` reads URLs from a list that is the user's own, outside the repository |
| `sheets VIDEO --out DIR` | the frames that carry burned-in text, as numbered contact sheets (2 frames a second, the frame number stamped on each tile) |
| `read VIDEO --out DIR --vision-url URL --vision-model NAME` | reads the cues off the picture with a vision model and writes the cues file (optional, see below) |
| `measure MIX [--genre G] [--cues FILE] [--changes FILE] [--blind]` | measures the mix and writes one record; `--blind` leaves a known track list unused |
| `summary` | the numbers per genre over the saved records |

`measure` uses whatever guidance a recording carries, and falls back to none:

- **Cues on the picture**, in time with the action ("low-cut", "brings in low-end", "sets
  loop", "high pass filter", "cuts fader"). The sheets are read by a person or a vision model
  into a cues file: `{"fps": 2, "cues": [{"from": frame, "to": frame, "text": "...", "colour"
  or "deck": "...", "kind": "label" | "caption" | "comment"}]}`. `dj/cues.py` turns the texts
  into actions (control, band, direction, effect), works out which deck goes out and which
  comes in, and names the transition: `bass_swap`, `filter`, `blend`, `cut` or `chop`.
- **Chapter marks or a time-stamped track list** (the downloader's `.info.json` next to the
  file, or `--changes`): the track changes are known instead of searched.
- **Nothing**: the set is measured blind (`dj/setstats.py`, the method of
  [dj-pro-reference.md](dj-pro-reference.md)).

Cues add labels and evidence; they are not a second pipeline. A transition record has one
shape whatever the source: where it is, the measured numbers (tempo, length in bars, where the
lows swap, what each band does), the technique detected from the audio, the label a cue gave
it, and `evidence`: which part came from `audio`, a `cue`, `chapters` or a `track list`.

**Genre.** A mix's genre is what `--genre` says. Without it the genre stays unset (the summary
lists it under `unset`); nothing is guessed from who uploaded the mix or what it is called.

**Where the evidence lives.** Records go to `data/dj/mixes/<name>.json` in the service's data
folder: numbers and cue texts, never audio or frames. They are a deployment's own evidence and
stay out of the repository; the repository holds only the distilled skills. The fingerprint
path (`dj_sets.py`, tracks of the library found in a mix) writes its own reports under
`data/dj/sets/`; it adds the keys and cue points of known tracks and is a second source for
the same questions, not yet merged into these records.

## Reading the cues with a vision model (optional)

`read` does what a person does with the contact sheets (`dj/cue_reader.py`). It is off by
default: it needs an OpenAI-compatible chat endpoint that takes pictures, given as
`--vision-url` and `--vision-model` or as `DJ_VISION_BASE_URL` and `DJ_VISION_MODEL`
(`DJ_VISION_KEY_FILE` when the endpoint wants a key). A local server is enough, for example
`--vision-url http://127.0.0.1:11434/v1 --vision-model <a vision model of 8B parameters>`.

- The picture is read in windows of two minutes at 2 frames a second, 480 pixels wide.
- Consecutive frames whose text looks the same are one group; one frame of a group is sent, so
  a label that stays for eight seconds is read once (and again after six seconds, in case it
  changed in place).
- The model lists the labels with their colour; the same text in the same colour in groups
  that follow each other is one cue. A text that is in most answers is a legend and is dropped.
- Output: `<name>.cues.json` (what `measure --cues` takes) and `<name>.readings.json` (every
  answer, so a reading can be checked or merged again without the model).

First check (2026-12-29), a local 8B vision model against clips read by hand: on the two clips
read so far all 55 hand-read actions were found by the model with the same text, the same
control and direction and the same colour, and 51 of its 53 actions were in the hand reading.
It also reads the sentences a clip opens with, which the hand reading only sampled. About 2
seconds a picture on a 16 GB graphics card, 60 to 110 pictures a clip. Two clips are not a
validation: the other eight hand-read clips are the check before its readings count.

## How a cue clip is measured

For a short file with cues (one shown transition) the cue times are laid on the clip's own beat
grid (the service's tracker) and on its band levels (low under 150 Hz, mid, high over 2.5 kHz):

- **Length**: from the incoming's first fader or EQ move to the outgoing's last fader move, in
  bars at the clip's tempo. **Swap**: the cue that brings the incoming's lows in, in bars after
  the start, and its distance in beats from a bar's first beat.
- **Heard**: for the cue kinds that must show in the whole mix (a low cut or the lows coming
  back: 2 dB or more in the low band within a bar; a fader cut: 3 dB in some band), whether the
  audio moves at the cue. A slow EQ turn on one deck under another full track is not judged.
- **Detected**: the blind two-track fit on the same bars (4 reference bars each side), to check
  the technique detection against the label.

## What the first mixes gave

Ten clips with on-screen cues, from ten different DJs, one per clip, given these genres at
ingest: house 1, tech house 1, melodic house 1, UK garage 1, techno 2, hard techno 2, hard
trance 2.

- 298 cues read (63 different texts), 265 of them actions on a control; all but two of the
  texts parse (`cues.parse_action`). The reading was done from the contact sheets; 64 readings
  were flagged unsure by the reader (cut-off or tiny labels, pale colours), and the intro
  sentences, shown one word at a time, are only sampled.
- **The cue times match the audio where it can be judged**: 46 of 104 judged cues are heard at
  their time. By kind: a low cut 9 of 11, the lows brought back 4 of 8, fader cuts 29 of 46;
  filter sweeps 1 of 18 and slow low-EQ turns 0 of 7 (gradual moves, under 2 dB a bar: the
  test does not fit them, they are not wrong).
- **Technique detection against the labels**: the blind fit (`dj/setstats.py`) gave a technique
  for 7 of the 10 clips and agreed with the cue label in 3 of those 7 (three bass swaps found
  as bass swaps; two bass swaps and the filter blend read as a plain blend, the chop routine as
  a bass swap). For 3 clips the fit was too poor to say anything. It also reads the overlap
  shorter (3 to 13 bars) than the routine the cues show (17 to 42). So the blind technique
  split of a set is a rough figure: it tells a blend from a cut, and is right about a bass swap
  less than half the time. A clip has only a few bars of each track alone, which is the hard
  case; a set gives 16.
- The lows change hands in 9 of the 10 transitions. The swap falls within 0.35 beat of a
  bar's first beat in 4 of 9: the bass comes in on the one. (C: measured on the clips.)
- Lengths, first move to last move: 17 to 42 bars, median 25, for the nine blended
  transitions; the chop routine is not a blend. These are whole routines as the cues show
  them, longer than the audible overlap a blind measurement reports.

## The skills

Marks: **D** described by cues (count of transitions / mixes), **C** measured on the cue clips,
**M** measured in sets, **E** estimated. Bars are (shortest, usual, longest).

| Genre | Skill | Played as | Bars | Lows | Mids and highs | Effect, loop | When | Evidence |
|---|---|---|---|---|---|---|---|---|
| house | chop tease, then swap | `bass_swap` | 16-24-32 (C) | outgoing's lows cut, incoming's in on the one, late in the mix | the incoming cut in and out on the fader for single bars first; highs raised after the swap | echo on the way out; the incoming starts in a loop | build, peak | D 1/1 |
| tech house | swap early, wash out | `bass_swap` | 16-20-24 (C) | swapped early, on the phrase | incoming's low mids raised; outgoing high-passed and faded | high-pass and reverb on the outgoing | peak | D 1/1 |
| melodic house | long filter blend | `filter` | 24-30-32 (C) | no swap shown: the outgoing thins under the filter | the outgoing faded in steps over the whole blend | high-pass, reverb tail | calm, build | D 1/1 |
| UK garage | loop hold, then swap | `loop_bass` | 32-42-48 (C) | swapped late, after a filter on both decks | outgoing's EQ taken down band by band, trims traded | outgoing looped; high-pass, reverb, fade | build, peak | D 1/1 |
| techno | three-band trade | `blend` | 32-37-48 (C) | outgoing's lows taken down slowly, cut near the end | incoming's mids and highs raised as the outgoing's fall; no effects | none | calm, build | D 1/1 |
| techno | own build, then swap | `bass_swap` | 16-25-32 (C) | incoming's lows raised at the swap | a third deck cut in and out; a loop and a delay send make a build | delay, high-pass; incoming looped | build, peak | D 1/1 |
| hard techno | stepwise swap | `bass_swap` | 16-20-24 (C) | incoming's lows in at once while the outgoing is high-passed | incoming's mids and highs raised in small steps first | high-pass on the outgoing | peak | D 1/1 |
| hard techno | deck chops into the drop | `chop` | 4-8-16 (E) | outgoing's lows cut and returned around the chops | fader cuts between three decks, half-beat loops, a spinback into the drop | loops, spinback | peak | D 1/1 |
| hard trance | EQ swap, reverb out | `bass_swap` | 16-27-40 (C) | outgoing's lows cut after a short high-pass, incoming's in on the one | outgoing's mids taken down in steps first | outgoing looped, filtered, sent out under a reverb | build, peak | D 2/2 |

### Checked in sets (M)

Three recorded sets of one genre (hard trance, given at ingest; 3.1 hours, 148 to 156
BPM) were measured: two blind, one with chapter marks as its track list. 59 track changes, 23
of them passed the quality gate of the fit (39%); the numbers below are over those 23. The genre of
the clips and of two of the sets is the owner's word; the third set is filed here from what
is published about its DJ and is easy to move.

| What | Sets (M, 23 transitions) | The skill says (D, C) |
|---|---|---|
| technique | bass swap 43%, filter 26%, blend 26%, cut 4% | bass swap |
| overlap in bars (quartiles) | 11 - 20 - 26; 52% are 17 to 32 bars | 16 - 27 - 40 |
| lows | the incoming's lows are the last band in, in 41%; both sets of lows together for 1 bar (median) | swapped, on the one |
| swap on a phrase start | on the bar in 20%, within 2 bars in 60% (20 swaps) | on the phrase |
| mids and highs | the outgoing's are gone 10 and 16 bars after the swap (medians) | taken down in steps, then filtered out |
| tempo between tracks | median step 0.17%; over 3% in 4% | - |
| downbeat kept across the change | 94% (17) | - |
| kicks while both play | 1.1 ms wider than one track alone | - |
| tracks an hour | 19.3 | - |

The sets agree with the described skill on what matters: a bass swap is the most common
transition, it is a long one (about 20 bars), the lows are together for one bar at most, and
the outgoing stays on in the mids and highs long after the swap. The usual length of the skill
(27 bars, whole routine from the cues) is longer than the audible overlap in the sets (20):
plan with 16 to 24. That is the only genre with an M so far, and a weak one: 23 transitions,
a detection that agrees with labels in 3 of 7, and a blind search that finds more changes (25
and 18 in an hour) than the set with a known track list has (16), so some are section changes
inside a track. 70% of the measured transitions were flagged as over a breakdown, which is more
than is plausible: that flag is too eager and is not used for anything yet.

Four recorded sets on the house side (three house, one tech house, genre given at ingest; 4.2
hours, 125 to 130 BPM) were measured the same way, two with a track list and two blind. The
quality gate passes far fewer here: 17 of 82 changes (21%), and only 4 of 44 in the two sets
with a track list. The blind fit takes a short stretch of each track alone as its reference,
and a house track changes too much inside itself for that stretch to stand for it (fit errors
of 0.5 to 0.85 against a gate of 0.45). One of the sets was measured both ways: the blind search
found 14 changes where the track list has 22. Of the 14, 12 lie within a minute of a listed
change (5 within 20 seconds; six sit 42 to 47 seconds before one, about where the incoming
track would be brought in). So on house the blind search misses close to half of the changes
and invents few. House has no M:

| What | House (9 transitions) | Tech house (8 transitions) |
|---|---|---|
| overlap in bars (quartiles) | 7 - 16 - 22 | 4 - 16 - 18 |
| tempo between tracks | median step 0.05%, none over 3% | 0.07%, none over 3% |
| downbeat kept across the change | 88% (8) | 100% (8) |
| swap within 2 bars of a phrase start | 86% (7) | 80% (5) |
| tracks an hour | 17 | 27 |

Overlap, tempo step, downbeat and phrase position are measured directly and can be read as
such, within what 8 or 9 transitions can carry. The technique shares over so few (bass swap in
6 of 9 and 3 of 8) are no more than a hint. What the figures do not contradict: house sets
hold the tempo, keep the downbeat, and overlap for about 16 bars, with the swap near a phrase
start.

The fingerprint path (`dj_sets.py scan`, library tracks recognised in a set) is the second
check: where both tracks of a transition are in the library their keys, cue points and exact
tempos are known. It needs the fingerprint index of the library to be built first.

### A set's own tracks as references

A DJ's set holds few tracks of the library, so the fingerprint path seldom has both sides of a
transition. `mix_ingest.py references MIX` widens it for a set that comes with a track list
(chapter marks with titles, or a list in its description): each listed track is looked up
with the same yt-dlp the service downloads with, fingerprinted and analysed with the existing
code, and kept in a reference index of that set under `data/dj/sets/references/`, apart from
the library index. Nothing reaches the library, the sorter or `library.db`; the audio is
deleted after the scan unless `--keep-audio` is given. `DJ_REF_MAX_TRACKS` (40) and
`DJ_REF_MAX_MB` (1500) cap one set. The match thresholds are those of the library scan,
unchanged: a wrong match is worse than none, and a track that was fetched but is not found in
the set is counted on its own. There is no search in the app itself, only the downloader's.

First set tried (house, 59 minutes, 23 listed tracks):

| What | Count |
|---|---|
| listed tracks fetched | 12 of 23 (why the rest failed was not recorded in this run; it is now, and a refused request is tried once more) |
| fetched and found in the set | 5 of 12, each inside the slot the track list gives it: no wrong match |
| fetched but not in the set | 7 (4 of them listed as an edit or a remix: most likely another version than the search hit) |
| share of the set covered | 17% |
| transitions with both tracks known | 0 within 30 seconds of each other; one pair 35 seconds apart |
| transitions measured band by band | 0 |

That is not a gain yet. Two things stand in the way. The first search hit is probably often
another version than the one in the set, and a fingerprint does not match across versions. And a
found track is recognised only while it plays alone (80 to 150 seconds of each here): the
match stops where the next track is mixed in, which is the part to be measured. On the one
pair with both tracks known, the references give what the blind measurement cannot be sure of
(the outgoing left 192 seconds into the track, the incoming came in from its start, 130.3 to
135.0 BPM as played, same key), and the blind tempos of that change agree with them within
0.3%. The overlap itself is not measured by either. The next step would be to carry a found
track's time line on through the unmatched stretch (its speed and offset are known) and fit
the bands there; that is not built.

Without a track list there is nothing to look up: such a set can only be measured blind.
Recognising its tracks would need an outside recognition service, which this does not use.

### Mapped onto the code

- **Technique**: every skill is played as a technique the rulebook already has (`bass_swap`,
  `filter`, `blend`, `loop_bass`, `chop`); the effects are `fx.py` recipes (`filter_out`,
  `reverb_out`, `echo_out`, `echo_throw`, `hp_sweep`). A test holds the skills to that.
- **Densities and bans**: a genre uses the `taste.DENSITY`, `taste.BANS` and
  `fx.STYLE_RECIPES` row of its sub-profile (`skills.GENRES`): tech house its own row, melodic
  house the deep house row, UK garage the house row, bounce and hard trance the trance row.
- **No counterpart yet** (`skills.PROPOSALS`; nothing is built for them):
  the incoming starting in a loop and leaving it at the swap (4 of 10 transitions); the
  incoming teased on the fader before the mix (2); a short high-pass or low cut on the master
  just before the swap (2); the outgoing's EQ taken down band by band (3).

## Vibes: from a playlist or a kept group to a genre

`app/scripts/dj/vibes.py` maps a vibe name (a playlist, or a kept sub-group of the sorter) to a
genre, and two tracks' genres select the profile of their transition (`skills.profile`: the
rulebook style, the taste row, the skills).

- **The mapping is the owner's data**: `data/dj/vibes.json`, `{"vibe name": "genre"}`. A genre
  is one of `skills.GENRES` or a rulebook style; an empty value leaves a vibe unplaced on
  purpose.
- **A first guess** for names not in the file, from the genre names the name states
  (`vibes.GUESS_WORDS`, then the rulebook's own style words): whole names, the longest first,
  and only when the name states one genre. A name that states none, or lists several, stays
  **unplaced** and behaves exactly as today. `vibes.placement(names)` lists what is still to
  assign.
- **An entry can say more**: `{"genre": "house", "mixed": true}` for a vibe that holds more than
  its genre (worth splitting into kept groups in the sorter), `"assumed": true` for a placement
  the owner has not confirmed. `placement` lists both.
- **A kept group decides before its playlist**: the group is the finer vibe.
- **A mixed vibe is split per track**: with `"mixed": true` the vibe's own genre is not handed
  to its tracks. Each track is placed by itself, in this order: its own entry
  (`"tracks": {"<track id>": "genre"}`), the kept group of the sorter it is in, its artist
  (`"artists": {"name": "genre"}`, only when all the artists of the credit point to one
  genre). A track none of these place takes the vibe's `"fallback"` genre when one is named
  (what the vibe mostly holds), and otherwise stays unplaced and is mixed as before. This is the DJ's
  view only: no file or playlist is moved.
- **Hard trance** (`hard_trance`, about 150 BPM) is a genre of its own, apart from trance and
  from bounce: it has its own skill and its own measured sets, borrows nothing from either,
  and plays by the rulebook's trance rows where its skill says nothing.
- **Between two different genres** only the skills both know are used, at the shorter usual
  length; nothing genre-specific crosses over, and `rulebook.pair_style` still decides the
  style of the pair (the more cut-minded side). This is the careful choice: a genre's signature
  move is where it sounds wrong on a record from elsewhere, and the plain moves are in every
  style's rulebook anyway. A table of cross-genre moves can replace it once mixes that cross
  genres have been measured.

## In the planner: `DJ_SKILLS` (off by default)

With `DJ_SKILLS=1` the planner uses the vibes and the skills; without it nothing here is read
and a plan is the plan of before, track for track.

- **Genre per record** (`vibes.attach_pool`, the planner's one call): from the kept group it is
  in (the one lookup of `dj/sound.py`, `sound.track_groups`), else from its playlist, a mixed
  vibe per track as above; the vibes file is `vibes.json` next to the DJ's store. A record
  without a genre is mixed as before.
- **Moves of a transition**: the rulebook's moves for the pair, with the proven skills of the
  two genres in front (`skills.lead`, the planner's other call). A skill is proven with `MIN_LEAD` (5) transitions
  behind it; it leads only where the rulebook allows its technique in that situation (key,
  tempo gap, grid), not in a phase it does not belong to, and at its usual length kept inside
  the style's range. Between two genres only what both know is used, at the shorter length.
  The room on the two records still decides the final length, as for every move.
- **Never costs a set**: a broken vibes file or sorter folder is reported on stderr and the
  plan is made without the skills.
- **See what it does**: `python -m dj.tools.skills_compare --library ... --store ... --seed 3
  "house night 90 min"` plans one event with the setting off and on and lists the transitions
  that change technique or length, with the genres of the two records.

The planner holds no more than those two calls, and the rulebook, the set flow and the levels
are not touched: the skills are data beside the rulebook, and what they measure (usual overlap
in bars, how often the bass is swapped, where the swap sits in the phrase) is meant to end up
as numbers in the rulebook's own rows per style, not as a second set of rules.

Not done here: the effects, loops and EQ shapes a skill describes are not yet handed to the
performer; only the technique and the length lead. The four proposals above have no
counterpart in the engine.
