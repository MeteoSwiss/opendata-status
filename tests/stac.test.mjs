// Time limits of the live query (src/stac.mjs): a stalled request must never hold up the page.
// Run: node --test tests/stac.test.mjs
import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import {measureWithDeadline, request, withDeadline} from '../src/stac.mjs';

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

// a server that never answers, but stops when the request is aborted (like the browser's fetch)
const stalledFetch = () => (url, {signal}) => new Promise((_, reject) => {
  signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), {name: 'AbortError'})));
});

test('request: a stalled request is aborted after the time limit', async () => {
  globalThis.fetch = stalledFetch();
  const start = Date.now();
  await assert.rejects(request('https://example.org/x', {}, (r) => r.json(), 50), {name: 'AbortError'});
  assert.ok(Date.now() - start < 1000);
});

test('request: the time limit also covers reading the body', async () => {
  globalThis.fetch = (url, {signal}) => Promise.resolve({
    ok: true,
    json: () => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('aborted')))),
  });
  await assert.rejects(request('https://example.org/x', {}, (r) => r.json(), 50), /aborted/);
});

test('request: HTTP errors are errors', async () => {
  globalThis.fetch = () => Promise.resolve({ok: false, status: 503});
  await assert.rejects(request('https://example.org/x'), /HTTP 503/);
});

test('request: answer within the time limit, no request is cached', async () => {
  let options;
  globalThis.fetch = (url, o) => { options = o; return Promise.resolve({ok: true, json: () => Promise.resolve({a: 1})}); };
  assert.deepEqual(await request('https://example.org/x', {}, (r) => r.json(), 50), {a: 1});
  assert.equal(options.cache, 'no-store');
});

test('withDeadline: code that ignores the abort cannot hold up the result', async () => {
  await assert.rejects(withDeadline(new Promise(() => {}), 50, 'smn'), /smn: timeout after 50 ms/);
  assert.equal(await withDeadline(Promise.resolve(42), 50), 42);
});

test('measureWithDeadline: a stalled STAC API makes the measurement fail', async (tc) => {
  tc.mock.timers.enable({apis: ['setTimeout']}); // simulated clock: no real 20-second request timer
  globalThis.fetch = () => new Promise(() => {}); // never answers and ignores the abort as well
  const item = {key: 'smn', collection: 'ch.meteoschweiz.ogd-smn', metric: 'age'};
  const measuring = measureWithDeadline('https://example.org/api', item, 50);
  tc.mock.timers.tick(50);
  await assert.rejects(measuring, /smn: timeout/);
});

import fs from 'node:fs';
import {serviceForHost, servicesForIncident} from '../src/statusPages.mjs';

const SERVICES = JSON.parse(fs.readFileSync(new URL('../config.json', import.meta.url))).services;

test('status pages: host and incident layer lead to the operator', () => {
  assert.equal(serviceForHost(SERVICES, 'rgw.cscs.ch').status_page, 'https://status.cscs.ch/');
  assert.equal(serviceForHost(SERVICES, 'data.geo.admin.ch').status_page, 'https://docs.geo.admin.ch/page/status-page.html');
  assert.equal(serviceForHost(SERVICES, 'example.org'), null);
  assert.deepEqual(servicesForIncident(SERVICES, {layer: 'storage', hosts: ['rgw.cscs.ch']}).map((s) => s.key), ['svc-cscs-s3']);
  assert.deepEqual(servicesForIncident(SERVICES, {layer: 'catalog'}).map((s) => s.key), ['svc-catalog']);
  assert.deepEqual(servicesForIncident(SERVICES, {layer: 'delivery'}), []);
  assert.deepEqual(servicesForIncident(SERVICES, {layer: 'delivery', services: [{key: 'svc-catalog'}]}).map((s) => s.key), ['svc-catalog']);
});

// Title, summary and duration of incidents (src/incidentText.mjs)
import {incidentSummary, incidentTitle, shownMinutes} from '../src/incidentText.mjs';

// excerpt of the German texts of src/strings.js
const de = {
  bf: {colon: ': '},
  groups: {A: 'A · Bodenmessdaten', D: 'D · Radardaten', E: 'E · Prognosedaten'},
  inc: {late: 'verspätet', incomplete: 'unvollständig', noCurrent: 'keine aktuellen Daten', notAvailable: 'Dateien nicht abrufbar', service: 'gestört',
    files: (k, n) => `Es waren nur ${k} von ${n} Dateien verfügbar.`,
    delay: (d) => `Bilder waren teils erst ${d} nach der Messung abrufbar.`,
    sets: (n) => `${n} Datensätze waren betroffen.`},
};
const GROUP = {smn: 'A', pollen: 'A', 'radar-rzc': 'D', 'radar-cpc': 'D', lf: 'E'};
const title = (x) => incidentTitle(x, de, 'de', (k) => k, (k) => GROUP[k]);
const summary = (x) => incidentSummary(x, de, 'de', (min) => `${Math.round(min)} Min.`);
const ds = (key, reasons = [], more = {}) => ({key, reasons, severity: 'warn', details: [], ...more});

test('incident title: up to two datasets by name, more by group', () => {
  assert.equal(title({datasets: [ds('lf', ['run_incomplete'])]}), 'lf: unvollständig');
  assert.equal(title({datasets: [ds('radar-rzc', ['late']), ds('radar-cpc', ['late'])]}), 'radar-rzc, radar-cpc: verspätet');
  assert.equal(title({datasets: [ds('radar-rzc'), ds('smn', ['no_new_data'], {severity: 'bad'}), ds('pollen')]}),
    'Bodenmessdaten, Radardaten: keine aktuellen Daten');
  assert.equal(title({datasets: [ds('lf', ['download_failed'])]}), 'lf: Dateien nicht abrufbar');
});

test('incident title: service outages, with and without datasets', () => {
  assert.equal(title({services: [{key: 'svc'}], datasets: []}), 'svc: gestört');
  assert.equal(title({services: [{key: 'svc'}], datasets: [ds('lf', ['late'])]}), 'svc: gestört; lf: verspätet');
});

test('incident texts written by hand come first, English where the language is missing', () => {
  const x = {title: {en: 'T', de: 'Titel'}, summary: {en: 'S'}, datasets: [ds('lf')]};
  assert.equal(title(x), 'Titel');
  assert.equal(summary(x), 'S');
});

test('incident summary: files, latest image, number of datasets', () => {
  assert.equal(summary({datasets: [ds('lf', ['run_incomplete'], {details: ['25/32']})]}), 'Es waren nur 25 von 32 Dateien verfügbar.');
  assert.equal(summary({datasets: [ds('radar-rzc', [], {backfill: {unit: 'image', late: ['x'], max_delay_min: 41.4}})]}),
    'Bilder waren teils erst 41 Min. nach der Messung abrufbar.');
  assert.equal(summary({datasets: [ds('smn'), ds('pollen'), ds('lf')]}), '3 Datensätze waren betroffen.');
  assert.equal(summary({datasets: [ds('lf', ['late'])]}), '');
});

test('incident duration matches the times shown without seconds', () => {
  assert.equal(shownMinutes('2026-12-17T17:15:00Z', '2026-12-17T17:26:54Z'), 11);
});
