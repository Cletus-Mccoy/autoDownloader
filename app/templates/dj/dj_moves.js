/* Resident DJ performance moves in the engine: the plan's beat jumps and cue
 * juggles (track.jumps, planned by scripts/dj/moves.py) played through
 * engine.jumpAt, sample-exact on the deck's own timeline
 * (dj-perform-contract.md sections 3 and 5).
 *
 * A jump {at, to, kind, bars|beats, group?} is in file seconds of the playing
 * track: from the moment the deck plays `at` it plays `to` (a 46 ms seek
 * crossfade centred on that sample, dj_stretch.md). Kinds: extend (back by
 * whole phrases), skip (forward), cue, juggle (a group of jumps on beats over a
 * phrase's last bar, landing where the track would be anyway).
 *
 * Rules (contract 5, R2, R3, R7): only the deck that is `cur`, never in a mix,
 * never at or past PREROLL + 4 beats before the planned mix (refused, counted);
 * each jump goes on the clock between el.lead + 5 ms and ARM_AHEAD + el.lead
 * before it sounds; the next jump is worked out only after the last one is
 * heard (a juggle's positions repeat, so the deck's timeline must have it).
 * One pass a tick, a few comparisons: no audio nodes, nothing at idle. The
 * other decks, the lock and the scheduler are not touched. */
(function (root) {
'use strict';
const E = root.DJEngine, C = root.DJCore;
if (!E || !E.use) return;

const PREROLL = 4.0;          // dj_engine.js PREROLL (s)
const ARM_AHEAD = 0.25;       // s on top of el.lead: the latest a jump goes on the clock (ticks are 25 ms)
const LATE = 0.005;           // s on top of el.lead: closer than this it would land late: missed
const PASSED = 0.002;         // s: a jump whose `at` the deck is already past (a skip, a seek): missed

function stateOf(engine) {
    return engine._moves || (engine._moves = { done: 0, missed: 0, refused: 0, log: [], entry: null, deck: null,
                                               idx: 0, dead: new Set(), until: 0, errs: [] });
}
function reset(s, deck, entry) { s.deck = deck; s.entry = entry; s.idx = 0; s.dead = new Set(); s.until = 0; }
function drop(s, j, why) {
    if (why === 'refused') s.refused++; else s.missed++;
    s.errs.push({ at: j.at, kind: j.kind, why });
    if (j.group) s.dead.add(j.group);
}
/** The jumps of j's juggle group, in order (j alone when it has none). */
function groupOf(jumps, i) {
    const g = jumps[i].group;
    if (!g) return [jumps[i]];
    const out = [];
    for (let k = i; k < jumps.length && jumps[k].group === g; k++) out.push(jumps[k]);
    return out;
}

const plugin = {
    name: 'moves',
    start(engine) { engine._moves = null; },
    stop(engine) { if (engine._moves) engine._moves.entry = null; },
    plan(engine) { if (engine._moves) engine._moves.entry = null; },   // a new plan: the playing track's jumps from its new entry
    tick(engine, t, posA) {
        const d = engine.cur, entry = d && d.entry;
        const jumps = entry && entry.jumps;
        if (!jumps || !jumps.length) return;
        const s = stateOf(engine);
        if (s.entry !== entry || s.deck !== d) reset(s, d, entry);
        if (engine.mode !== 'playing' || engine.paused || engine.inTransition || !d.started || !d.el.seekAt || !d.grid) return;
        const lead = d.el.lead || 0;
        while (s.idx < jumps.length) {
            if (t < s.until) return;                          // the last jump is not heard yet
            const j = jumps[s.idx];
            if (j.group && s.dead.has(j.group)) { s.idx++; continue; }
            const head = !j.group || s.idx === 0 || jumps[s.idx - 1].group !== j.group;
            if (head && j.at < posA - PASSED) { drop(s, j, 'passed'); s.idx++; continue; }
            const when = engine.deckTimeAt(d, j.at);
            if (!Number.isFinite(when)) { drop(s, j, 'never heard'); s.idx++; continue; }
            if (when - t > ARM_AHEAD + lead) return;          // later
            if (when - t < lead + LATE) { drop(s, j, 'late'); s.idx++; continue; }
            if (head) {
                // never into the next mix: the whole juggle is checked at its first jump
                const tw = engine.tw;
                if (tw && !C.isSegueLike(tw.technique)) {
                    const lim = tw.startOut - PREROLL * d.rate - 4 * 60 / (d.grid.bpm || 120);
                    if (groupOf(jumps, s.idx).some(x => Math.max(x.at, x.to) > lim)) { drop(s, j, 'refused'); s.idx++; continue; }
                }
            }
            const bars = j.kind === 'juggle' ? null : (Number.isFinite(j.bars) ? j.bars : null);
            const r = engine.jumpAt(d, j.at, j.to, bars, when);
            if (!r) { drop(s, j, 'refused'); s.idx++; continue; }
            s.done++;
            s.log.push({ at: j.at, to: j.to, when: r.at, planned: when, kind: j.kind, group: j.group || null });
            s.until = r.at + PASSED;
            s.idx++;
        }
    },
    state(engine, st) {
        const m = engine._moves;
        if (m) st.moves = { done: m.done, missed: m.missed, refused: m.refused, next: m.entry && m.entry.jumps ? m.entry.jumps[m.idx] || null : null };
    },
};

E.use(plugin);
root.DJMoves = { plugin, PREROLL, ARM_AHEAD, stats: engine => engine._moves || null };
})(typeof window !== 'undefined' ? window : globalThis);
