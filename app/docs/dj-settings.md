# Resident DJ settings

Everything here is off by default: without it the DJ plays its "show" style as before. All of it is read when a set
is planned, so a changed variable needs a restart of the container and nothing else.

| Variable | Default | What it does |
|---|---|---|
| `DJ_SET_STYLE` | `show` | `clean`: long blends, one kick and one bassline at a time, nothing performed on top. Songs with a beginning and an end (rock, soul, downtempo, jazz) play out and follow each other; hip hop leaves after whole sections of lyrics. Bare cuts are a last resort. |
| `DJ_POOL_FRESH` | `off` | `on`: records heard or listed lately are rested and the crate is shuffled, so the same request gives another set. |
| `DJ_POOL_CURRENT_ONLY` | `off` | `on`: only tracks analysed by the newest analysis version. |
| `DJ_POOL_VOCALS_MEASURED` | `off` | `on`: hip hop, disco, pop and soul only use tracks with a measured vocal curve (see below), so no line is cut half way. |
| `DJ_TIMBRE_FILE` | none | Path of `timbre.json`: the order avoids a jump in sound between two records. `DJ_TIMBRE_WEIGHT` (1.0) scales it. |
| `DJ_ENDINGS_FILE` | `endings.json` next to `dj.db` | Where each full song really starts and ends. Used when the file exists. |

What we run: `DJ_SET_STYLE=clean`, `DJ_POOL_FRESH=on`, and the three measured files below.

## The measured files

Each tool reads the stores read-only, skips what is done and can be stopped and started again. Run them in the
container, from `/app/scripts`.

| File | Tool | Time per track | Needs |
|---|---|---|---|
| `data/dj/timbre.json` | `python -m dj.tools.timbre_fill` | about 2.5 s | nothing extra |
| `data/dj/endings.json` | `python -m dj.tools.endings_fill` | about 1 s, full songs only | nothing extra |
| vocal curves in `data/dj/hooks/manifest.json` | `python -m dj.tools.vocal_curve` | about 20 s | `sherpa-onnx` and the Spleeter 2-stems model files, neither of which is in this repo or the image |

None of the three is part of the nightly run yet.

## Asking for several genres

"a random mix of different genres, 1 hour" or "random mix of hip hop, rock and disco" plans one chapter per genre,
about five an hour, from calm to wild. Where two tempos do not fit, the leaving song rings out in an echo or a reverb
at its own tempo.

## Checking a change

`app/tests/fast/README.md`: tier 0 judges about 20 plans without audio, tier 1 renders the mixes of a plan with the
real engine and measures them. Both need a Docker host (`FAST_HOST`).
