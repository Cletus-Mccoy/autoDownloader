"""Read the cues off a video's picture with a vision model (optional, off by default).

dj/cues.py lays the frames that carry burned-in text out as contact sheets for a person to
read. This does the reading with a model instead: any OpenAI-compatible chat endpoint that
takes pictures (a local Ollama or llama.cpp server, a gateway). Nothing is configured by
default; the endpoint and the model come from arguments or from DJ_VISION_BASE_URL,
DJ_VISION_MODEL and, when the endpoint wants a key, DJ_VISION_KEY_FILE.

The picture is read in windows, so a long video does not have to fit in memory. In a window:

- the frames that may carry a cue are found as for the sheets (cues.text_frames);
- consecutive frames whose text looks the same form one group, and one frame of a group is
  sent to the model: a label that stays on screen for eight seconds is read once;
- the model answers with the texts and their colours; the same text in the same colour in
  consecutive groups becomes one cue {from, to, text, colour}.

The output is the cues file `mix_ingest measure --cues` takes, plus the raw answers, so a
reading can be checked or parsed again without the model.
"""

import base64
import json
import os
import re
import struct
import urllib.request
import zlib

import numpy as np

from . import cues as cuelib

READ_WIDTH = 480           # picture width sent to the model: small labels stay legible
WINDOW_SECONDS = 120       # the picture is read in windows of this length
SAME_TEXT = 0.3            # share of text pixels that may differ between two frames of one group
GROUP_FRAMES = 12          # a group is read again after this many frames (6 s): a label that changes in place
BRIDGE_FRAMES = 1          # a cue may miss this many frames and still be one cue
LEGEND_SHARE = 0.6         # a text in this share of the answers is a legend or a logo, not a cue

PROMPT = (
    "This is one frame of a video that explains how a DJ mixes two tracks. Short text labels are "
    "drawn on the picture; each names what the DJ does at this moment (for example: low-cut, "
    "fade in, cuts fader, sets loop, high pass filter). List every text label you can read. "
    "For each give the exact text and the colour of the label (its fill or outline: one plain "
    "colour word). Do not list a legend, a logo, a watermark, or text that belongs to the filmed "
    "scene. Answer with JSON only: {\"labels\": [{\"text\": \"...\", \"colour\": \"...\"}]}. "
    "If there is no label, answer {\"labels\": []}."
)


def config(url=None, model=None, key_file=None):
    """{url, model, key} from the arguments, then the environment; None when no endpoint is set."""
    url = url or os.getenv("DJ_VISION_BASE_URL", "")
    model = model or os.getenv("DJ_VISION_MODEL", "")
    if not url or not model:
        return None
    key = None
    key_file = key_file or os.getenv("DJ_VISION_KEY_FILE", "")
    if key_file and os.path.isfile(key_file):
        with open(key_file) as f:
            key = f.read().strip() or None
    return {"url": url, "model": model, "key": key}


def png(frame):
    """A (height, width, 3) uint8 frame as PNG bytes."""
    h, w = frame.shape[:2]
    raw = b"".join(b"\x00" + frame[y].tobytes() for y in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def ask_vision(image, llm, prompt=PROMPT, timeout=120):
    """The model's answer (text) to `prompt` about one PNG picture."""
    picture = "data:image/png;base64," + base64.b64encode(image).decode()
    body = json.dumps({
        "model": llm["model"], "temperature": 0, "max_tokens": 400,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                  {"type": "image_url", "image_url": {"url": picture}}]}],
    }).encode()
    headers = {"Content-Type": "application/json"}
    if llm.get("key"):
        headers["Authorization"] = "Bearer " + llm["key"]
    req = urllib.request.Request(llm["url"].rstrip("/") + "/chat/completions", data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)["choices"][0]["message"]["content"]


def parse_reply(text):
    """[{text, colour}] from a model's answer; [] for anything that is not the asked JSON."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return []
    try:
        labels = json.loads(match.group(0)).get("labels", [])
    except (ValueError, AttributeError):
        return []
    out = []
    for label in labels if isinstance(labels, list) else []:
        if isinstance(label, dict) and str(label.get("text", "")).strip():
            out.append({"text": " ".join(str(label["text"]).split()),
                        "colour": str(label.get("colour", label.get("color", ""))).strip().lower() or None})
    return out


def groups(frames, least=cuelib.TEXT_PIXELS, same=SAME_TEXT, longest=GROUP_FRAMES):
    """[(first, last)] runs of frames that carry the same text, as far as the pixels tell:
    the text pixels (static ones, a legend or a logo, left out) differ by less than `same`."""
    if not len(frames):
        return []
    masks = np.stack([cuelib.text_mask(f) for f in frames])
    static = masks.mean(axis=0) > cuelib.STATIC_SHARE
    moving = masks & ~static
    count = moving.reshape(len(frames), -1).sum(axis=1)
    out, start = [], None
    for i in range(len(frames)):
        if count[i] < least:
            if start is not None:
                out.append((start, i - 1))
                start = None
            continue
        if start is None:
            start = i
            continue
        changed = int((moving[i] ^ moving[i - 1]).sum()) / max(int(count[i]), int(count[i - 1]), 1)
        if changed > same or i - start >= longest:
            out.append((start, i - 1))
            start = i
    if start is not None:
        out.append((start, len(frames) - 1))
    return out


def _key(label):
    return re.sub(r"[^a-z0-9]+", " ", label["text"].lower()).strip(), label.get("colour")


def merge(readings, fps=cuelib.SHEET_FPS, bridge=BRIDGE_FRAMES, legend=LEGEND_SHARE):
    """Cues from the group readings [{from, to, labels}]: the same text in the same colour in
    groups that follow each other is one cue. A text in most of the answers is a legend."""
    seen = {}
    for r in readings:
        for key in {_key(label) for label in r["labels"]}:
            seen[key] = seen.get(key, 0) + 1
    legends = {key for key, n in seen.items() if len(readings) >= 5 and n / len(readings) > legend}
    open_cues, done = {}, []
    for r in sorted(readings, key=lambda r: r["from"]):
        for label in r["labels"]:
            key = _key(label)
            if key in legends or not key[0]:
                continue
            cue = open_cues.get(key)
            if cue and r["from"] - cue["to"] <= bridge + 1:
                cue["to"] = max(cue["to"], r["to"])
            else:
                if cue:
                    done.append(cue)
                open_cues[key] = {"from": r["from"], "to": r["to"], "text": label["text"],
                                  "colour": label.get("colour"), "kind": "label"}
    done += list(open_cues.values())
    return {"fps": fps, "cues": sorted(done, key=lambda c: (c["from"], c["to"]))}


def read_video(path, ask, fps=cuelib.SHEET_FPS, width=READ_WIDTH, window=WINDOW_SECONDS, duration=None,
               read_frames=cuelib.read_frames, out=None):
    """All readings of a video: [{from, to, frame, labels, raw}] with frame numbers at `fps`.
    `ask(png_bytes)` returns the model's answer for one picture."""
    readings, offset, start = [], 0, 0.0
    while duration is None or start < duration:
        frames = read_frames(path, fps=fps, width=width, start=start, seconds=window)
        if not len(frames):
            break
        small = frames[:, ::2, ::2]
        for first, last in groups(small):
            mid = (first + last + 1) // 2
            raw = ask(png(frames[mid]))
            readings.append({"from": offset + first, "to": offset + last, "frame": offset + mid,
                             "labels": parse_reply(raw), "raw": raw})
        if out:
            out(f"  read to {start + len(frames) / fps:.0f} s: {len(readings)} pictures")
        if len(frames) < int(window * fps):
            break
        offset += len(frames)
        start += window
    return readings
