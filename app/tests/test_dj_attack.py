"""Where the template attack puts hits of different sounds that start at a known sample."""
import numpy as np
import pytest

from dj import analysis
SR = 44100

def _sounds(rng):
    t = np.arange(int(0.25 * SR)) / SR
    f = 50 + 110 * np.exp(-t / 0.03)
    kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.12)
    f2 = 45 + 150 * np.exp(-t / 0.02)
    hard = np.tanh(3 * np.sin(2 * np.pi * np.cumsum(f2) / SR) * np.exp(-t / 0.2)) / np.tanh(3)
    noise = rng.standard_normal(len(t))
    def bp(x, lo, hi):
        X = np.fft.rfft(x, 2 * len(x)); fr = np.fft.rfftfreq(2 * len(x), 1 / SR)
        return np.fft.irfft(X * ((fr >= lo) & (fr < hi)), 2 * len(x))[:len(x)]
    snare = bp(noise, 250, 1800) * np.exp(-t / 0.03)
    hat = bp(noise, 2500, 8000) * np.exp(-t / 0.01)
    tom = np.sin(2 * np.pi * 400 * t) * np.exp(-t / 0.05)
    clicky = kick + 0.3 * hat
    return {"kick": kick, "hard": hard, "snare": snare / np.abs(snare).max(), "hat": hat / np.abs(hat).max(),
            "tom": tom, "kick+click": clicky / np.abs(clicky).max()}

@pytest.mark.parametrize("name", ["kick", "hard", "hat", "kick+click"])
def test_the_attack_lands_on_the_hits_start_whichever_band_times_it(name):
    rng = np.random.default_rng(3)
    true = 0.4 + np.arange(160) * 60 / 128.0 + rng.uniform(0, 1 / SR)
    n = int((true[-1] + 1) * SR)
    snd = _sounds(rng)[name]
    audio = 0.003 * rng.standard_normal(n)
    for tk in true:
        i = int(np.floor(tk * SR)); fr = tk * SR - i
        k = (1 - fr) * snd + fr * np.concatenate([[0.0], snd[:-1]])
        audio[i:i + len(k)] += 0.7 * k[:n - i]
    attack, strength, doubt = analysis._template_attack(audio, true, SR)
    assert abs(attack) < 0.0005 and doubt < 0.0005
