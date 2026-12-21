"""Damaged MP3 streams: holes of zeros or other junk between the frames.

Some downloads hold a block of zero bytes (or stray tag text) in the middle of
the audio. ffmpeg (the analysis) and Chromium skip it and play on; Firefox
decodes one extra frame there (24 ms at 48 kHz), so every beat after the hole
sounds late against the stored grid in that browser only, and music is missing
at the hole in every player. check() walks the MP3 frame chain from the first
frame and reports where it breaks before the end of the stream. The planner
keeps such a track out of DJ sets (planner.load_pool).

    stream_damaged = {"blocks": n, "zero_blocks": n, "junk": n,
                      "first_s": seconds of audio before the first hole or None,
                      "bytes": bytes of all holes together}

blocks 0 is a clean stream. Files that are not MP3 are reported clean.
"""
# kbps per bitrate index: MPEG-1 layer III, and MPEG-2/2.5 layer III
_KBPS = {1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
         2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
ZERO_SHARE = 0.9       # a hole this much zero bytes is a zero block
TAIL_OK = 2048          # bytes: a shorter tail after the last frame is not a hole (a tag, padding)


def frame_header(h):
    """(frame bytes, sample rate, samples per frame) of an MPEG layer III frame
    header (4 bytes), or None when these bytes are not one."""
    if len(h) < 4 or h[0] != 0xFF or (h[1] & 0xE0) != 0xE0:
        return None
    version, layer, index, rate = (h[1] >> 3) & 3, (h[1] >> 1) & 3, h[2] >> 4, (h[2] >> 2) & 3
    if version == 1 or layer != 1 or index in (0, 15) or rate == 3:
        return None
    sr = _RATES[version][rate]
    spf = 1152 if version == 3 else 576
    return spf * _KBPS[1 if version == 3 else 2][index] * 1000 // 8 // sr + ((h[2] >> 1) & 1), sr, spf


def _id3_end(d):
    if d[:3] != b"ID3" or len(d) < 10:
        return 0
    s = d[6:10]
    end = 10 + ((s[0] << 21) | (s[1] << 14) | (s[2] << 7) | s[3])
    return end + (10 if d[5] & 0x10 else 0)          # a footer


def _resync(d, at):
    """The next offset from `at` where two frames follow each other, or len(d)."""
    j = at
    while True:
        j = d.find(b"\xff", j)
        if j < 0 or j > len(d) - 4:
            return len(d)
        f = frame_header(d[j:j + 4])
        if f and j + f[0] + 4 <= len(d) and frame_header(d[j + f[0]:j + f[0] + 4]):
            return j
        j += 1


def _is_tail(tail):
    return (len(tail) < TAIL_OK or tail[:3] == b"TAG" or tail[:8] == b"APETAGEX"
            or tail[:3] == b"ID3" and len(tail) - _id3_end(tail) < TAIL_OK
            or not tail.strip(b"\x00"))


def check_bytes(d):
    """stream_damaged for the bytes of one MP3 file."""
    out = {"blocks": 0, "zero_blocks": 0, "junk": 0, "first_s": None, "bytes": 0}
    o = _id3_end(d)
    if frame_header(d[o:o + 4]) is None:
        o = _resync(d, o)               # padding after the tag: not a hole
    t = 0.0
    while o + 4 <= len(d):
        f = frame_header(d[o:o + 4])
        if f is None:
            if _is_tail(d[o:]):
                break
            j = _resync(d, o + 1)
            if j >= len(d) and _is_tail(d[o:]):
                break
            hole = d[o:j]
            out["blocks"] += 1
            # a hole of zeros (a broken download) may end in the cut-off start of a frame
            out["zero_blocks" if hole.count(0) >= ZERO_SHARE * len(hole) else "junk"] += 1
            out["bytes"] += len(hole)
            if out["first_s"] is None:
                out["first_s"] = round(t, 2)
            o = j
            continue
        o += f[0]
        t += f[2] / f[1]
    return out


def check(path):
    """stream_damaged for a file (see the module doc). Not an MP3: clean."""
    if not str(path).lower().endswith(".mp3"):
        return {"blocks": 0, "zero_blocks": 0, "junk": 0, "first_s": None, "bytes": 0}
    with open(path, "rb") as f:
        return check_bytes(f.read())

