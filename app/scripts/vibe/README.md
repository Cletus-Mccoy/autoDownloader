# Vibe sorter

Sorts liked YouTube Music tracks into playlists by how they *sound*, learning
from the playlists you already made rather than genre tags or filenames.

Nothing here writes to YouTube. Stage 1 of the plan is a probe that answers a
question worth settling before building a router: **are your playlists actually
separable by audio?**

## Why a probe first

With 25+ playlists and single-label assignment, top-1 accuracy in the 30-50%
range is the expected outcome, not a failure. An automatic sorter doesn't need
top-1 accuracy — it needs high precision on the subset it's confident about,
and everything else left alone in Liked.

The probe measures exactly that: the precision/coverage curve, and a confusion
matrix showing which playlists the audio genuinely cannot tell apart. Those
pairs are separated by *when you made them* or *who showed you the track* —
information no embedding contains. Better to know that now.

## Running it

Auth comes from the service's existing `headers_auth.json`, so authenticate
through the web UI first.

Locally (recommended — this is a one-off analysis, not a scheduled job):

```powershell
# both files: the probe reuses the service's ytmusic_auth / download helpers
.venv\Scripts\pip install -r app\requirements.txt -r app\requirements-vibe.txt
$env:VIBE_APP_ROOT = "app"
$env:YTM_AUTH_DIR  = "app/data/auth"
.venv\Scripts\python app\scripts\vibe_probe.py --sample 30
```

Needs `yt-dlp` and `ffmpeg` on PATH (you already have both).

In the container:

```bash
docker compose -f app/docker-compose.yml exec ytmusic \
  sh -c "pip install -r /app/requirements-vibe.txt && python /app/scripts/vibe_probe.py --sample 30"
```

Useful flags: `--sample N` tracks per playlist, `--backend mfcc|effnet`,
`--workers N` parallel downloads, `--refresh-library` to re-read playlists,
`--skip-fetch` to reuse only cached audio, `--target-precision 0.9`.

Roughly 25 playlists x 30 tracks = 750 snippets, about 40-60 minutes on the
first run. Everything is cached by videoId, so re-runs and backend changes are
fast.

## Output

Written to `data/vibe/reports/`:

- `probe_<backend>.md` — accuracy, precision/coverage table, per-playlist
  thresholds, most-confused pairs
- `confusion_<backend>.csv` — the full matrix

## Backends

`mfcc` (default) is librosa summary statistics: no model download, works
anywhere, hears timbre and rhythm. Its numbers are a **lower bound** — if it
already separates your playlists, a stronger model will do better; if it
doesn't, retest with `effnet` before concluding two playlists are inseparable.

`effnet` is Essentia's discogs-effnet (1280-dim), trained on music similarity.
Needs `pip install essentia-tensorflow` and the model file:

```bash
curl -o app/data/vibe/discogs-effnet-bs64-1.pb \
  https://essentia.upf.edu/models/feature-extractors/discogs-effnet/discogs-effnet-bs64-1.pb
```

## The nightly run

`scripts/scheduler.py` — the existing cron entry, unchanged — now runs three
steps in order:

1. **Retrain** (`vibe_train.py --refresh-library --nested --max-new-audio 50`).
   Re-reads playlists, so every track placed from the review queue since last
   night becomes a training label. This is the whole feedback loop, and it
   needs no separate store: picking a playlist in the UI *is* the label.
   Labelled tracks without a vector are fetched and embedded as part of this
   step, under the same nightly cap, so a fresh container bootstraps itself
   over a few nights instead of waiting for someone to run the probe. The
   playlists take turns under the cap, so training starts after a few nights
   instead of waiting for the largest playlists to be complete. It
   needs `discogs-effnet-bs64-1.pb` in `data/vibe/` (see `embed.py`).
2. **Sort** (`vibe_route.py --execute --max-new-audio 50`). Files confident
   tracks, queues the rest. The cap bounds the nightly download; a backlog
   drains over several nights instead of one run fetching thousands.
3. **Download** — unchanged. It collects whatever is in the playlists, so
   anything filed in step 2 arrives the same night.

Order matters: sorting after downloading would leave every newly filed track
waiting a full day. Sorter failures are logged and stepped over — a stale model
or expired auth must never stop the downloader collecting what's already filed.

### A playlist to sort out

A playlist where songs wait until they get a real one is a pile, not a sound.
Mark it on the Misfiled page (*Playlists to sort out*; nothing is marked by
default and a name is never taken as a hint). From then on:

- all its songs are listed on the Misfiled page, with the model's two best
  guesses, however unsure. A song that is not embedded yet is listed without;
- the sorter does not learn it as a class, never files into it, and leaves it
  out of the overlap, typical-track and groups views;
- a liked song in it does not also show up under New likes.

A song is listed once, also when it is in two marked playlists or in a normal
one as well. *Keep* holds for all marked playlists it is in.

Nothing moves until you move it. A song you put in the playlist shows up after
the next nightly run, which is when the library is read. The choice is stored
as playlist ids in `data/vibe/review_playlists.json`.

The guesses need a trained model and at least two playlists that are not
marked. With all, or all but one, marked the nightly plan step stops before it
reaches them: the songs are still listed, without a guess or with the last one.

Env knobs: `VIBE_SORTER=false` disables steps 1-2; `VIBE_MAX_NEW_AUDIO` changes
the nightly fetch cap. The cap is per step: training, routing and the guesses for
a playlist to sort out each have their own, so a night can fetch up to three
times as much. A song that is downloaded already does not count: its snippet is
cut out of its own file, without a request to YouTube, at most
`VIBE_MAX_NEW_FROM_DOWNLOADS` (400) per step. Which file is which song is
remembered in `data/vibe/file_ids.json`, so only new files are opened.

## Modules

| file | role |
|---|---|
| `config.py` | paths and settings, all env-overridable |
| `library.py` | YTM playlists + liked tracks -> `library.json`, membership -> labels |
| `audio.py` | yt-dlp 60s mono 16kHz snippet cache, keyed by videoId |
| `embed.py` | pluggable embedding backends, cached per backend |
| `probe.py` | sample -> fetch -> embed -> cross-validate -> report |
| `train.py` | fetch/embed missing labelled tracks, fit, persist per-playlist thresholds |
| `route.py` | apply the model: place confident tracks, queue the rest |
| `remodel.py` | propose moves for misfiled tracks, and guesses for playlists to sort out |
| `review.py` | which playlists the owner marked as "to sort out" |
| `split_apply.py` | plan a split that takes effect, and its job file |
| `nightlock.py` | the nightly run and a split take turns |
| `recall.py` | take back automatic placements by playlists that lost their threshold |

## Design rules for the eventual router

1. **Add-only.** Never remove from a playlist, never unlike. The worst case is
   a track in the wrong place, fixed by hand — never silent data loss.
2. **Per-playlist thresholds, tuned for precision.** Below threshold, a track
   stays in Liked. Low coverage is correct behaviour, not a bug.
3. **Corrections are free training data.** Playlists are re-read every run, so
   a track you move by hand becomes a negative example next cycle.

## Data and secrets

Everything lands in `app/data/vibe/`, covered by the existing `app/data/*`
gitignore rule — including the generated `cookies.txt`, which carries
account-wide session tokens. Do not move this data outside `app/data/`.

## Local import

`scripts/vibe_local_import.py` files audio you already have (a CD rip, a bought
download) the same way the nightly sort files liked tracks: drop the files into
the import dir (`LOCAL_IMPORT_DIR`, default `/app/import`, any folder depth) and
run it. It loads the last training run's model and thresholds and calls
`route.decide`, so a file is filed only when its best playlist clears that
playlist's threshold. The piece model scores the whole file; a one-vector model
scores the middle snippet, as its training snippets were cut.

- **Filed:** moved into `downloads/<playlist folder>/Artist - Title.ext`. The
  player picks it up on its next scan. It has no videoId, so housekeeping counts
  it as unreadable and never moves it.
- **Not sure:** moved to the review dir (`LOCAL_REVIEW_DIR`, default
  `/app/local-review`) with the top 3 playlists in the state file and the
  decision ledger; file it by hand.
- **Duplicate** of a library track (same title, similar artist, length within
  3 s): left in the import dir.
- **Failed** (could not decode or embed): left in the import dir and retried on
  the next run.

The state file `data/vibe/local_import_state.json` keeps the sha256 of every
handled file, so later batches only touch new ones. Nothing is overwritten (a
name clash gets ` (1)`), nothing goes to YouTube, and a dry run is the default:

```bash
python /app/scripts/vibe_local_import.py            # report only
python /app/scripts/vibe_local_import.py --execute  # move the files
```

The container needs the import and review dirs mounted for this to be useful.

## Groups inside a playlist

`groups.py` finds the separate sounds inside a broad playlist (k-means on the
effnet vectors, only when every group has 10+ tracks, beats one cloud of the
same spread and comes back on random samples) and keeps the ones the owner
confirms as groups. A confirmed group stores its centroid, cutoff and margin,
so it stays the same group as the library grows.

A track joins a group only when it is near enough (cutoff) and clearly nearer
that group than any other kept group of its playlist (margin: the lead of the
group's own 30th-percentile member). Tracks between two sounds join no group
and stay only in their playlist. `VIBE_GROUP_MARGIN_PERCENTILE` sets the
percentile; `0` brings back the old rule, where such a track joins both groups.
Groups confirmed before the margin existed keep the old rule until they are
kept again. Measured by pooling two real playlists and splitting them again
(45 pairs, one owner's library): 96% of group members in the right group
instead of 93.5% (91% instead of 86% among the house and techno playlists),
with 60% of the tracks in a group instead of 75%.

When the local library and folder map are set (`LOCAL_IMPORT_LIBRARY_DIR`,
`LOCAL_IMPORT_FOLDER_MAP`), a playlist's own files in its mapped folder are
clustered with its YouTube tracks (those that have a vector from the
local-folder model): one library, one set of groups, and local files pass the
same cutoff and margin rule. On one library this took the playlists with
stable groups from 1 to 8. Local files take part only when their vectors come
from the same embedding backend as the YouTube ones; otherwise they are left
out and the log says so. When the downloads sit inside the local library, a
downloaded file counts once, as its YouTube track.

The owner works with them on the **Sorter page, Splits tab** (Groups was a tab of
its own before). A plot shows the playlist's YouTube tracks in the colour of
their group; a playlist the run has not checked shows a quick two-way cut instead:

- **Look for groups** runs `vibe_groups.py discover` in the background at idle
  priority (and `name` after it when `VIBE_LLM_URL` and `VIBE_LLM_MODEL` are
  set). **Look again everywhere** adds `--redo` for playlists that already have
  groups; their confirmed groups stay until new ones are kept.
- Each proposal shows its groups with their most typical tracks to play, the
  suggested names prefilled in editable fields, and a tick per group. **Keep
  the ticked groups** confirms them under the typed names; **Not now** hides the
  proposal in that browser until the next run.
- **Other name** next to a group's name field (when a model is set) asks for one
  new name for that group. It gets the group's typical tracks, those of the
  other groups for contrast, and every name to stay away from: offered before
  (`names_offered` in groups.json), used by another group, or kept in another
  playlist. Earlier suggestions stay one click away under the field.
- Local files among the typical tracks play in full like downloaded songs: the
  preview finds the file behind its key by the name in the local-folder index.
- Confirmed groups can be renamed or removed, and **Show tracks** lists each
  group's members.

The endpoints are `/api/sort/groups` (GET) and `/api/sort/groups/confirm`,
`rename`, `remove`, `another-name`, `discover` (POST) plus `/api/sort/groups/members`. Nothing
there touches YouTube, files or the sorter model; splitting does (next part).

### Splits that take effect

**Split the playlist** on groups that are already kept makes the split real. `split_apply.py` plans it, `sort_api.py` runs it in the background:

- a **private playlist per group** on YouTube Music, under the group's name. A
  group without songs there gets none until a later pass finds one;
- the group's songs **move** out of the source, by the same rule that decides
  membership (cutoff and margin) and with the same move as the review pages, so
  the ledger, the cached library and the downloaded file follow at once. Songs
  between two sounds, and songs without a sound analysis, stay;
- with a local library and folder map, the owner's **own files** directly in the
  playlist's folder go to `<folder>/<group>/`. Their analysis stays valid, and
  the local-folder model still counts them to the genre folder.

One song every 45 to 90 seconds (`SPLIT_PAUSE_MIN`, `SPLIT_PAUSE_MAX`), one
split at a time. Three refusals in a row stop it. The job is in
`data/vibe/split_jobs.json`: a restart goes on where it was, **Stop**,
**Continue** and **Undo the split** work at any point, and **Move new songs** runs
another pass for songs added or analysed since. Undo leaves the new playlists on
YouTube, empty. While a playlist is split its groups cannot be renamed or
removed: their names are playlists now. Only the owner's own playlists can be
split.

- **Cut off halfway** (a restart, or an add that worked with a remove that
  failed): the job notes an item before it moves. Continue and undo first look
  on YouTube, or on disk, where such an item really is.
- **Undo always ends.** What cannot go back (taken out of the group meanwhile, its
  old place taken, a playlist deleted) stays where it is, is counted on the page,
  and does not hold the groups.
- **The nightly run** and a split take turns (`nightlock.py`): the run waits for
  the one edit that is going on, the split until the run has read, sorted and
  downloaded.
- **Kept groups** go on holding the songs that moved, in `group_playlists.json` and
  the `.m3u` files. **Show tracks** on the page lists what is still in the source.
- A playlist made earlier is only made again when YouTube Music says it is gone.

Endpoints: `/api/sort/groups/apply` (`dry_run` counts only) and
`/api/sort/groups/apply/stop|continue|undo`.

**Nightly, after the downloads**, `vibe_groups.py nightly` computes the members
of every kept group and writes `data/vibe/group_playlists.json` in one piece
(on failure the previous file stays; the run log and the run's `failed_steps`
in `/api/runs` show it; a step that hangs is stopped after two hours). It never
splits again: new tracks join a kept group by its centre and cutoff. Local files
take part when `LOCAL_IMPORT_LIBRARY_DIR` and `LOCAL_IMPORT_FOLDER_MAP` are set
and the local-folder model has their vectors: a file joins the groups of the
playlist its folder maps to, with the local model's file key as id. Shape
(version 1):

```json
{"version": 1, "computed_at": "2026-12-19T03:41:07Z",
 "roots": {"youtube": "/app/downloads", "local": "/app/local-library"},
 "groups": [{"name": "...", "playlist": "...", "confirmed_at": "2026-12-17",
             "tracks": [{"id": "videoId or lf-...", "source": "youtube|local",
                         "artist": "...", "title": "...",
                         "path": "relative to roots[source], or null",
                         "similarity": 0.83}]}]}
```

After it, `vibe_groups.py refresh` brings the proposals (`groups.json`) up to
date: a playlist that is gone, renamed or kept drops out, a new one comes in, and
one whose songs changed by a tenth (at least five) is looked at again. The others
keep their groups, names and "Not now". `vibe_groups.py name --missing` then names
the new groups when an LLM is set.

Readers only read `group_playlists.json`. The player shows the groups under their playlist in
its Playlists tab (`scripts/group_playlists.py`, `/api/library/group-playlists`),
read-only. `GROUP_PLAYLISTS_M3U_DIR` (empty = off) makes the
same step write one `.m3u` per group there, removing only `.m3u` files it wrote
itself. When the media server sees the downloads somewhere else than this
container does (say they are a folder inside the local library on the NAS but
mounted apart here), `GROUP_PLAYLISTS_M3U_YOUTUBE_DIR` names where they appear
(`/app/local-library/youtube`), so the `.m3u` lines read `../youtube/...`.
`vibe_groups.py playlists --out DIR` still writes them by hand.
