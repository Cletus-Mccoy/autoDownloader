"""Resident DJ, reading cues with a vision model (dj/cue_reader.py): which pictures are sent,
what is made of the answers, and the request to an OpenAI-compatible endpoint (a fake one).
Generated frames only; no model, no network beyond the loopback."""
import base64
import http.server
import json
import struct
import threading
import zlib

import numpy as np

from dj import cue_reader
from dj.tools import mix_ingest

H, W = 128, 96


def _frame(seed, text=None, legend=True):
    """A moving glow; `text` 0 or 1 draws one of two different labels; a legend sits still."""
    y, x = np.mgrid[0:H, 0:W]
    cx = 20 + (seed * 7) % 56
    glow = 215.0 * np.exp(-((x - cx) ** 2 + (y - 30) ** 2) / 240.0)
    f = np.repeat((40 + glow).astype(np.uint8)[:, :, None], 3, axis=2)
    if text is not None:
        top = 60 + 30 * text
        f[top:top + 20, 16:80] = 0
        f[top + 4:top + 16, 20:76:4] = 255
        f[top + 4:top + 16, 21:77:4] = 255
    if legend:
        f[4:12, 4:40] = 0
        f[6:10, 6:38:4] = 255
        f[6:10, 7:39:4] = 255
    return f


def _clip():
    # frames 0-3 nothing, 4-9 label A, 10-11 nothing, 12-15 label B, 16-19 nothing
    return np.stack([_frame(i, 0 if 4 <= i <= 9 else 1 if 12 <= i <= 15 else None) for i in range(20)])


def test_png_is_a_valid_picture_of_the_frame():
    frame = _frame(3, 0)
    data = cue_reader.png(frame)
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    assert struct.unpack(">II", data[16:24]) == (W, H)
    start = data.index(b"IDAT") + 4
    size = struct.unpack(">I", data[start - 8:start - 4])[0]
    rows = np.frombuffer(zlib.decompress(data[start:start + size]), dtype=np.uint8).reshape(H, 1 + W * 3)
    assert (rows[:, 0] == 0).all() and np.array_equal(rows[:, 1:].reshape(H, W, 3), frame)


def test_parse_reply_takes_the_labels_and_survives_anything_else():
    got = cue_reader.parse_reply('Sure: {"labels": [{"text": " low-cut ", "colour": "Blue"}, {"text": "fade\\nin", "color": "orange"}, {"text": ""}]}')
    assert got == [{"text": "low-cut", "colour": "blue"}, {"text": "fade in", "colour": "orange"}]
    assert cue_reader.parse_reply("no labels here") == [] and cue_reader.parse_reply(None) == []
    assert cue_reader.parse_reply('{"labels": "none"}') == [] and cue_reader.parse_reply("{broken") == []


def test_groups_are_runs_of_frames_with_the_same_text():
    frames = _clip()[:, ::2, ::2]
    assert cue_reader.groups(frames, least=20) == [(4, 9), (12, 15)]
    assert cue_reader.groups(frames, least=20, longest=4) == [(4, 7), (8, 9), (12, 15)]      # read again after a while
    assert cue_reader.groups(frames[:4], least=20) == [] and cue_reader.groups(frames[:0]) == []
    swapped = np.stack([_frame(i, 0 if i < 5 else 1) for i in range(10)])[:, ::2, ::2]       # one label replaces another
    assert cue_reader.groups(swapped, least=20) == [(0, 4), (5, 9)]


def test_merge_joins_the_same_label_and_drops_a_legend():
    def reading(a, b, *labels):
        return {"from": a, "to": b, "labels": [{"text": "track 1", "colour": "blue"}] +
                [{"text": t, "colour": c} for t, c in labels]}

    readings = [reading(0, 3, ("Low-cut", "blue")), reading(4, 5, ("low cut", "blue"), ("fade in", "orange")),
                reading(7, 8, ("fade in", "orange")), reading(12, 13, ("fade in", "orange")), reading(14, 15),
                reading(16, 17, ("low-cut", "orange"))]
    got = cue_reader.merge(readings, fps=2.0)
    assert got["fps"] == 2.0
    assert [(c["from"], c["to"], c["text"], c["colour"]) for c in got["cues"]] == [
        (0, 5, "Low-cut", "blue"),             # the same words in the same colour, written differently: one cue
        (4, 8, "fade in", "orange"),           # one missing frame is bridged
        (12, 13, "fade in", "orange"),         # a longer gap is a new cue
        (16, 17, "low-cut", "orange")]         # another colour is another deck
    assert all(c["kind"] == "label" for c in got["cues"])
    assert cue_reader.merge([]) == {"fps": 2.0, "cues": []}


def test_read_video_sends_one_picture_per_group_in_windows():
    clip = np.concatenate([_clip(), _clip()])
    asked = []

    def read_frames(path, fps, width, start, seconds):
        first = int(start * fps)
        return clip[first:first + int(seconds * fps)]

    def ask(image):
        asked.append(image)
        return json.dumps({"labels": [{"text": f"label {len(asked)}", "colour": "blue"}]})

    readings = cue_reader.read_video("x.mp4", ask, fps=2.0, window=10, read_frames=read_frames)
    assert [(r["from"], r["to"]) for r in readings] == [(4, 9), (12, 15), (24, 29), (32, 35)]   # numbered over the windows
    assert len(asked) == 4 and all(a[:4] == b"\x89PNG" for a in asked)
    assert readings[2]["labels"] == [{"text": "label 3", "colour": "blue"}] and 24 <= readings[2]["frame"] <= 29


class _Fake(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.seen.append((self.path, self.headers.get("Authorization"), body))
        answer = json.dumps({"choices": [{"message": {"content": '{"labels": [{"text": "sets loop", "colour": "green"}]}'}}]})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(answer.encode())

    def log_message(self, *args):
        pass


def test_the_request_to_an_openai_compatible_endpoint(tmp_path, monkeypatch):
    server = http.server.HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        key = tmp_path / "key"
        key.write_text("abc\n")
        llm = cue_reader.config(f"http://127.0.0.1:{server.server_port}/v1/", "some-model", str(key))
        image = cue_reader.png(_frame(1, 0))
        assert cue_reader.parse_reply(cue_reader.ask_vision(image, llm)) == [{"text": "sets loop", "colour": "green"}]
    finally:
        server.shutdown()
    path, auth, body = _Fake.seen[-1]
    assert path == "/v1/chat/completions" and auth == "Bearer abc" and body["model"] == "some-model"
    text, picture = body["messages"][0]["content"]
    assert text["type"] == "text" and "label" in text["text"]
    assert base64.b64decode(picture["image_url"]["url"].split(",", 1)[1]) == image

    for name in ("DJ_VISION_BASE_URL", "DJ_VISION_MODEL", "DJ_VISION_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    assert cue_reader.config() is None and cue_reader.config("http://x/v1") is None            # off by default
    monkeypatch.setenv("DJ_VISION_BASE_URL", "http://x/v1")
    monkeypatch.setenv("DJ_VISION_MODEL", "m")
    assert cue_reader.config() == {"url": "http://x/v1", "model": "m", "key": None}


def test_read_writes_the_cues_file_measure_takes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cue_reader, "read_video", lambda path, ask, out=None: [
        {"from": 4, "to": 9, "frame": 7, "labels": cue_reader.parse_reply(ask(b"")), "raw": ask(b"")}])
    found = mix_ingest.read_cues(str(tmp_path / "clip.mp4"), str(tmp_path / "out"),
                                 lambda image: '{"labels": [{"text": "low-cut", "colour": "blue"}]}')
    assert found["cues"] == [{"from": 4, "to": 9, "text": "low-cut", "colour": "blue", "kind": "label"}]
    assert json.loads((tmp_path / "out" / "clip.cues.json").read_text()) == found
    saved = json.loads((tmp_path / "out" / "clip.readings.json").read_text())
    assert saved["readings"][0]["raw"].startswith("{") and saved["fps"] == 2.0

    for name in ("DJ_VISION_BASE_URL", "DJ_VISION_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert mix_ingest.main(["read", "clip.mp4", "--out", str(tmp_path)]) == 2                   # no endpoint: says so
    assert "no vision endpoint" in capsys.readouterr().out
