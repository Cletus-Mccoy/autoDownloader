/* Resident DJ view: the form, now playing, energy curve, coming up, feedback.
 * Talks to /api/dj/plan (the set), /api/dj/tracks/<id> (beat grids) and
 * /api/dj/events (what happened, for the learner: fire and forget). */
(function () {
'use strict';
const C = window.DJCore;
const el = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const mmss = s => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

let planText = '', planMinutes = null, planId = null, lastState = null, lastArt = null;
const grids = new Map();

function sendEvent(type, fields) {
    if (!planId) return;
    const body = JSON.stringify(C.eventPayload(planId, type, fields));
    try {
        fetch('/api/dj/events', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' }, body })
            .catch(() => {});
    } catch (e) { /* the learner is optional */ }
}

// ── sound health: tell the event log when the sound stopped (never scored) ──
// The audio clock (ctx.currentTime) is driven by the sound card: when the audio thread was held
// up, the clock falls behind the wall clock by about the time the output went silent ("starve").
// A main-thread gap (the page busy) is not silence by itself, but says what went on ("gap").
// At most one of each per WATCH_EVERY_MS, WATCH_MAX per set; slips and gaps in between add up.
const WATCH_MS = 100, SLIP_MS = 50, GAP_MS = 250, WATCH_EVERY_MS = 5000, WATCH_MAX = 60;
const watch = { last: 0, drift: null, plan: null, sent: 0, starve: null, gap: null, pending: null };
function watchSound() {
    const now = performance.now(), dt = now - watch.last, ctx = engine.ctx;
    watch.last = now;
    const cur = engine.cur, nxt = engine.nxt;
    const playing = engine.mode === 'playing' && !engine.paused && ctx && ctx.state === 'running' && cur && cur.entry && cur.started;
    if (!playing) { watch.drift = null; watch.pending = null; return; }
    if (watch.plan !== planId) { watch.plan = planId; watch.sent = 0; watch.starve = watch.gap = null; }
    const drift = now / 1000 - ctx.currentTime, slip = watch.drift == null ? 0 : (drift - watch.drift) * 1000;
    watch.drift = drift;
    const what = () => {
        const decks = (engine.decks || []).filter(d => d.started && d.el && !d.el.paused).map(d => d.name).join('+') || cur.name;
        const loading = nxt && nxt.entry && !nxt.started && !engine.nxtReady ? ', next track loading' : '';
        return { decks, loading, track_id: cur.entry.track_id, next_track_id: nxt && nxt.started && nxt.entry ? nxt.entry.track_id : undefined,
                 position: cur.el.currentTime };
    };
    // A slip counts only once the next tick confirms it. While the page itself is busy (a main-thread gap)
    // Firefox hands out a stale ctx.currentTime: the first tick after the gap reads a slip as long as the gap,
    // the next one reads it back (a negative slip). The sound never stopped (the listener's listen 2026-12-24 20:18:
    // "starve 317 ms" and "gap 318 ms" in one tick). A real dropout stays behind for good.
    if (watch.pending) {
        const p = watch.pending, real = p.slip + Math.min(0, slip);
        watch.pending = null;
        if (real > SLIP_MS) {
            const w = watch.starve || (watch.starve = Object.assign({ ms: 0, n: 0, since: now }, p.what));
            w.ms += real; w.n++;
        }
    }
    if (slip > SLIP_MS) watch.pending = { slip, what: what() };
    if (dt > GAP_MS + WATCH_MS && document.visibilityState === 'visible') {      // hidden tabs run timers once a second
        const w = watch.gap || (watch.gap = Object.assign({ ms: 0, n: 0, since: now }, what()));
        w.ms = Math.max(w.ms, dt - WATCH_MS); w.n++;
    }
    for (const type of ['starve', 'gap']) {
        const w = watch[type];
        if (!w || now - w.since < WATCH_EVERY_MS && watch.sent) continue;
        watch[type] = null;
        if (watch.sent >= WATCH_MAX) continue;
        watch.sent++;
        const n = w.n > 1 ? ` (${w.n}x)` : '';
        sendEvent(type, { track_id: w.track_id, next_track_id: w.next_track_id, position: w.position,
                          value: `${Math.round(w.ms)} ms${n}, decks ${w.decks}${w.loading}` });
    }
}
setInterval(watchSound, WATCH_MS);

async function loadGrid(entry) {
    if (grids.has(entry.track_id)) return grids.get(entry.track_id);
    const r = await fetch(`/api/dj/tracks/${entry.track_id}`);
    const a = r.ok ? await r.json() : null;
    grids.set(entry.track_id, a);
    return a;
}

const engine = new window.DJEngine({ emit: sendEvent, onState: render, loadGrid });
// The visuals window: optional, it only reads the engine (see dj_visual.js).
const visual = window.DJVisual ? window.DJVisual.attach(engine) : null;
el('dj-visuals').addEventListener('click', () => { if (visual) visual.toggle(); });
// The decks and mixer: optional, it only reads the engine (see dj_deckview.js).
const decks = window.DJDeckView ? window.DJDeckView.attach(engine, el('dj-decks')) : null;
el('dj-decks-btn').addEventListener('click', () => { if (decks) decks.toggle(); });

async function requestPlan(body) {
    const r = await fetch('/api/dj/plan', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || `The planner answered ${r.status}`);
    if (!j.tracks || !j.tracks.length) throw new Error('The planner found no tracks for that. Are the tracks analysed yet?');
    return j;
}

function msg(text) { el('dj-msg').textContent = text || ''; }

el('dj-form').addEventListener('submit', async e => {
    e.preventDefault();
    engine.unlock();                       // inside the click: browsers only start audio from one
    const main = document.getElementById('audio');
    if (main && !main.paused) main.pause(); // one sound at a time
    planText = el('dj-text').value.trim();
    planMinutes = parseInt(el('dj-minutes').value, 10) || null;
    if (!planText) return;
    el('dj-start').disabled = true; msg('Planning the set…');
    const set = ++setRequest;
    try {
        // The first tracks first (a quick plan), so the music starts while the whole set plans.
        const body = { text: planText, head: HEAD_TRACKS };
        if (planMinutes) body.minutes = planMinutes;
        const plan = await requestPlan(body);
        planId = plan.plan_id;
        msg('Loading…');
        await engine.start(plan);
        msg('Planning the rest of the set…');
        await planRest(set, plan);
    } catch (err) {
        if (set === setRequest) msg(err.message || String(err));
    } finally {
        el('dj-start').disabled = false;
    }
});

const HEAD_TRACKS = 3;      // tracks in the quick first plan
let setRequest = 0;         // a newer start or stop makes an older set request stale

/** The whole set, continued from the track playing now, applied when it comes. */
async function planRest(set, head) {
    if (!head.partial) return;
    const played = engine.played.length ? engine.played.slice() : [head.tracks[0].track_id];
    const body = { text: planText, plan_id: planId, played };
    if (planMinutes) body.minutes = planMinutes;
    const plan = await requestPlan(body);
    if (set !== setRequest || engine.mode !== 'playing') return;
    planId = plan.plan_id || planId;
    engine.applyPlan(plan);
    const notes = plan.event && Array.isArray(plan.event.notes) ? plan.event.notes.filter(n => typeof n === 'string') : [];
    msg(`${played.length - 1 + plan.tracks.length} tracks planned${plan.event && plan.event.source ? ' (' + plan.event.source + ')' : ''}.${notes.length ? ' ' + notes.join(' ') : ''}`);
}

el('dj-stop').addEventListener('click', () => { setRequest++; engine.stop(); msg('Stopped.'); });
el('dj-skip').addEventListener('click', () => { if (!engine.skip()) msg('Already mixing, or nothing to skip to yet.'); });

function feedback(verdict) {
    // During a mix the verdict is about this mix, otherwise about the last one.
    const tr = transitionNow();
    if (!tr) { msg('No transition yet to rate.'); return; }
    sendEvent('feedback', { track_id: tr.track_id, next_track_id: tr.next_track_id, value: verdict, technique: tr.technique, bars: tr.bars });
    msg(verdict === 'good' ? 'Noted: good transition.' : 'Noted: not this one.');
}
el('dj-good').addEventListener('click', () => feedback('good'));
el('dj-bad').addEventListener('click', () => feedback('bad'));

el('dj-keylock').addEventListener('change', () => engine.setKeyLock(el('dj-keylock').checked));

let volTimer = null;
el('dj-volume').addEventListener('input', () => {
    const v = el('dj-volume').value / 100;
    engine.setVolume(v);
    clearTimeout(volTimer);
    volTimer = setTimeout(() => sendEvent('volume', { track_id: lastState && lastState.current && lastState.current.track_id, value: v }), 1500);
});

// The text box: a nudge (re-plans the rest of the set) or a note about one transition.
const PLACEHOLDER = {
    nudge: 'Nudge the DJ: more energy, no vocals for a bit…',
    note: 'What do you think of this transition? Too long, muddy bass, great drop…',
};
let textMode = 'nudge';
document.querySelectorAll('[data-text-mode]').forEach(b => b.addEventListener('click', () => {
    textMode = b.dataset.textMode;
    document.querySelectorAll('[data-text-mode]').forEach(x => {
        const on = x.dataset.textMode === textMode;
        x.classList.toggle('bg-indigo-700', on); x.classList.toggle('bg-gray-900', !on);
        x.setAttribute('aria-checked', on ? 'true' : 'false');
    });
    el('dj-nudge').placeholder = PLACEHOLDER[textMode];
    el('dj-nudge').focus();
}));

/** The transition a verdict or note is about: the mix running now, else the last one. */
function transitionNow() {
    const s = lastState;
    if (!s) return null;
    if (s.inTransition && s.window) {
        return { track_id: s.queue[s.idx].track_id, next_track_id: (s.queue[s.idx + 1] || {}).track_id,
                 technique: s.window.technique, bars: s.window.bars, position: s.position };
    }
    return s.lastTransition;
}

function sendNote(text) {
    const tr = transitionNow();
    if (!tr) { msg('No transition yet to comment on.'); return false; }
    sendEvent('note', { track_id: tr.track_id, next_track_id: tr.next_track_id, technique: tr.technique, bars: tr.bars,
                        position: tr.position, value: text });
    const q = lastState.queue || [], name = id => { const t = q.find(x => x.track_id === id); return t ? (t.title || 'track ' + id) : 'track ' + id; };
    msg(`Noted for ${name(tr.track_id)} → ${name(tr.next_track_id)}: “${text}”`);
    return true;
}

el('dj-nudge-form').addEventListener('submit', async e => {
    e.preventDefault();
    if (textMode === 'note') {
        const text = el('dj-nudge').value.trim();
        if (text && sendNote(text)) el('dj-nudge').value = '';
        return;
    }
    const nudge = el('dj-nudge').value.trim();
    if (!nudge || engine.mode !== 'playing') return;
    sendEvent('nudge', { track_id: lastState && lastState.current && lastState.current.track_id, value: nudge });
    msg('Re-planning…');
    try {
        const body = { text: planText, plan_id: planId, played: engine.played.slice(), nudge };
        if (planMinutes) body.minutes = planMinutes;
        const plan = await requestPlan(body);
        planId = plan.plan_id || planId;
        engine.applyPlan(plan);
        sendEvent('replan', { value: nudge });
        el('dj-nudge').value = '';
        msg(`Got it: ${nudge}`);
    } catch (err) {
        msg(err.message || String(err));
    }
});

// The main player bar starting a song ends the set: one sound at a time.
document.addEventListener('DOMContentLoaded', () => {
    // Without a secure context the engine falls back silently (dj_engine.js unlock): say so before the first
    // listen, not in the status line (the listener listened five days to the fallback on http://<address>:8099)
    if (window.isSecureContext === false || typeof AudioWorkletNode === 'undefined') el('dj-reduced').classList.remove('hidden');
    const main = document.getElementById('audio');
    if (main) main.addEventListener('play', () => { if (engine.mode === 'playing') { engine.stop(); msg('Stopped: the player started a song.'); } });
    showLearned();
});

// While a set plays, the space bar and the media keys pause and resume the set
// instead of starting the player's own song (which would end the set).
document.addEventListener('keydown', e => {
    if (e.key !== ' ' || engine.mode !== 'playing' || e.ctrlKey || e.metaKey || e.altKey) return;
    const a = document.activeElement;
    if (a && ['INPUT', 'SELECT', 'TEXTAREA'].includes(a.tagName) && a.type !== 'range') return;
    e.preventDefault(); e.stopPropagation();       // capture phase: the player's handler never sees it
    engine.togglePause();
}, true);
let mediaKeysOurs = false;
function routeMediaKeys(ours) {
    if (!('mediaSession' in navigator) || ours === mediaKeysOurs) return;
    mediaKeysOurs = ours;
    const ms = navigator.mediaSession, main = document.getElementById('audio');
    try {
        ms.setActionHandler('play', ours ? () => engine.resume() : () => main && main.play());
        ms.setActionHandler('pause', ours ? () => engine.pause() : () => main && main.pause());
    } catch (e) { /* not supported */ }
}

// "What I learned": a few plain sentences from the learner, read only.
async function showLearned() {
    try {
        const r = await fetch('/api/dj/learned');
        const j = r.ok ? await r.json() : null;
        const lines = (j && j.sentences) || [];
        el('dj-learned').textContent = lines.length ? 'What I learned: ' + lines.slice(0, 3).join(' ') : '';
        el('dj-learned').classList.toggle('hidden', !lines.length);
    } catch (e) { /* optional */ }
}

// ── render ────────────────────────────────────────────────────────────────
function render(s) {
    if (lastState && lastState.mode === 'playing' && s.mode !== 'playing') showLearned();
    lastState = s;
    if (visual) visual.update(s);
    routeMediaKeys(s.mode === 'playing');
    const live = s.mode !== 'idle' || (s.queue && s.queue.length);
    el('dj-live').classList.toggle('hidden', !live);
    el('dj-stop').classList.toggle('hidden', s.mode !== 'playing');
    if (s.plan && s.plan.event) {
        // the planner's notes (a genre the library lacks, a set that ends early) stay visible next to the title
        const notes = Array.isArray(s.plan.event.notes) ? s.plan.event.notes.filter(n => typeof n === 'string') : [];
        el('dj-event').textContent = (s.plan.event.title || '') + (notes.length ? ' · ' + notes.join(' ') : '');
    }
    const t = s.current;
    if (t) {
        el('dj-title').textContent = t.title || `Track ${t.track_id}`;
        el('dj-artist').textContent = t.artist || '';
        const g = s.grid || {};
        const bpm = (g.bpm || t.bpm || 0) * (s.rate || 1);
        el('dj-meta').textContent = [bpm ? `${bpm.toFixed(1)} bpm` : '', g.key || '', g.camelot || t.camelot || '', t.playlist || ''].filter(Boolean).join(' · ');
        if (lastArt !== t.track_id) {
            lastArt = t.track_id;
            const img = el('dj-art');
            img.classList.add('hidden');
            img.onload = () => img.classList.remove('hidden');
            img.onerror = () => img.classList.add('hidden');
            img.src = `/api/art/${t.track_id}?s=256`;
        }
        const end = (s.window && s.window.startOut) || t.mix_out || (g.duration || 1);
        const from = t.play_from || 0;
        el('dj-prog').style.width = `${C.clamp((s.position - from) / Math.max(1, end - from), 0, 1) * 100}%`;
    }
    let status = '';
    if (s.mode === 'done') status = 'Set finished.';
    else if (s.paused) status = 'Paused (space bar to go on).';
    else if (s.inTransition && s.window) status = `Mixing: ${C.describeTransition(s.window)}${s.phaseError != null ? ` · phase ${(s.phaseError * 1000).toFixed(0)} ms` : ''}`;
    else if (s.window) status = `Next mix in ${mmss(s.window.toMix)} · ${C.describeTransition(s.window)}`;
    else if (s.mode === 'playing' && !(s.queue || [])[s.idx + 1]) status = 'Last track of the set.';
    if (s.warning) status = `${s.warning}${status ? ' · ' + status : ''}`;   // e.g. no secure context: no key lock
    el('dj-status').textContent = status;

    const tracks = s.queue || [];
    el('dj-curve-line').setAttribute('points', C.energyPoints(tracks, 600, 80));
    if (t && tracks.length) {
        const x = ((t.set_time || 0) + Math.max(0, s.position - (t.play_from || 0))) / C.setLength(tracks) * 600;
        el('dj-curve-now').setAttribute('x1', x.toFixed(1)); el('dj-curve-now').setAttribute('x2', x.toFixed(1));
    }
    const next = tracks.slice(s.idx + 1, s.idx + 9);
    const into = i => (i === 0 ? tracks[s.idx] : next[i - 1]);
    el('dj-next').innerHTML = next.length ? next.map((n, i) => {
        const prev = into(i);
        return `<li class="flex flex-col"><div class="flex gap-2 items-baseline"><span class="font-semibold truncate">${esc(n.title || 'Track ' + n.track_id)}</span>
            <span class="text-gray-400 truncate">${esc(n.artist || '')}</span>
            <span class="ml-auto text-xs text-gray-500 flex-shrink-0">${n.bpm ? Math.round(n.bpm) + ' bpm' : ''} ${esc(n.camelot || '')}</span></div>
            <div class="text-xs text-indigo-300">↳ ${esc(C.describeTransition(prev && prev.transition))}${prev && prev.transition && prev.transition.explore ? ' · trying something new' : ''}</div>
            ${n.reasons && n.reasons.length ? `<div class="text-[11px] text-gray-500 truncate">${esc(n.reasons.join(' · '))}</div>` : ''}</li>`;
    }).join('') : '<li class="text-gray-500">Nothing after this one.</li>';
}
})();
