// State of the STAC API itself, for the banner at the top of the page (src/ApiBanner.jsx).
// Pure functions without network access, so that the rules can be tested (tests/apiStatus.test.mjs).
//
// Three sources:
//   - probe: the browser asks the API's landing page directly (src/stac.mjs, probeApi), with one retry
//   - live: the live queries per dataset (a share of failed queries points at the API, not at datasets)
//   - incidents: incidents.json of the scheduled check; layer "catalog" means nearly all datasets
//
// Result: {level: 'down' | 'limited' | 'resolved' | null, since, incident}

// A probe counts for this long (the page probes on load and every refresh, i.e. every 5 minutes)
export const PROBE_MAX_MS = 15 * 60e3;
// An answer slower than this counts as limited availability: the landing page (catalog) normally
// answers in well under a second; search and file download take longer at times without a problem
export const SLOW_MS = 5e3;
export const SLOW_PART_MS = {catalog: SLOW_MS, search: 10e3, download: 10e3};
// A finding of the probe (failed, slow, a part failing or slow) raises the banner only when this many
// probes in a row show it: a single lost or slow request (e.g. a short network hiccup on the user's
// side) is not an outage. With a probe every 5 minutes, a real outage shows after 5 minutes at most.
export const CONFIRM_PROBES = 2;
// After the page becomes visible again (computer woke up, tab brought to the front), the network of
// the device may still be reconnecting: failed live queries of this period do not count
export const WAKE_GRACE_MS = 60e3;
// Share of failed live queries from which the API counts as limited, and as down without a probe
export const LIMITED_SHARE = 0.25;
export const DOWN_SHARE = 0.8;
// The live share is only used from this many datasets with a result
export const MIN_LIVE = 3;
// «Resolved» is shown for this long after the end of an incident of the STAC API
export const RESOLVED_MS = 60 * 60e3;

// Share of datasets whose latest live query failed (failure newer than the last success and still current)
// Failures before `ignoreBefore` (end of the grace period after waking up) do not count.
export function liveFailShare(live, now, maxMs, ignoreBefore = null) {
  const counted = (x) => x.failedAt && !(ignoreBefore && x.failedAt < ignoreBefore);
  const recent = Object.values(live || {}).filter((x) => {
    const at = Math.max(counted(x) ? +x.failedAt : 0, +x.measuredAt || 0);
    return at && now - at <= maxMs;
  });
  if (recent.length < MIN_LIVE) return null;
  const failed = recent.filter((x) => counted(x) && (!x.measuredAt || x.failedAt > x.measuredAt));
  return failed.length / recent.length;
}

// State of one part of the probe: 'ok', 'slow' or 'failed' (null without a measurement)
export function partState(part, key = 'catalog') {
  if (!part) return null;
  if (!part.ok) return 'failed';
  return part.ms > (SLOW_PART_MS[key] || SLOW_MS) ? 'slow' : 'ok';
}

// Does a probe show anything (failed, slow, a part failing or slow)? Used to count findings in a row.
export function probeFinding(probe) {
  if (!probe) return false;
  if (!probe.ok || probe.ms > SLOW_MS) return true;
  return Boolean(probe.parts && ['search', 'download'].some((k) => {
    const s = partState(probe.parts[k], k);
    return s && s !== 'ok';
  }));
}

// probe.streak: number of probes in a row with a finding, this one included (missing: 1).
// offline: the browser reports no network (navigator.onLine false). wokeAt: when the page last
// became visible again after a while.
export function apiState({probe, live, incidents, now, liveMaxMs, offline = false, wokeAt = null}) {
  // without network on the user's side, nothing can be said about the STAC API
  if (offline) return {level: 'offline'};
  const list = incidents || [];
  const current = probe && now - probe.at <= PROBE_MAX_MS ? probe : null;
  const confirmed = current && (!probeFinding(current) || (current.streak || 1) >= CONFIRM_PROBES);
  // a finding not yet confirmed by a second probe counts as no current probe at all
  const probeOk = confirmed ? current : null;
  const share = liveFailShare(live, now, liveMaxMs, wokeAt ? new Date(+wokeAt + WAKE_GRACE_MS) : null);
  // the scheduled check runs about every 15–40 minutes: an incident it still lists as ongoing does not
  // count while the browser's own probe (every 5 minutes) finds the API normal again
  const fineNow = probeOk && !probeFinding(probeOk) && (share === null || share < LIMITED_SHARE);
  const catalog = fineNow ? null : list.find((x) => x.layer === 'catalog' && x.ongoing);
  const since = (detected) => (catalog ? new Date(catalog.start) : detected || null);
  // what the banner names per part (search, catalog, download), with the time of the measurement
  const parts = probeOk && probeOk.parts ? {parts: probeOk.parts, measuredAt: probeOk.at} : {};
  const searchOrFiles = probeOk && probeOk.parts
    && ['search', 'download'].some((k) => partState(probeOk.parts[k], k) && partState(probeOk.parts[k], k) !== 'ok');

  if (probeOk && !probeOk.ok) return {level: 'down', since: since(probeOk.firstFailedAt), incident: catalog || null, ...parts};
  // no current (confirmed) probe: nearly all live queries failing is enough
  if (!probeOk && share !== null && share >= DOWN_SHARE) return {level: 'down', since: since(null), incident: catalog || null};
  // reachable, but slow, search or download failing or slow, many queries failing, or the scheduled
  // check still sees an incident
  if ((probeOk && probeOk.ms > SLOW_MS) || searchOrFiles || (share !== null && share >= LIMITED_SHARE) || catalog) {
    return {level: 'limited', since: since(null), incident: catalog || null, ...parts};
  }
  // recently ended incident of the STAC API: say that it is over
  const ended = list
    .filter((x) => x.layer === 'catalog' && !x.ongoing && x.end && now - new Date(x.end) <= RESOLVED_MS)
    .sort((a, b) => new Date(b.end) - new Date(a.end))[0];
  if (ended) return {level: 'resolved', since: new Date(ended.start), end: new Date(ended.end), incident: ended};
  return {level: null};
}
