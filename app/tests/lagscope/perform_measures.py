"""B9's performance measures on a lagscope recording (dj-perform-contract.md section 6).

- layer_lock: each layer deck (C/D) against its host, from the sound: the layer's hits found in its
  own raw channel with its own track's template, paired beat by beat with the host's hits.
  Median, p90, max, drift over 32 bars. The template follows each deck's key shift.
- fx_measures: every effect the rack armed, from its unit's input and output taps (wet = out - in):
  echo/delay/ping_pong repeat time against the beat, gate edges against the grid, the tail level
  after tailEnd, the tail over the next vocal and its lows over the other deck, the master level
  step at on and off, the compressor's extra gain reduction.
- clipping: destination and masterIn peaks.
- perform_summary: what the plan holds per hour (effects by family, layers, double drops, scratches,
  key shifts, jumps) against taste.DENSITY.
Pure numpy/scipy; KT is kicktime, TM deckkicks.Templates.
"""

import json

import numpy as np
from scipy import signal

import deckkicks

# fx.py FAMILY and tricks.FAMILY (copied so this runs without the app's package; perform_summary
# prefers the real tables when scripts.dj is importable)
FX_FAMILY = {"echo": "echo", "ping_pong": "echo", "delay": "echo", "spiral": "riser", "reverb": "space",
             "filter": "filter", "flanger": "mod", "phaser": "mod", "gate": "gate", "pump": "gate", "roll": "roll",
             "masher": "roll", "crush": "crush", "noise": "riser", "pitch": "riser", "tape_stop": "stop"}
TECHNIQUE_FAMILY = {"echo_out": "echo", "echo_throw": "echo", "reverb_wash": "space", "spinback": "stop", "brake": "stop",
                    "scratch_in": "scratch"}
TRICK_FAMILY = {"scratch": "scratch", "scratch_fill": "scratch", "scratch_in": "scratch", "juggle": "scratch",
                "backspin_in": "stop", "echo_throw": "echo", "ping_pong": "echo", "echo_out": "echo",
                "vocal_chop": "vocal", "word_cut": "vocal", "acapella": "vocal", "loop_roll": "roll", "pitch_roll": "roll",
                "bass_kill": "kill", "eq_kill": "kill", "noise_riser": "riser", "ramp_delay": "riser"}
MAKEUP = 0.9 * 10 ** (7.3 / 20)      # engine.volume 0.9 and the trim into the master limiter (LIMITER_TRIM_DB)


def _stat(v, scale=1000.0):
    v = np.asarray([x for x in v if x is not None and np.isfinite(x)], dtype=float) * scale
    if not len(v):
        return {"n": 0}
    a = np.abs(v)
    return {"n": int(len(v)), "median_ms": round(float(np.median(v)), 2), "p90_abs_ms": round(float(np.percentile(a, 90)), 2),
            "max_abs_ms": round(float(a.max()), 2)}


def pitch_at(raw, deck, t):
    """Semitones deck plays at, at context time t (from the probe's pitch log)."""
    st = 0.0
    for tt, d, v in raw.get("pitch") or []:
        if d == deck and tt <= t + 1e-6:
            st = float(v or 0)
    return st


def tap_seg(B, name, t0, t1):
    if name not in B.taps:
        return None, None, None
    x, sr, st = B.taps[name]
    i0, i1 = max(0, int(round((t0 - st) * sr))), max(0, int(round((t1 - st) * sr)))
    return x[i0:i1].astype(np.float64), sr, st + i0 / sr


def pair_seg(B, a, b, t0, t1):
    """Two taps over the same frames (the probe aligns every tap on even frames)."""
    xa, sr, sa = tap_seg(B, a, t0, t1)
    xb, _, sb = tap_seg(B, b, t0, t1)
    if xa is None or xb is None:
        return None, None, None, None
    k = int(round((sb - sa) * sr))
    if k > 0:
        xa = xa[k:]
    elif k < 0:
        xb = xb[-k:]
    n = min(len(xa), len(xb))
    return xa[:n], xb[:n], sr, max(sa, sb)


def rms_env(x, sr, ms):
    w = max(1, int(sr * ms / 1000))
    return np.sqrt(np.convolve(x ** 2, np.ones(w) / w, mode="same") + 1e-20)


def db(v):
    return 10 * np.log10(np.asarray(v, dtype=float) + 1e-20)


# ── 3-4 deck lock ──────────────────────────────────────────────────────────
def layer_lock(B, raw, KT, TM, beats_of):
    """Per layer span on a host: layer hit minus host hit (s) per beat, from the raw (pre-EQ) channels."""
    spans = {}
    for r in raw.get("layerRows") or []:
        t, deck, lid, kind, role, tid, state, host, htid, perr, gain, st, pos = (list(r) + [None] * 13)[:13]
        if state != "playing" or kind not in ("loop", "track") or tid is None or host not in ("A", "B") or htid is None:
            continue
        spans.setdefault((lid, deck), []).append((t, host, htid, tid, kind, role, st or 0.0, perr))
    out, skipped = [], {"hook_or_no_track": 0, "short": 0, "no_template": 0}
    for (lid, deck), rows in spans.items():
        segs, cur = [], [rows[0]]
        for r in rows[1:]:
            if r[1] == cur[-1][1] and r[2] == cur[-1][2] and r[0] - cur[-1][0] < 1.0:
                cur.append(r)
            else:
                segs.append(cur); cur = [r]
        segs.append(cur)
        for sg in segs:
            ta, tb = sg[0][0], sg[-1][0]
            host, htid, tid, kind, role = sg[0][1], sg[0][2], sg[0][3], sg[0][4], sg[0][5]
            if tb - ta < 4:
                skipped["short"] += 1
                continue
            tH, tL = TM.tpl.get(htid) if TM else None, TM.tpl.get(tid) if TM else None
            hb = beats_of(htid)
            if tH is None or tL is None or hb is None:
                skipped["no_template"] += 1
                continue
            pos = B.series("pos" + host)
            tt = B.series("t")
            sel = np.isfinite(pos) & (tt >= ta - 2) & (tt <= tb + 2)
            if sel.sum() < 5:
                continue
            pt, pp = tt[sel], pos[sel]
            o = np.argsort(pp)
            beats = [b for b in hb if pp.min() <= b <= pp.max()]
            exp = np.array([float(np.interp(b, pp[o], pt[o])) for b in beats])
            exp = exp[(exp >= ta) & (exp <= tb)]
            if len(exp) < 8:
                skipped["short"] += 1
                continue
            rh = 2 ** (pitch_at(raw, host, ta) / 12)
            rl = 2 ** (float(np.median([r[6] for r in sg])) / 12)
            xh, srh, sth = tap_seg(B, "raw" + host, ta - 1, tb + 1)
            xl, srl, stl = tap_seg(B, "raw" + deck, ta - 1, tb + 1)
            if xh is None or xl is None or not len(xh) or not len(xl):
                continue
            fh = deckkicks.find_deck(KT, xh, srh, sth, tH, exp, rh)
            fl = deckkicks.find_deck(KT, xl, srl, stl, tL, np.where(np.isfinite(fh), fh, exp), rl)
            ok = np.isfinite(fh) & np.isfinite(fl)
            off = (fl - fh)[ok]
            r = {"layer": lid, "deck": deck, "kind": kind, "role": role, "host": host, "host_track": htid, "track": tid,
                 "span_s": round(tb - ta, 1), "beats": int(len(exp)), "paired": int(ok.sum()),
                 "layer_pitch_st": round(float(np.log2(rl) * 12), 2), "engine_phase_err_ms": _stat([r[7] / 1000 if r[7] is not None else None for r in sg])}
            r.update({"offset": _stat(off)})
            if ok.sum() >= 8:
                tk = fh[ok]
                beat = float(np.median(np.diff(exp)))
                slope = np.polyfit(tk - tk[0], off, 1)[0]
                r["drift_ms_per_32_bars"] = round(float(slope * 128 * beat) * 1000, 2)
                st = r["offset"]
                r["pass"] = bool(abs(st["median_ms"]) <= 1 and st["max_abs_ms"] <= 2 and abs(r["drift_ms_per_32_bars"]) <= 0.5)
            out.append(r)
    hooks = sum(1 for r in raw.get("layerRows") or [] if (list(r) + [None] * 13)[3] == "hook")
    skipped["hook_rows"] = hooks
    return out, skipped


# ── effects ────────────────────────────────────────────────────────────────
def _beat_levels(x, sr, st, t0, bs, n_before, n_after):
    """K-free plain per-beat level (dB) around t0: beats -n_before..n_after-1."""
    res = []
    for k in range(-n_before, n_after):
        a, b = int((t0 + k * bs - st) * sr), int((t0 + (k + 1) * bs - st) * sr)
        res.append(float(db(np.mean(x[a:b] ** 2))) if 0 <= a < b <= len(x) else np.nan)
    return np.array(res)


def _xcorr_lag(a, b, sr, lag_lo, lag_hi):
    """Lag (s) in [lag_lo, lag_hi] where b best matches a delayed (b(t) ~ a(t - lag)); envelopes."""
    i_lo, i_hi = max(1, int(lag_lo * sr)), int(lag_hi * sr) + 1
    if i_hi <= i_lo or len(a) < i_hi + 10:
        return None
    a = a - a.mean(); b = b - b.mean()
    c = np.array([np.dot(a[:len(a) - k], b[k:]) for k in range(i_lo - 1, i_hi + 2)])
    j = int(np.argmax(c[1:-1])) + 1
    y0, y1, y2 = c[j - 1], c[j], c[j + 1]
    den = y0 - 2 * y1 + y2
    frac = 0.5 * (y0 - y2) / den if den < 0 else 0.0
    return (i_lo - 1 + j + frac) / sr


def _edges(env, sr, st, lo, hi):
    """Falling edges (where the envelope reaches near its low) and rising edges (where it leaves it)."""
    thr = lo + 0.1 * (hi - lo)
    below = env < thr
    d = np.diff(below.astype(int))
    falls = (np.nonzero(d == 1)[0] + 1) / sr + st
    rises = (np.nonzero(d == -1)[0] + 1) / sr + st
    return falls, rises


def vocal_spans(manifest_text, tids):
    """{track_id: [(start, end) s]} from the stems manifest (vocals or vocal_activity), for tids only."""
    if not manifest_text:
        return {}
    try:
        data = json.loads(manifest_text)
    except ValueError:
        return {}
    out = {}
    if not isinstance(data, dict):
        return out
    for tid, spans in (data.get("vocals") or {}).items():
        if int(tid) in tids:
            out[int(tid)] = [(float(a), float(b)) for a, b in spans]
    for tid, wins in (data.get("vocal_activity") or {}).items():
        if int(tid) not in tids or int(tid) in out:
            continue
        spans = []
        for wdw in wins or []:
            try:
                b = wdw.get("beats") or wdw.get("span") or wdw.get("t")
                if wdw.get("vocal") and b and len(b) >= 2:
                    spans.append((float(b[0]), float(b[-1])))
            except (AttributeError, TypeError, ValueError):
                continue
        out[int(tid)] = spans
    return out


def deck_track_at(raw, deck, t):
    """Track id on deck A/B at context time t (from the transition windows and the tick cur column)."""
    tid = None
    for w in raw.get("windows") or []:
        if w["t"] > t + 30:
            break
        od = w.get("outDeck")
        if od == deck:
            tid = w.get("outTrack")
        elif od in ("A", "B"):
            tid = w.get("inTrack")
    return tid


def fx_measures(B, raw, vocals):
    t_series = B.series("t")
    fader = {d: B.series("fader" + d) for d in ("A", "B")}
    out = []
    for rec in raw.get("fx") or []:
        if rec.get("dropped") or rec.get("t0") is None:
            continue
        n = "M" if rec["deck"] == "master" else rec["deck"]
        r = {k: rec.get(k) for k in ("deck", "type", "recipe", "unit", "beats", "tail", "stopped")}
        t0, t1, te, bs = rec["t0"], rec["t1"], rec["tailEnd"], rec.get("beatSec") or 0.5
        r["t0"] = round(t0, 2)
        pre = "fxc" if rec.get("unit") == "color" and n != "M" else "fx"
        xin, xout, sr, s0 = pair_seg(B, pre + "in" + n, pre + "out" + n, t0 - 4 * bs - 0.2, te + 1.0)
        if xin is None or len(xin) < sr:
            r["note"] = "no unit taps"
            out.append(r)
            continue
        wet = xout - xin
        ew = rms_env(wet, sr, 50)
        i0, i1 = int((t0 - s0) * sr), int((t1 - s0) * sr)
        ref = float(ew[max(0, i0):max(i0 + 1, i1)].max()) if i1 > i0 else 0.0
        r["wet_peak_db"] = round(float(db(ref ** 2)), 1)
        # the tail: wet after tailEnd against its peak
        a, b = int((te + 0.05 - s0) * sr), int((te + 0.55 - s0) * sr)
        if 0 <= a < b <= len(wet) and ref > 0:
            r["tail_after_end_db"] = round(float(db(np.mean(wet[a:b] ** 2)) - db(ref ** 2)), 1)
        p = rec.get("p") or rec.get("params") or {}
        r["p"] = {k: v for k, v in p.items() if isinstance(v, (int, float, str))}
        typ = rec.get("type")
        # repeat time against the beat (echo, delay, ping_pong)
        if typ in ("echo", "delay", "ping_pong") and p.get("beat"):
            d = float(p["beat"]) * bs
            j0, j1 = int((t0 - s0) * sr), int((min(t1 + 2 * d, te) - s0) * sr)
            if 0 <= j0 < j1 <= len(wet):
                lag = _xcorr_lag(rms_env(xin[j0:j1], sr, 1), rms_env(wet[j0:j1], sr, 1), sr, d - 0.015, d + 0.015)
                if lag is not None:
                    r["repeat_error_ms"] = round((lag - d) * 1000, 2)
        # gate edges against the grid
        if typ == "gate" and p.get("step"):
            step = float(p["step"]) * bs
            duty = float(p.get("duty", 0.5))
            env = rms_env(xout, sr, 0.5)
            j0, j1 = int((t0 - s0) * sr), int((t1 - s0) * sr)
            if 0 <= j0 < j1 <= len(env):
                seg = env[j0:j1]
                lo, hi = float(np.percentile(seg, 5)), float(np.percentile(seg, 95))
                falls, rises = _edges(seg, sr, s0 + j0 / sr, lo, hi)
                k = np.arange(0, int((t1 - t0) / step) + 1)
                exp_open, exp_close = t0 + k * step, t0 + (k + duty) * step
                errs = [f - exp_close[np.argmin(np.abs(exp_close - f))] for f in falls if np.min(np.abs(exp_close - f)) < step / 4] + \
                       [u - exp_open[np.argmin(np.abs(exp_open - u))] for u in rises if np.min(np.abs(exp_open - u)) < step / 4]
                r["gate_edges"] = _stat(errs)
        # master level step at on and off (plain per-beat level of the destination)
        xm, srm, sm = tap_seg(B, "master", t0 - 3 * bs, te + 3 * bs)
        if xm is not None and len(xm):
            lv_on = _beat_levels(xm, srm, sm, t0, bs, 2, 2)
            lv_off = _beat_levels(xm, srm, sm, te, bs, 2, 2)
            r["master_step_on_db"] = None if not np.isfinite(lv_on[2] - lv_on[1]) else round(float(lv_on[2] - lv_on[1]), 1)
            r["master_step_off_db"] = None if not np.isfinite(lv_off[2] - lv_off[1]) else round(float(lv_off[2] - lv_off[1]), 1)
        # the compressor's extra gain reduction during the effect (against the 4 beats before)
        xi, xo, srg, sg = pair_seg(B, "fxoutM", "master", t0 - 4 * bs, t1)
        if xi is not None and len(xi) > srg:
            gr = db(rms_env(xi * MAKEUP, srg, 100) ** 2) - db(rms_env(xo, srg, 100) ** 2)
            k = int(4 * bs * srg)
            if 0 < k < len(gr):
                r["comp_extra_gr_db"] = round(float(np.median(gr[k:]) - np.median(gr[:k])), 1)
        # tails over the next vocal and over the other deck's kick (decks A/B only)
        if n in ("A", "B") and te > t1:
            other = "B" if n == "A" else "A"
            otid = deck_track_at(raw, other, t1)
            pos = B.series("pos" + other)
            j0, j1 = int((t1 - s0) * sr), int((te - s0) * sr)
            if 0 <= j0 < j1 <= len(wet) and ref > 0:
                tw = s0 + np.arange(j0, j1) / sr
                ok = np.isfinite(pos)
                spans = vocals.get(otid) or []
                if spans and ok.sum() > 5:
                    pt = np.interp(tw, t_series[ok], pos[ok])
                    sing = np.zeros(len(tw), dtype=bool)
                    for va, vb in spans:
                        sing |= (pt >= va) & (pt <= vb)
                    if sing.any():
                        r["tail_over_vocal_db"] = round(float(db(np.max(rms_env(wet[j0:j1], sr, 50)[sing]) ** 2) - db(ref ** 2)), 1)
                fo = np.interp(tw, t_series, np.nan_to_num(fader[other]))
                heard = fo >= 0.1
                xo2, sr2, so2 = tap_seg(B, "post" + other, t1, te)
                if heard.sum() > sr * 0.2 and xo2 is not None and len(xo2) > sr2 * 0.2:
                    wl = signal.sosfilt(signal.butter(4, 150, btype="low", fs=sr, output="sos"), wet[j0:j1])[heard]
                    ol = signal.sosfilt(signal.butter(4, 150, btype="low", fs=sr2, output="sos"), xo2)
                    th = so2 + np.arange(len(ol)) / sr2
                    ol = ol[np.interp(th, t_series, np.nan_to_num(fader[other])) >= 0.1]
                    if len(ol):
                        r["tail_lows_vs_other_kick_db"] = round(float(db(np.mean(wl ** 2)) - db(np.mean(ol ** 2))), 1)
        fails = []
        if r.get("repeat_error_ms") is not None and abs(r["repeat_error_ms"]) > 2:
            fails.append(f"repeat {r['repeat_error_ms']:+.1f} ms off the beat")
        g = r.get("gate_edges") or {}
        if g.get("n") and (g["p90_abs_ms"] > 1 or g["max_abs_ms"] > 2):
            fails.append(f"gate edges p90 {g['p90_abs_ms']} ms, max {g['max_abs_ms']} ms")
        if r.get("tail_after_end_db") is not None and r["tail_after_end_db"] > -60:
            fails.append(f"tail {r['tail_after_end_db']} dB after its end")
        if r.get("tail_over_vocal_db") is not None and r["tail_over_vocal_db"] > -24:
            fails.append(f"tail {r['tail_over_vocal_db']} dB over the next vocal")
        if r.get("tail_lows_vs_other_kick_db") is not None and r["tail_lows_vs_other_kick_db"] > -30:
            fails.append(f"tail lows {r['tail_lows_vs_other_kick_db']} dB under the other deck's kick")
        if r.get("comp_extra_gr_db") is not None and r["comp_extra_gr_db"] > 3:
            fails.append(f"compressor +{r['comp_extra_gr_db']} dB")
        for k in ("master_step_on_db", "master_step_off_db"):
            if r.get(k) is not None and abs(r[k]) > 6:
                fails.append(f"master step {r[k]:+.1f} dB at {'on' if k.endswith('on_db') else 'off'}")
        r["fails"] = fails
        out.append(r)
    return out


def clipping(raw):
    res = {}
    for name in ("out", "masterIn"):
        v = (raw.get("peaks") or {}).get(name) or []
        pk = np.array(v[1::2], dtype=float)
        if not len(pk):
            continue
        res[name] = {"max_dbfs": round(float(20 * np.log10(pk.max() + 1e-12)), 2), "blocks": int(len(pk)),
                     "over_0999": int((pk > 0.999).sum()), "over_minus1dbfs": int((pk > 10 ** (-1 / 20)).sum())}
    return res


# ── what the plan holds ────────────────────────────────────────────────────
def perform_summary(raw, plan_minutes=None):
    plans = [p for p in raw.get("plansSeen") or [] if p.get("plan")]
    if not plans:
        return None
    plan = max(plans, key=lambda p: len(p["plan"].get("tracks") or []))["plan"]
    tracks = plan.get("tracks") or []
    fx_family, tr_family = FX_FAMILY, TRICK_FAMILY
    density, style_of = None, None
    try:
        from scripts.dj import fx as _fx, taste as _taste, tricks as _tricks, rulebook as _rb
        fx_family, density = _fx.FAMILY, _taste.DENSITY
        tr_family = _tricks.FAMILY
        style_of = lambda t: _rb.track_style(t.get("playlist"), t.get("bpm_work") or t.get("bpm"))
    except Exception:
        pass
    fam, n_layers, layer_kinds, dd, scratches, shifts, moves_k, jumps, styles = {}, 0, {}, 0, 0, 0, 0, 0, {}
    spans = []

    order = []

    def add_effects(effs):
        for e in effs or []:
            f = fx_family.get(e.get("type"), e.get("type"))
            fam[f] = fam.get(f, 0) + 1
            order.append(e.get("recipe") or e.get("type"))

    for i, t in enumerate(tracks):
        add_effects(t.get("effects"))
        for L in t.get("layers") or []:
            n_layers += 1
            layer_kinds[L.get("role") or L.get("kind")] = layer_kinds.get(L.get("role") or L.get("kind"), 0) + 1
            add_effects(L.get("effects"))
            if L.get("at") is not None and L.get("until") is not None:
                spans.append((i, float(L["at"]), float(L["until"])))
        if t.get("key_shift"):
            shifts += 1
        moves_k += len(t.get("key_moves") or [])
        jumps += len(t.get("jumps") or [])
        for tr in t.get("tricks") or []:
            nm = tr.get("name") if isinstance(tr, dict) else tr
            f = tr_family.get(nm, nm)
            fam[f] = fam.get(f, 0) + 1
            scratches += f == "scratch"
        x = t.get("transition") or {}
        if x:
            add_effects(x.get("effects"))
            for L in x.get("layers") or []:
                n_layers += 1
                layer_kinds[L.get("role") or L.get("kind")] = layer_kinds.get(L.get("role") or L.get("kind"), 0) + 1
                add_effects(L.get("effects"))
            tf = TECHNIQUE_FAMILY.get(x.get("technique"))
            if tf:
                fam[tf] = fam.get(tf, 0) + 1
                scratches += tf == "scratch"
            for tr in x.get("tricks") or []:
                nm = tr.get("name") if isinstance(tr, dict) else tr
                f = tr_family.get(nm, nm)
                fam[f] = fam.get(f, 0) + 1
                scratches += f == "scratch"
            dd += x.get("shape") == "double_drop"
            st = x.get("style")
            if st:
                styles[st] = styles.get(st, 0) + 1
        if style_of and t.get("playlist"):
            s = style_of(t)
            styles[s] = styles.get(s, 0) + 0.5
    # four decks at once: two layers on one track overlapping
    four = sum(1 for a in range(len(spans)) for b in range(a + 1, len(spans))
               if spans[a][0] == spans[b][0] and spans[a][1] < spans[b][2] and spans[b][1] < spans[a][2])
    minutes = plan_minutes or plan.get("minutes") or (plan.get("event") or {}).get("minutes")
    if not minutes and tracks:
        minutes = sum(max(0.0, float(t.get("mix_out") or 0) - float(t.get("mix_in") or 0)) for t in tracks) / 60
    hours = max(0.1, float(minutes or 60) / 60)
    style = max(styles, key=styles.get) if styles else None
    total = sum(v for f, v in fam.items() if f != "kill")
    top = max(((f, v) for f, v in fam.items() if f != "kill"), key=lambda x: x[1], default=(None, 0))
    repeats = sum(1 for a, b in zip(order, order[1:]) if a == b)
    per_h = {f: round(v / hours, 1) for f, v in sorted(fam.items())}
    per_h.update({"layers": round(n_layers / hours, 1), "three_deck": round(max(0, n_layers - 2 * four) / hours, 1),
                  "four_deck": round(four / hours, 1)})
    target, verdict = {}, {}
    if density and style in density:
        for f, (lo, hi, mark) in density[style].items():
            v = per_h.get(f, 0.0)
            target[f] = [lo, hi, mark]
            verdict[f] = "in" if lo <= v <= hi else ("below" if v < lo else "above")
    return {"style": style, "hours": round(hours, 2), "tracks": len(tracks), "per_hour": per_h, "layer_roles": layer_kinds,
            "largest_family": top[0], "largest_family_share": round(top[1] / total, 2) if total else None,
            "effect_repeats_in_a_row": repeats, "double_drops": dd, "scratches": scratches, "key_shifts": shifts, "key_moves": moves_k, "jumps": jumps,
            "perform_counts": plan.get("perform", {}).get("counts") if isinstance(plan.get("perform"), dict) else None,
            "target": target, "vs_target": verdict}


def tick_costs(raw):
    rt = np.asarray(raw.get("rack_tick_ms") or [], dtype=float)
    pl = raw.get("perf_last") or {}
    lay = pl.get("layers") or {}
    return {"rack_tick_median_ms": round(float(np.median(rt)), 3) if len(rt) else None,
            "rack_tick_p99_ms": round(float(np.percentile(rt, 99)), 3) if len(rt) else None,
            "layers_tick_median_ms": None if lay.get("tickMedianMs") is None else round(float(lay["tickMedianMs"]), 3),
            "layers_tick_p99_ms": None if lay.get("tickP99Ms") is None else round(float(lay["tickP99Ms"]), 3),
            "layers_counts": lay.get("counts"), "layers_peak_bytes": lay.get("peakBytes"),
            "plugin_errors": pl.get("pluginErrors"), "rack_dropped": pl.get("rackDropped"), "rack_drops": pl.get("rackDrops"),
            "decks": pl.get("nDecks")}
