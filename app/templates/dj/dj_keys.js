/* Resident DJ key shift in the engine (owner: the acapella and key builder, B6).
 *
 * A plan track may carry (dj-perform-contract.md section 3; keys.py writes them):
 *   key_shift  semitones the deck plays at from the moment it starts muted (`incoming`):
 *              the incoming track moved by one semitone so a long overlap does not clash;
 *   key_moves  [{at, st, why}]: heard key changes on a phrase downbeat (file second `at`),
 *              st = the new total shift (an energy lift).
 *   transition.tempo_ramp  {bars, ...}: how many bars the incoming glides back to its own
 *              tempo after the mix (the engine's drift; default 8 or 16).
 * All of it goes through the stretch deck's setPitch (dj_stretch.js): the tempo and the
 * timeline do not move, so a kick still lands on its sample. Buffer and media decks have no
 * key shift: the move is skipped and counted. A deck at shift 0 plays the stretcher's
 * original path, bit for bit.
 * Registered with DJEngine.use; nothing here calls setRate or touches the lock or the schedule.
 */
(function (root) {
'use strict';

const MAX_SHIFT = 2;            // semitones: the planner keeps to 1 (2 for an acapella over drums), keys.py
const ARM_AHEAD = 1.0;          // seconds: a key move goes to the worklet at most this long before it sounds
const GLIDE_CENTER = 0.046;     // seconds: the 8-frame glide (93 ms at 44.1 kHz) is centred on the downbeat
const RAMP_BARS = [4, 32];      // tempo_ramp bars the drift may take

const clampSt = st => Math.max(-MAX_SHIFT, Math.min(MAX_SHIFT, Math.round((Number(st) || 0) * 100) / 100));

/** Shift a deck's player (StretchPlayer, or a bare StretchDeck for layers) to `st` semitones
 * from context time `when` (default: at once). Returns true when the deck took it. */
function setDeckPitch(el, st, when) {
    if (!el || typeof el.setPitch !== 'function') return false;
    let r;
    try { r = el.setPitch(clampSt(st), when); } catch (e) { return false; }
    return r !== false;
}

/** Shift of a deck as played now (0 when it has none). */
function deckPitch(el) { return el ? (el._pitch != null ? el._pitch : el.pitch || 0) : 0; }

const plugin = {
    name: 'keys',
    armed: new WeakMap(),       // plan entry -> Set of key_moves indices already sent

    reset(engine) { this.armed = new WeakMap(); engine.keys = { shifted: 0, moves: 0, skipped: 0, ramps: 0, log: [] }; },
    note(engine, msg) { const k = engine.keys; k.log.push(msg); if (k.log.length > 20) k.log.shift(); },

    unlock(engine) { this.reset(engine); },
    start(engine) { this.reset(engine); },

    // a deck gets a new track: back to its own key (the worklet keeps a shift across loads)
    load(engine, deck) {
        if (!engine.keys) this.reset(engine);
        if (deck && deck.el && deckPitch(deck.el) !== 0) setDeckPitch(deck.el, 0);
    },

    // the incoming deck has just started, muted: its key_shift now, the one moment nobody hears it
    incoming(engine, t, deck) {
        if (!engine.keys) this.reset(engine);
        const e = deck && deck.entry, st = e ? clampSt(e.key_shift) : 0;
        if (!st) { if (deck && deckPitch(deck.el) !== 0) setDeckPitch(deck.el, 0); return; }
        if (setDeckPitch(deck.el, st)) { engine.keys.shifted++; this.note(engine, `${e.track_id}: ${st > 0 ? '+' : ''}${st} st`); }
        else { engine.keys.skipped++; this.note(engine, `${e.track_id}: no key shift on this deck`); }
    },

    // key_moves on their downbeat, on whichever deck plays the track now
    tick(engine, t) {
        if (!engine.keys) this.reset(engine);
        for (const d of [engine.cur, engine.nxt]) {
            const e = d && d.entry;
            if (!e || !e.key_moves || !e.key_moves.length || !d.started || !d.el || d.el.paused) continue;
            let done = this.armed.get(e);
            if (!done) { done = new Set(); this.armed.set(e, done); }
            const pos = d.pos(t), lead = (d.el.lead != null ? d.el.lead : 0.06) + 0.05;
            e.key_moves.forEach((m, i) => {
                if (done.has(i) || !(m && Number.isFinite(m.at))) return;
                const ahead = (m.at - pos) / (d.rate || 1);
                if (ahead < -0.25) { done.add(i); return; }               // passed (a skip or a jump): never late
                if (ahead > ARM_AHEAD || ahead < lead) return;
                const when = engine.deckTimeAt ? engine.deckTimeAt(d, m.at) : t + ahead;
                done.add(i);
                if (setDeckPitch(d.el, m.st, Math.max(t + 0.03, when - GLIDE_CENTER))) {
                    engine.keys.moves++;
                    this.note(engine, `${e.track_id}: key move to ${m.st} st at ${m.at.toFixed(2)} s`);
                } else { engine.keys.skipped++; this.note(engine, `${e.track_id}: key move skipped (no key shift on this deck)`); }
            });
        }
    },

    // after the mix the incoming glides back to its own tempo: tempo_ramp says over how many bars
    handover(engine, t, out, inn, tw) {
        const ramp = tw && tw.transition && tw.transition.tempo_ramp;
        if (!ramp || !inn || !inn.drift || !Number.isFinite(ramp.bars)) return;
        const bars = Math.max(RAMP_BARS[0], Math.min(RAMP_BARS[1], Math.round(ramp.bars)));
        // never faster than 2% a bar with one deck heard (research 3.9: 8 nudges over 8 bars)
        const pct = Math.abs((inn.drift.from || 1) - 1) * 100;
        inn.drift.bars = Math.max(bars, Math.ceil(pct / 2));
        if (engine.keys) engine.keys.ramps++;
    },

    plan() { this.armed = new WeakMap(); },

    state(engine, s) {
        const k = engine.keys;
        if (!k) return;
        s.keys = { shift: (engine.decks || []).map(d => deckPitch(d && d.el)), shifted: k.shifted, moves: k.moves, skipped: k.skipped, ramps: k.ramps };
    },
};

root.DJKeys = { plugin, setDeckPitch, deckPitch, clampSt, MAX_SHIFT, ARM_AHEAD, GLIDE_CENTER };
if (root.DJEngine && root.DJEngine.use) root.DJEngine.use(plugin);
})(typeof window !== 'undefined' ? window : globalThis);
