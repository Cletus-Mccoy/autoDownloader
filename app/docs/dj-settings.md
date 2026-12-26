# Resident DJ settings

## Getting it working, step by step

1. **Open the player over https** (or on `localhost`). On plain `http://<address>` the browser withholds the audio
   features the DJ needs. It then plays a simpler engine: no key lock, effects as plain cuts, short dropouts. The DJ
   tab shows a red notice when that happens.
2. **Set these variables and restart the container:**

   | Variable | Value | Why |
   |---|---|---|
   | `DJ_SET_STYLE` | `clean` | the new mixing style |
   | `DJ_POOL_FRESH` | `on` | the same request gives another set each time |
   | `DJ_TIMBRE_FILE` | `/app/data/dj/timbre.json` | the order avoids jumps in sound |
   | `DJ_ANALYZE_NIGHTLY` | `on` | analyses new tracks at night, then measures the two files below |
   | `DJ_LEARN_NIGHTLY` | `on` | learns from the Good transition and Not this one buttons |

3. **Give it a first run by hand**, or wait: the nightly run does 100 tracks a night (`DJ_ANALYZE_NIGHTLY_LIMIT`).
   Both commands can be stopped and started again.

   ```bash
   docker exec downloader python /app/scripts/dj_analyze.py --limit 0    # 20 to 60 s a track
   docker exec downloader python /app/scripts/dj_measure.py              # 2 to 3 s a track
   ```

4. **Check it.** `docker exec downloader python /app/scripts/dj_analyze.py --status` prints how many tracks are ready.
   In the DJ tab ask for "a random mix of different genres, 1 hour". You should see about five genres one after the
   other, most mixes marked as a blend, a bass swap or a segue, and no red notice.

The DJ only knows genres from the playlist (folder) names, so names that say the genre work best. A genre with a few
dozen analysed tracks already fills an hour; with fewer, sets repeat records or come out short.

If a set sounds wrong, look at the notice first (step 1), then at the number of analysed tracks (step 4). To go back,
remove `DJ_SET_STYLE` and restart: nothing is stored that the old style cannot read.

## All settings

Everything here is off by default: without it the DJ plays its "show" style as before.

| Variable | Default | What it does |
|---|---|---|
| `DJ_SET_STYLE` | `show` | `clean`: long blends, one kick and one bassline at a time, nothing performed on top. Songs with a beginning and an end (rock, soul, downtempo, jazz) play out and follow each other; hip hop leaves after whole sections of lyrics. Bare cuts are a last resort. |
| `DJ_POOL_FRESH` | `off` | `on`: records heard or listed lately are rested and the crate is shuffled, so the same request gives another set. |
| `DJ_POOL_CURRENT_ONLY` | `off` | `on`: only tracks analysed by the newest analysis version. |
| `DJ_POOL_VOCALS_MEASURED` | `off` | `on`: hip hop, disco, pop and soul only use tracks with a measured vocal curve (see below), so no line is cut half way. |
| `DJ_TIMBRE_FILE` | none | Path of `timbre.json`: the order avoids a jump in sound between two records. `DJ_TIMBRE_WEIGHT` (1.0) scales it. |
| `DJ_ENDINGS_FILE` | `endings.json` next to `dj.db` | Where each full song really starts and ends. Used when the file exists. |

## The measured files

| File | Made by | Time per track |
|---|---|---|
| `data/dj/timbre.json`: how each record sounds | `dj_measure.py`, nightly | about 2.5 s |
| `data/dj/endings.json`: where a song really starts and ends | `dj_measure.py`, nightly, songs that play out only | about 1 s |
| vocal curves in `data/dj/hooks/manifest.json` | `dj/tools/vocal_curve.py`, by hand | about 20 s |

The nightly step runs when `DJ_ANALYZE_NIGHTLY` is on and `DJ_SET_STYLE` is `clean`. The vocal curves are optional: they
let hip hop and pop leave exactly between two lines. They need `sherpa-onnx` and the Spleeter 2-stems model files, and
neither is in this repo or the image. Leave `DJ_POOL_VOCALS_MEASURED` off without them, or those genres drop out.

## Asking for several genres

"a random mix of different genres, 1 hour" or "random mix of hip hop, rock and disco" plans one chapter per genre,
about five an hour, from calm to wild. Where two tempos do not fit, the leaving song rings out in an echo or a reverb
at its own tempo.

## Checking a change

`app/tests/fast/README.md`: tier 0 judges about 20 plans without audio, tier 1 renders the mixes of a plan with the
real engine and measures them. Both need a Docker host (`FAST_HOST`).
