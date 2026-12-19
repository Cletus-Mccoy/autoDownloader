"""Beats and downbeats with Beat This! (CPJKU, ISMIR 2024, MIT), run through onnxruntime.

Why not Essentia's beats: measured on 20 library tracks (2026-12-19), Essentia's
beats sat between beat_this's on many tracks at the same tempo, its tempo was
halved on drum and bass (87 instead of 174), and bar starts guessed from its
grid matched on 6 of 20, about chance. A DJ mixes on bars and phrases, so
the downbeats have to be right.

Why ONNX: the torch package would add ~1 GB to the image; onnxruntime is
~15 MB. The network is the published ONNX export of checkpoint final0
(musetric/beat-this-onnx, MIT, "no approximation", within 5e-5 of torch on
CPU), downloaded once into data/dj/models and checked by sha256.

Everything around the network is reproduced from beat_this exactly:
log-mel features (22050 Hz mono mean, n_fft 1024, hop 441, periodic Hann,
centre reflect padding, /sqrt(n_fft), the export's own mel filterbank,
log1p(1000 x)), 1500-frame windows with 6-frame borders (keep_first), and the
"minimal" peak picking (max within ±3 frames, logit > 0, adjacent peaks
averaged, each downbeat moved to the nearest beat).
"""

import hashlib
import os
import urllib.request

import numpy as np

SAMPLE_RATE = 22050
N_FFT, HOP = 1024, 441
FPS = 50.0
CHUNK, BORDER = 1500, 6

_REPO = "https://huggingface.co/musetric/beat-this-onnx/resolve/25308706dda545c0d5950065bb0604ad71bcf1f5"
FILES = {
    "beat_this.onnx": "1337dc6c21257ed6b803418efc320df42b5d8eb296ef16648ef60457cd4b9e55",
    "mel-filterbank.bin": "1ee975d96f44ccf2c3bfe37825c1c1f0b089f5703c7a12a84b1f0a3bce004533",
}


def model_dir(data_dir="/app/data"):
    return os.path.join(data_dir, "dj", "models", "beat_this")


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ensure_model(directory):
    """Download the pinned files once; refuse a file whose sha256 does not match."""
    os.makedirs(directory, exist_ok=True)
    for name, expected in FILES.items():
        path = os.path.join(directory, name)
        if not os.path.exists(path):
            tmp = path + ".part"
            # a stalled download must not hang the nightly run: 60 s without data gives up
            with urllib.request.urlopen(f"{_REPO}/{name}", timeout=60) as resp, open(tmp, "wb") as out:
                for block in iter(lambda: resp.read(1 << 20), b""):
                    out.write(block)
            os.replace(tmp, path)
        if _sha256(path) != expected:
            os.remove(path)
            raise RuntimeError(f"{name}: sha256 mismatch, file removed; check the pinned revision")
    return directory


# ── features ─────────────────────────────────────────────────────────────
def log_mel(signal, filterbank):
    """(frames, 128) log-mel spectrogram, as beat_this's LogMelSpect computes it."""
    signal = np.asarray(signal, dtype=np.float32)
    padded = np.pad(signal, N_FFT // 2, mode="reflect")
    n_frames = 1 + (len(padded) - N_FFT) // HOP
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)   # periodic Hann
    out = np.empty((n_frames, filterbank.shape[1]), dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP][:n_frames]
    for start in range(0, n_frames, 2048):
        chunk = frames[start:start + 2048] * window
        magnitude = np.abs(np.fft.rfft(chunk, axis=1)).astype(np.float32) / np.sqrt(N_FFT)
        out[start:start + len(chunk)] = np.log1p(1000.0 * (magnitude @ filterbank))
    return out


def split_piece(spect):
    """beat_this split_piece(avoid_short_end=True): windows of CHUNK frames overlapping by BORDER."""
    starts = np.arange(-BORDER, len(spect) - BORDER, CHUNK - 2 * BORDER)
    if len(spect) > CHUNK - 2 * BORDER:
        starts[-1] = len(spect) - (CHUNK - BORDER)
    chunks = []
    for start in starts:
        part = spect[max(start, 0):min(start + CHUNK, len(spect))]
        left = max(0, -start)
        right = max(0, min(BORDER, start + CHUNK - len(spect)))
        part = np.pad(part, ((left, right), (0, 0)))
        if len(part) < CHUNK:          # the static graph takes exactly CHUNK frames: only pieces under 30 s
            part = np.pad(part, ((0, CHUNK - len(part)), (0, 0)))
        chunks.append(part)
    return chunks, starts


def aggregate(predictions, starts, full_size):
    """keep_first: earlier windows win where they overlap; borders are dropped."""
    beat = np.full(full_size, -1000.0, dtype=np.float32)
    down = np.full(full_size, -1000.0, dtype=np.float32)
    for start, (b, d) in reversed(list(zip(starts, predictions))):
        lo, hi = start + BORDER, start + CHUNK - BORDER
        keep = slice(BORDER, CHUNK - BORDER)
        b, d = b[keep], d[keep]
        if lo < 0:
            b, d, lo = b[-lo:], d[-lo:], 0
        if hi > full_size:
            b, d, hi = b[:full_size - lo], d[:full_size - lo], full_size
        beat[lo:hi], down[lo:hi] = b, d
    return beat, down


# ── peak picking ─────────────────────────────────────────────────────────
def _peaks(logits):
    """Frames that are the maximum within ±3 frames and above logit 0."""
    padded = np.pad(logits, 3, constant_values=-np.inf)
    window_max = np.lib.stride_tricks.sliding_window_view(padded, 7).max(axis=1)
    return np.nonzero((logits == window_max) & (logits > 0))[0]


def deduplicate(frames, width=1):
    """Adjacent peak frames (at most `width` apart) become their running mean."""
    result = []
    frames = [int(f) for f in frames]
    if not frames:
        return np.array(result)
    p, c = frames[0], 1
    for p2 in frames[1:]:
        if p2 - p <= width:
            c += 1
            p += (p2 - p) / c
        else:
            result.append(p)
            p, c = p2, 1
    result.append(p)
    return np.array(result)


def postprocess(beat_logits, down_logits):
    beats = deduplicate(_peaks(beat_logits)) / FPS
    downs = deduplicate(_peaks(down_logits)) / FPS
    if len(beats):
        downs = np.array([beats[np.argmin(np.abs(beats - d))] for d in downs])
    return beats, np.unique(downs)


# ── the tracker ──────────────────────────────────────────────────────────
class BeatThis:
    name = "beat_this-final0-onnx"

    def __init__(self, directory):
        import onnxruntime as ort

        ensure_model(directory)
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)   # leave room for the web app
        self.session = ort.InferenceSession(os.path.join(directory, "beat_this.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        fb = np.fromfile(os.path.join(directory, "mel-filterbank.bin"), dtype=np.float32)
        self.filterbank = fb.reshape(N_FFT // 2 + 1, -1)

    def logits(self, signal):
        spect = log_mel(signal, self.filterbank)
        chunks, starts = split_piece(spect)
        predictions = []
        for chunk in chunks:
            beat, down = self.session.run(["beat", "downbeat"], {"spect": chunk[None].astype(np.float32)})
            predictions.append((beat[0], down[0]))
        return aggregate(predictions, starts, len(spect))

    def __call__(self, signal):
        """Beat and downbeat times (seconds) for a mono 22050 Hz signal."""
        return postprocess(*self.logits(signal))
