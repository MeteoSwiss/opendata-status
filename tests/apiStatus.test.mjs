// Rules of the banner about the STAC API (src/apiStatus.mjs) and the probe (src/stac.mjs).
// Run: node --test tests/apiStatus.test.mjs
import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import {apiState, liveFailShare, SLOW_MS} from '../src/apiStatus.mjs';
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
  const s = state({probe: {ok: false, ms: 10e3, at: ago(1), firstFailedAt: ago(11)}, live: live(10, 0)});
  assert.equal(s.level, 'down');
  assert.deepEqual(s.since, ago(11));
});

test('no probe yet, nearly all live queries fail: down', () => {
  assert.equal(state({live: live(1, 9)}).level, 'down');
});

test('slow probe: limited', () => {
  assert.equal(state({probe: {ok: true, ms: SLOW_MS + 1, at: ago(1)}}).level, 'limited');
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
  const s = state({probe: {ok: true, ms: 300, at: ago(1)}, incidents: [inc]});
  assert.equal(s.level, 'limited');
  assert.deepEqual(s.since, ago(45));
  assert.equal(state({probe: {ok: false, ms: 0, at: ago(1), firstFailedAt: ago(2)}, incidents: [inc]}).since.getTime(), +ago(45));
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

test('probe: one retry; a single lost request does not count', async () => {
  let n = 0;
  globalThis.fetch = () => (++n === 1 ? Promise.reject(new Error('lost'))
    : Promise.resolve({ok: true, json: () => Promise.resolve({})}));
  const r = await probeApi('https://example.org', {retryMs: 0});
  assert.equal(r.ok, true);
  assert.equal(n, 2);
});

test('probe: HTTP errors twice: not ok, never rejects', async () => {
  globalThis.fetch = () => Promise.resolve({ok: false, status: 503});
  const r = await probeApi('https://example.org', {retryMs: 0});
  assert.equal(r.ok, false);
  assert.match(r.error, /503/);
});
