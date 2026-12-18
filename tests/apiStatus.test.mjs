// Rules of the banner about the STAC API (src/apiStatus.mjs) and the probe (src/stac.mjs).
// Run: node --test tests/apiStatus.test.mjs
import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import {apiState, liveFailShare, partState, probeFinding, SLOW_MS, SLOW_PART_MS, WAKE_GRACE_MS} from '../src/apiStatus.mjs';
import {probeApi} from '../src/stac.mjs';

const now = new Date('2026-12-17T12:00:00Z');
const ago = (min) => new Date(+now - min * 60e3);
const liveMaxMs = 10 * 60e3;
const ok = (min = 1) => ({measuredAt: ago(min)});
const failed = (min = 1) => ({measuredAt: ago(30), failedAt: ago(min)});
const live = (nOk, nFailed) => Object.fromEntries([
  ...Array.from({length: nOk}, (_, i) => [`ok${i}`, ok()]),
  ...Array.from({length: nFailed}, (_, i) => [`f${i}`, failed()]),
]);
const state = (x) => apiState({probe: null, live: {}, incidents: [], now, liveMaxMs, ...x});

test('normal: no banner', () => {
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1)}, live: live(10, 0)}).level, null);
});

test('probe fails: down, since the first failed probe', () => {
  const s = state({probe: {ok: false, ms: 10e3, at: ago(1), firstFailedAt: ago(11), streak: 2}, live: live(10, 0)});
  assert.equal(s.level, 'down');
  assert.deepEqual(s.since, ago(11));
});

test('no probe yet, nearly all live queries fail: down', () => {
  assert.equal(state({live: live(1, 9)}).level, 'down');
});

test('slow probe: limited', () => {
  assert.equal(state({probe: {ok: true, ms: SLOW_MS + 1, at: ago(1), streak: 2}}).level, 'limited');
});

test('a quarter of the live queries fail: limited; a single one: nothing', () => {
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1)}, live: live(6, 2)}).level, 'limited');
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1)}, live: live(9, 1)}).level, null);
});

test('too few live results are not used', () => {
  assert.equal(liveFailShare(live(0, 2), now, liveMaxMs), null);
});

test('outdated probe is ignored', () => {
  assert.equal(state({probe: {ok: false, ms: 0, at: ago(20)}, live: live(10, 0)}).level, null);
});

test('ongoing STAC API incident of the scheduled check: limited while the probe answers, start from the incident', () => {
  const inc = {id: 'x', layer: 'catalog', ongoing: true, start: ago(45).toISOString()};
  const s = state({incidents: [inc]});
  assert.equal(s.level, 'limited');
  assert.deepEqual(s.since, ago(45));
  assert.equal(state({probe: {ok: false, ms: 0, at: ago(1), firstFailedAt: ago(2), streak: 2}, incidents: [inc]}).since.getTime(), +ago(45));
});

test('incidents of single datasets do not raise the banner', () => {
  assert.equal(state({incidents: [{id: 'y', layer: 'delivery', ongoing: true, start: ago(30).toISOString()}]}).level, null);
});

test('ended STAC API incident: resolved for an hour', () => {
  const inc = (endMin) => ({id: 'z', layer: 'catalog', ongoing: false, start: ago(120).toISOString(), end: ago(endMin).toISOString()});
  assert.equal(state({incidents: [inc(30)]}).level, 'resolved');
  assert.equal(state({incidents: [inc(90)]}).level, null);
});

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

// fetch that answers per URL: catalog = landing page, search = POST /search, download = the file
const routes = (catalog, search, download) => (url, opts = {}) => {
  const f = String(url).endsWith('/search') ? search : String(url).includes('/api/') ? catalog : download;
  return f(url, opts);
};
const answer = () => Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({}), arrayBuffer: () => Promise.resolve(new ArrayBuffer(8))});
const status = (code) => () => Promise.resolve({ok: false, status: code});
const API = 'https://example.org/api/stac/v1';

test('probe: one retry when the catalog does not answer; a single lost request does not count', async () => {
  let n = 0;
  globalThis.fetch = routes(() => (++n === 1 ? Promise.reject(new Error('lost')) : answer()), answer, answer);
  const r = await probeApi(API, {retryMs: 0});
  assert.equal(r.ok, true);
  assert.equal(n, 2);
  assert.equal(r.parts.search.ok, true);
});

test('probe: catalog HTTP errors twice: not ok, never rejects', async () => {
  globalThis.fetch = routes(status(503), answer, answer);
  const r = await probeApi(API, {retryMs: 0});
  assert.equal(r.ok, false);
  assert.match(r.error, /503/);
  assert.equal(r.parts.catalog.status, 503);
});

test('probe: search fails with 503, downloads work (17 Dec 2026): parts named, no retry', async () => {
  let catalogCalls = 0;
  globalThis.fetch = routes(() => { catalogCalls += 1; return answer(); }, status(503), answer);
  const r = await probeApi(API, {retryMs: 0});
  assert.equal(r.ok, true);
  assert.equal(catalogCalls, 1);
  assert.deepEqual([r.parts.search.ok, r.parts.search.status, r.parts.download.ok], [false, 503, true]);
});

test('probe: a part without an answer counts as timeout', async () => {
  globalThis.fetch = routes(answer, (url, {signal}) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new Error('aborted')));
  }), answer);
  const r = await probeApi(API, {retryMs: 0, partTimeoutMs: 50});
  assert.equal(r.parts.search.timeout, true);
  assert.equal(r.parts.search.status, null);
});

test('part states: ok, slow, failed', () => {
  assert.equal(partState({ok: true, ms: 300}), 'ok');
  assert.equal(partState({ok: true, ms: SLOW_MS + 1}), 'slow');
  assert.equal(partState({ok: true, ms: SLOW_MS + 1}, 'search'), 'ok');
  assert.equal(partState({ok: true, ms: SLOW_PART_MS.search + 1}, 'search'), 'slow');
  assert.equal(partState({ok: false, ms: 30e3, status: 503}), 'failed');
  assert.equal(partState(undefined), null);
});

test('catalog fast, search failing: limited, with the measured parts', () => {
  const parts = {catalog: {ok: true, ms: 300}, search: {ok: false, ms: 30e3, status: 503}, download: {ok: true, ms: 200}};
  const s = state({probe: {ok: true, ms: 300, at: ago(1), parts, streak: 2}});
  assert.equal(s.level, 'limited');
  assert.equal(s.parts, parts);
  assert.deepEqual(s.measuredAt, ago(1));
});

test('slow downloads alone: limited; all parts fast: no banner', () => {
  const fast = {ok: true, ms: 300};
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1), streak: 2, parts: {catalog: fast, search: fast, download: {ok: true, ms: SLOW_PART_MS.download + 1}}}}).level, 'limited');
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1), parts: {catalog: fast, search: fast, download: fast}}}).level, null);
});

// Less noise (Dec 2026): findings need two probes in a row; wake-up and offline are not API outages

test('a single failed or slow probe raises no banner; the second in a row does', () => {
  const failed = {ok: false, ms: 10e3, at: ago(1), firstFailedAt: ago(6)};
  assert.equal(state({probe: {...failed, streak: 1}, live: live(10, 0)}).level, null);
  assert.equal(state({probe: {...failed, streak: 2}, live: live(10, 0)}).level, 'down');
  const slow = {ok: true, ms: SLOW_MS + 1, at: ago(1)};
  assert.equal(state({probe: {...slow, streak: 1}}).level, null);
});

test('search slower than 5 s but within its own limit: no finding', () => {
  const fast = {ok: true, ms: 300};
  const p = {ok: true, ms: 300, at: ago(1), streak: 2, parts: {catalog: fast, search: {ok: true, ms: 8e3}, download: fast}};
  assert.equal(probeFinding(p), false);
  assert.equal(state({probe: p}).level, null);
});

test('offline device: own banner, never an API outage', () => {
  assert.equal(state({offline: true, probe: {ok: false, ms: 0, at: ago(1), streak: 3}, live: live(0, 10)}).level, 'offline');
});

test('failures right after waking up do not count; later ones do', () => {
  const woke = ago(1);
  const justAfter = Object.fromEntries(Array.from({length: 10}, (_, i) => [`f${i}`, {failedAt: new Date(+woke + 10e3)}]));
  assert.equal(state({live: justAfter, wokeAt: woke}).level, null);
  const later = Object.fromEntries(Array.from({length: 10}, (_, i) => [`f${i}`, {failedAt: ago(1)}]));
  assert.equal(state({live: later, wokeAt: new Date(+ago(1) - WAKE_GRACE_MS - 1e3)}).level, 'down');
});

test('ongoing incident of the scheduled check is ignored while the browser probe finds the API normal', () => {
  const inc = {id: 'x', layer: 'catalog', ongoing: true, start: ago(45).toISOString()};
  assert.equal(state({probe: {ok: true, ms: 300, at: ago(1)}, live: live(10, 0), incidents: [inc]}).level, null);
  // without a current probe the incident still shows
  assert.equal(state({incidents: [inc]}).level, 'limited');
});
