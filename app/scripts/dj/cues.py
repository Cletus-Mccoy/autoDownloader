"""Cues in a mix: what a recording says about its own transitions.

A plain recorded set is measured blind (dj/setstats.py). Many mixes carry more:
text burned into the picture in time with what the DJ does ("bass swap", "low
EQ out", "loop 4 beats"), chapter marks or a track list, captions. This module
turns those into cues with a time, and lines them up with the audio, so a
measured transition can also carry the name someone gave it and the action
that was shown. Cues only add labels and evidence to the same record; a mix
without any is still measured.

Reading the text off a picture is not done here: `write_sheets` lays the
frames that carry text out as numbered contact sheets for a reader (a person
or a vision model), and `parse_action` turns what was read into the fields the
Resident DJ uses. Needs ffmpeg for video; everything else is numpy.
"""

import os
import re
import subprocess

import numpy as np

SHEET_FPS = 2.0
SHEET_WIDTH = 240
WHITE = 200                # every colour channel above this: the white of burned-in text and its outline
EDGE = 70                  # grey step that counts as a hard edge (text has them, stage lights do not)
TEXT_PIXELS = 60           # a frame with this many text pixels may carry a cue
STATIC_SHARE = 0.5         # text pixels lit in this share of the frames are a logo or a legend, not a cue
CHOP_CUES = 8              # this many fader cuts in one transition: the DJ chops between the decks
FROZEN_DIFF = 1.5          # mean change per pixel under this between two frames: the picture stands still


def video_size(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    parts = [p for p in out.strip().split(",") if p]
    return (int(parts[0]), int(parts[1])) if len(parts) >= 2 else None


def read_frames(path, fps=SHEET_FPS, width=SHEET_WIDTH, start=None, seconds=None):
    """(n, height, width, 3) uint8 frames at `fps`; an empty array for a file without a picture.
    `start` and `seconds` take a window out of a long video."""
    size = video_size(path)
    if not size:
        return np.zeros((0, 2, width, 3), dtype=np.uint8)
    height = int(round(size[1] * width / size[0] / 2)) * 2
    window = (["-ss", str(start)] if start else []) + ["-i", path] + (["-t", str(seconds)] if seconds else [])
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error"] + window + ["-vf", f"fps={fps},scale={width}:{height}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width, 3)


def text_mask(frame):
    """Pixels that look like burned-in text: white, within two pixels of a hard edge."""
    x = frame.astype(np.int16)
    white = x.min(axis=2) > WHITE
    grey = x.sum(axis=2) // 3
    edge = (np.abs(np.diff(grey, axis=1, prepend=grey[:, :1])) > EDGE) | \
           (np.abs(np.diff(grey, axis=0, prepend=grey[:1])) > EDGE)
    near = edge.copy()
    for s in (1, 2):
        near[:, s:] |= edge[:, :-s]
        near[:, :-s] |= edge[:, s:]
        near[s:] |= edge[:-s]
        near[:-s] |= edge[s:]
    return white & near


def text_frames(frames, least=TEXT_PIXELS):
    """Indices of the frames that may carry a cue: enough text pixels once the
    static ones (a logo, a legend) are taken out, plus one frame either side."""
    if not len(frames):
        return []
    masks = np.stack([text_mask(f) for f in frames])
    static = masks.mean(axis=0) > STATIC_SHARE
    count = (masks & ~static).reshape(len(frames), -1).sum(axis=1)
    hit = count >= least
    keep = hit.copy()
    keep[1:] |= hit[:-1]
    keep[:-1] |= hit[1:]
    return [int(i) for i in np.nonzero(keep)[0]]


def frozen_spans(frames, fps=SHEET_FPS, least=1.0):
    """[(from, to)] seconds where the picture stands still (a paused clip under a commentary)."""
    if len(frames) < 2:
        return []
    diff = np.array([np.abs(frames[i].astype(np.int16) - frames[i - 1]).mean() for i in range(1, len(frames))])
    still = np.concatenate([[False], diff < FROZEN_DIFF])
    spans, start = [], None
    for i, s in enumerate(np.append(still, False)):
        if s and start is None:
            start = i - 1
        elif not s and start is not None:
            if (i - 1 - start) / fps >= least:
                spans.append((round(start / fps, 2), round((i - 1) / fps, 2)))
            start = None
    return spans


_DIGITS = {"0": "111101101101111", "1": "010110010010111", "2": "111001111100111", "3": "111001111001111",
           "4": "101101111001001", "5": "111100111001111", "6": "111100111101111", "7": "111001001001001",
           "8": "111101111101111", "9": "111101111001111"}


def stamp(frame, number, scale=3):
    """The frame with its number drawn in the top left corner (yellow on black)."""
    out = frame.copy()
    text = str(int(number))
    h, w = 5 * scale + 4, (4 * len(text)) * scale + 4
    out[:h, :w] = 0
    for k, ch in enumerate(text):
        bits = np.array([int(b) for b in _DIGITS[ch]], dtype=bool).reshape(5, 3)
        big = np.kron(bits, np.ones((scale, scale), dtype=bool))
        y, x = 2, 2 + k * 4 * scale
        out[y:y + big.shape[0], x:x + big.shape[1]][big] = (255, 255, 0)
    return out


def sheets(frames, keep, cols=8, rows=4):
    """Contact sheets (arrays) of the kept frames in order, each stamped with its frame index."""
    if not len(keep):
        return []
    h, w = frames.shape[1:3]
    out = []
    for start in range(0, len(keep), cols * rows):
        sheet = np.zeros((rows * h, cols * w, 3), dtype=np.uint8)
        for k, i in enumerate(keep[start:start + cols * rows]):
            r, c = divmod(k, cols)
            sheet[r * h:(r + 1) * h, c * w:(c + 1) * w] = stamp(frames[i], i)
        out.append(sheet)
    return out


def write_sheets(frames, keep, prefix, cols=8, rows=4):
    """PNG files `prefix`-NN.png of the sheets (through ffmpeg); returns their paths."""
    paths = []
    os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)
    for n, sheet in enumerate(sheets(frames, keep, cols, rows)):
        path = f"{prefix}-{n:02d}.png"
        h, w = sheet.shape[:2]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                        "-i", "-", "-frames:v", "1", path], input=sheet.tobytes(), check=True)
        paths.append(path)
    return paths


# ── what a cue says ─────────────────────────────────────────────────────
# A cue text is short and close to a fixed vocabulary ("low-eq decrease", "cuts in fader",
# "high pass filter", "sets loop", "echo"). parse_action maps it onto: the control touched,
# the band (for EQ), the direction, and whether it is on the master.
_CONTROL_WORDS = (
    ("spin", ("back spin", "backspin", "spinback", "spin back")),
    ("brake", ("brake", "slow-down", "slow down", "vinyl stop")),
    ("loop", ("loop", "roll")),
    ("cue", ("hot cue", "hot-cue", "cue")),
    ("fx", ("reverb", "echo", "delay", "fx", "send", "flanger", "phaser", "noise", "gate", "crush", "resonance")),
    ("filter", ("filter", "high pass", "low pass", "hpf", "lpf")),
    ("eq", ("eq", "low-cut", "low cut", "low-end", "low end", "low-mid", "high-mid", "low-swap", "low swap",
            "bass swap", "bass", "mids", "highs", "lows")),
    ("fader", ("fader", "fade", "crossfader", "cuts in", "cuts out")),
    ("trim", ("trim", "gain")),
    ("tempo", ("beat match", "beatmatch", "pitch", "tempo", "jog", "nudge", "sync")),
)
_IN_WORDS = ("increase", "in", "on", "up", "sets", "open", "opening", "back in", "brings")
_OUT_WORDS = ("decrease", "out", "off", "cut", "cuts", "exits", "down", "kill", "resets", "close")


def _has(text, word):
    return re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text) is not None


def parse_action(text):
    """{control, band, direction, master, fx} for one cue text; control None when it names none."""
    t = re.sub(r"[*()?]", " ", str(text).lower())
    t = re.sub(r"\s+", " ", t).strip()
    control = next((name for name, words in _CONTROL_WORDS if any(_has(t, w) for w in words)), None)
    if control == "loop" and _has(t, "hot-cue loop"):
        control = "loop"
    band = None
    if re.search(r"low-mid|high-mid|mid-eq|\bmids?\b", t):
        band = "mid"
    elif re.search(r"\blow|\bbass", t) and not _has(t, "low pass"):
        band = "low"
    elif re.search(r"\bhigh", t) and not _has(t, "high pass"):
        band = "high"
    direction = None
    if any(_has(t, w) for w in ("cuts in", "fade in", "fade-in", "back in", "brings in")):
        direction = "in"
    elif re.search(r"\bcuts?\b|-cut\b", t) or any(_has(t, w) for w in _OUT_WORDS):
        direction = "out"
    elif any(_has(t, w) for w in _IN_WORDS):
        direction = "in"
    if _has(t, "resets") or _has(t, "opening"):
        direction = "out"                   # a control going back to neutral: the effect ends
    if control == "filter" and direction is None:
        direction = "in"                    # a filter named without more is being applied
    if control == "fx" and direction is None:
        direction = "in"
    kind = next((w for w in ("reverb", "echo", "delay", "noise", "flanger", "phaser", "gate") if _has(t, w)), None)
    if control == "filter":
        kind = "low_pass" if _has(t, "low pass") or _has(t, "lpf") else "high_pass"
    return {"control": control, "band": band, "direction": direction, "master": _has(t, "master"), "fx": kind}


def actions(cues, fps=SHEET_FPS):
    """The label and caption cues as timed actions: {t0, t1, deck, text, control, band, direction, master, fx}.
    `deck` is whatever the reader could tell apart (a colour, a number, a side); comments are left out."""
    out = []
    for cue in cues:
        if cue.get("kind") == "comment":
            continue
        act = parse_action(cue.get("text", ""))
        if act["control"] is None:
            continue
        t0 = cue["t0"] if "t0" in cue else cue["from"] / fps
        t1 = cue["t1"] if "t1" in cue else (cue["to"] + 1) / fps
        deck = cue.get("deck", cue.get("colour"))
        out.append({"t0": round(float(t0), 2), "t1": round(float(t1), 2), "deck": deck,
                    "text": re.sub(r"[*]", "", cue.get("text", "")).strip(), **act})
    return sorted(out, key=lambda a: (a["t0"], a["t1"]))


def roles(acts):
    """(outgoing deck, incoming deck) from the actions: the incoming is brought in first (a
    fade in, a cut in) and is still there at the end; the outgoing is the one taken out last."""
    decks = [a["deck"] for a in acts if a["deck"] and not a["master"] and a["deck"] not in ("white", "other")]
    if not decks:
        return None, None
    score = {}
    for a in acts:
        d = a["deck"]
        if d not in decks or a["control"] not in ("fader", "eq", "trim"):
            continue
        late = a["t0"] / max(acts[-1]["t1"], 1e-6)
        sign = 1 if a["direction"] == "in" else -1 if a["direction"] == "out" else 0
        score[d] = score.get(d, 0.0) + sign * (0.5 + late)
    if len(score) < 2:
        return None, None
    ranked = sorted(score, key=score.get)
    return ranked[0], ranked[-1]


def describe(acts):
    """One transition as the cues tell it: the roles, the key moments (seconds) and what was used.

    start: the incoming's first fader or EQ move; swap: the incoming's lows come in (or the
    outgoing's lows are cut when that is all that is shown); end: the outgoing's last fader
    move. `label`: cut, bass_swap, filter or blend, by the same meaning as the blind measurement."""
    out_deck, in_deck = roles(acts)
    mine = [a for a in acts if a["control"] != "tempo"]
    first_in = [a for a in mine if a["deck"] == in_deck and a["control"] in ("fader", "eq", "trim")
                and a["direction"] == "in"]
    lows_in = [a for a in mine if a["deck"] == in_deck and a["band"] == "low" and a["direction"] == "in"]
    lows_out = [a for a in mine if a["deck"] == out_deck and a["band"] == "low" and a["direction"] == "out"]
    swap_cue = [a for a in mine if "swap" in a["text"]]
    last_out = [a for a in mine if a["deck"] == out_deck and a["control"] == "fader" and a["direction"] == "out"]
    start = first_in[0]["t0"] if first_in else None
    swap = (swap_cue[0]["t0"] if swap_cue else lows_in[0]["t0"] if lows_in
            else lows_out[-1]["t0"] if lows_out else None)
    end = last_out[-1]["t1"] if last_out else None
    filters = [a for a in mine if a["control"] == "filter" and a["direction"] == "in"]
    fx = sorted({a["fx"] for a in mine if a["control"] == "fx" and a["fx"]})
    loops = [a for a in mine if a["control"] == "loop"]
    chops = [a for a in mine if a["control"] == "fader" and re.search(r"\bcuts?\b", a["text"])]
    used = {"filter_out": any(a["deck"] == out_deck or a["master"] for a in filters),
            "filter_in": any(a["deck"] == in_deck for a in filters),
            "fx": fx, "loop_out": any(a["deck"] == out_deck for a in loops),
            "loop_in": any(a["deck"] == in_deck for a in loops),
            "fader_chops": len(chops), "spin": any(a["control"] == "spin" for a in mine),
            "brake": any(a["control"] == "brake" for a in mine),
            "eq_bands_out": sorted({a["band"] for a in mine if a["deck"] == out_deck and a["control"] == "eq"
                                    and a["band"] and a["direction"] == "out"}),
            "eq_bands_in": sorted({a["band"] for a in mine if a["deck"] == in_deck and a["control"] == "eq"
                                   and a["band"] and a["direction"] == "in"})}
    span = (end - start) if start is not None and end is not None else None
    fades = [a for a in mine if a["control"] == "fader" and not re.search(r"\bcuts?\b", a["text"])]
    decks = len({a["deck"] for a in mine if a["deck"] and a["deck"] not in ("white", "other")})
    if len(chops) >= CHOP_CUES and (decks >= 3 or len(chops) > 2 * len(fades) + 8):
        label = "chop"                      # fader cuts between the decks carry the whole move
    elif lows_in or swap_cue or (lows_out and "low" in used["eq_bands_out"] and fades):
        label = "bass_swap"
    elif not fades and chops:
        label = "cut"
    elif used["filter_out"] and fades:
        label = "filter"
    else:
        label = "blend"
    return {"out_deck": out_deck, "in_deck": in_deck, "start": start, "swap": swap, "end": end,
            "seconds": round(span, 2) if span is not None else None, "label": label, "used": used,
            "decks": decks}


# ── cues from text ──────────────────────────────────────────────────────
_STAMP = re.compile(r"(?<!\d)(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?!\d)")


def tracklist_times(text):
    """Change times (seconds) from a track list with time stamps, one per line ("12:34 Artist -
    Title", "[1:02:03] ..."); [] when the text has fewer than three stamped lines in order."""
    times = []
    for line in str(text or "").splitlines():
        m = _STAMP.search(line)
        if m:
            times.append(int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)))
    ordered = all(b > a for a, b in zip(times, times[1:]))
    return [float(t) for t in times] if len(times) >= 3 and ordered else []


def chapter_times(chapters):
    """Change times from chapter marks ([{start_time, ...}]), as a downloader's metadata gives them."""
    times = sorted({float(c["start_time"]) for c in chapters or [] if c.get("start_time") is not None})
    return times if len(times) >= 3 else []


# ── cues against the audio ──────────────────────────────────────────────
def bar_position(t, beats, downbeat_idx):
    """(bar number, beat in the bar 0-3.99) of a time on a beat grid; None outside it."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 2 or len(downbeat_idx) == 0 or t < beats[0] or t > beats[-1]:
        return None
    k = int(np.searchsorted(beats, t, side="right") - 1)
    k = min(k, len(beats) - 2)
    frac = (t - beats[k]) / max(beats[k + 1] - beats[k], 1e-6)
    bar = int(np.searchsorted(downbeat_idx, k, side="right") - 1)
    if bar < 0:
        return None
    return bar, round(float(k - downbeat_idx[bar] + frac), 2)


def level_step(times, level_db, t, seconds):
    """dB after minus dB before a moment, each averaged over `seconds`; None at the edges."""
    before = level_db[(times >= t - seconds) & (times < t)]
    after = level_db[(times >= t) & (times < t + seconds)]
    if len(before) < 2 or len(after) < 2:
        return None
    return round(float(after.mean() - before.mean()), 1)


def align(description, acts, beats, downbeat_idx, times, bands_db):
    """The cue-told transition measured on the clip's own audio: its length in bars, where the
    lows swap in the bar, and what each band's level does at the swap and at every EQ, filter
    or fader cue. `bands_db`: {low, mid, high} dB per frame at `times`."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 8:
        return {}
    beat = float(np.median(np.diff(beats)))
    bar = 4 * beat
    out = {"bpm": round(60.0 / beat, 1)}
    start, swap, end = description.get("start"), description.get("swap"), description.get("end")
    if start is not None and end is not None and end > start:
        out["bars"] = round((end - start) / bar, 1)
    if start is not None and swap is not None and swap >= start:
        out["swap_after_bars"] = round((swap - start) / bar, 1)
    if swap is not None:
        pos = bar_position(swap, beats, downbeat_idx)
        if pos:
            out["swap_beats_from_bar"] = round((pos[1] + 2.0) % 4.0 - 2.0, 2)     # 0 = on a bar's first beat
        out["swap_low_step_db"] = level_step(times, bands_db["low"], swap, 2 * bar)
    steps = []
    for a in acts:
        if a["control"] not in ("eq", "filter", "fader") or a["direction"] is None:
            continue
        band = a["band"] or ("low" if a["control"] == "filter" else None)
        row = {"t": a["t0"], "text": a["text"], "deck": a["deck"]}
        for name in ("low", "mid", "high"):
            row[name] = level_step(times, bands_db[name], a["t0"], bar)
        # heard: only the moves that must show in the whole mix are judged. A low-band cue moves the
        # lows its way by 2 dB or more within a bar; a fader cut moves some band by 3 dB or more.
        # (An EQ turn on one deck under another full track is not expected to show.)
        if band == "low" and a["control"] in ("eq", "filter") and row["low"] is not None and "swap" not in a["text"]:
            row["heard"] = bool(row["low"] >= 2.0 if a["direction"] == "in" else row["low"] <= -2.0)
        elif a["control"] == "fader" and re.search(r"\bcuts?\b", a["text"]):
            moved = [abs(row[k]) for k in ("low", "mid", "high") if row[k] is not None]
            if moved:
                row["heard"] = bool(max(moved) >= 3.0)
        steps.append(row)
    out["steps"] = steps
    judged = [r["heard"] for r in steps if "heard" in r]
    if judged:
        out["cues_heard"] = [int(sum(judged)), len(judged)]
    return out
