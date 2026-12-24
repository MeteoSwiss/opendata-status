import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import config from '../config.json';
import strings from './strings';
import styles from './styles.module.css';
import {currentStatus} from './rules.mjs';
import {fetchJson, measureWithDeadline, probeApi} from './stac.mjs';
import {apiState, probeFinding} from './apiStatus.mjs';
import {providerName, serviceForHost} from './statusPages.mjs';
import ApiBanner from './ApiBanner';
import {Explain, fmtAge, fmtAgeShort, fmtClock, fmtTime, segments} from './format';
import Strip, {DayStrip} from './Strip';
import Incidents from './Incidents';

/**
 * OgdMonitor
 *
 * Shows how up to date the MeteoSwiss OGD collections are on the FSDI STAC API.
 *   - Current status: queried live from the browser on load and every `refreshMinutes`.
 *   - History (72 h strips, 30-day average): deployed with the page (data/); .github/workflows/status.yml
 *     runs the check every 15 minutes and keeps the history on the branch `monitor-data`.
 * Intervals and thresholds come from config.json (shared with the workflow).
 *
 * Usage:
 *   <OgdMonitor locale="de" />
 */

// History is deployed together with the page (folder data/, see .github/workflows/status.yml)
const DEFAULT_DATA_URL = './data';
const DOCS = 'https://opendatadocs.meteoswiss.ch';
// Link to the documentation page in the same language (English has no prefix)
const docUrl = (doc, locale) => `${DOCS}${locale === 'en' ? '' : '/' + locale}${doc}`;
// The page rates at the current time, which advances every TICK_MS even when no query returns.
const TICK_MS = 30e3;
// The latest scheduled check counts for this long (it runs every 15 minutes; GitHub may delay scheduled runs); also the limit after
// which the page says that the scheduled check has stopped.
const CHECK_MAX_MS = 60 * 60e3;
// back on the page after this long (sleep, tab in the background): treat it as waking up
const WAKE_AFTER_MS = 2 * 60e3;
// and give the network this long to reconnect before querying
const WAKE_DELAY_MS = 3e3;
// The single checks are shown for the last 72 hours only; history_items.json holds 35 days (tens of
// thousands of rows). Older rows are dropped on load: processing them on every update froze the page.
const ITEMS_MAX_MS = 73 * 3600e3;
const KNOWN = ['ok', 'warn', 'bad'];
// time span of the overview: 72 hours (one bar per hour) or 30 / 90 days (one bar per day, UTC)
const VIEWS = {'72h': 0, '30d': 30, '90d': 90};
function initialView() {
  if (typeof window === 'undefined') return '72h';
  const v = new URLSearchParams(window.location.search).get('view');
  return v in VIEWS ? v : '72h';
}
const GROUPS = ['A', 'B', 'C', 'D', 'E'];

// Group to open for a deep link: #group-D or #monitor-<item key>
function groupFromHash() {
  if (typeof window === 'undefined') return [];
  const h = decodeURIComponent(window.location.hash.slice(1));
  if (h.startsWith('group-')) return [h.slice(6)];
  const item = config.items.find((c) => `monitor-${c.key}` === h);
  return item ? [item.group] : [];
}

// Availability in percent with two decimals, rounded down (100 % only without any downtime)
function fmtPct2(v, t) {
  const n = (Math.floor(v * 100) / 100).toLocaleString(t.intl, {minimumFractionDigits: 2, maximumFractionDigits: 2});
  return t.intl === 'en-GB' ? `${n}%` : `${n}\u00a0%`;
}

// Start of the measured period when it is shorter than the nominal period (e.g. after the history
// was reset), so that the page does not claim 30 days; null when the whole period is covered
function availSince(a, now) {
  if (!a || !a.since) return null;
  const since = new Date(a.since);
  return now - since < (a.days - 0.5) * 86400e3 ? since : null;
}

// Period for the title of an availability table: «since …» only if no row covers the whole period
// (then the earliest start), else null («last 30 days»). Rows that start later than the title says
// name their own start (sinceNote).
function tableSince(avails, now) {
  const starts = avails.map((a) => availSince(a, now));
  return starts.length && starts.every(Boolean) ? new Date(Math.min(...starts)) : null;
}

function sinceNote(a, title, now, t) {
  const own = availSince(a, now);
  // checks of one run differ by seconds, a dataset added later by hours or days
  if (!own || (title && own - title < 3600e3)) return null;
  return <span className={styles.since}> ({t.inc.since(fmtSince(own, t, true))})</span>;
}

// availability figures marked provisional until config availability_provisional_until (a day in
// Europe/Zurich, e.g. after a gap in the history); null once that day has begun
function provisionalUntil(now) {
  const v = config.availability_provisional_until;
  if (!v) return null;
  const until = new Date(`${v}T00:00:00+01:00`);
  return now < until ? until : null;
}

function fmtSince(d, t, short = false) {
  return d.toLocaleDateString(t.intl, short
    ? {timeZone: 'Europe/Zurich', day: 'numeric', month: 'short'}
    : {timeZone: 'Europe/Zurich', day: 'numeric', month: 'long', year: 'numeric'});
}

// Availability of each dataset over 30 days: share of time up to date and downloadable,
// downtime and incidents, against its target (computed in scripts/ogd_monitor.py)
function Availability({rows, name, locale, now, t}) {
  if (!rows.length) return null;
  const since = tableSince(rows.map((r) => r.avail), now);
  // targets follow in Q1 2027 (config availability_target_pct); until then no column and no colours
  const withTarget = rows.some((r) => r.avail.target_pct !== undefined);
  const cls = (a) => (a.target_pct === undefined ? '' : a.meets_target ? styles.vOk : a.available_pct >= a.target_pct - 2 ? styles.vWarn : styles.vBad);
  const base = withTarget ? t.availCols : t.availCols.slice(0, -1);
  // the calendar year (availability_year) is in status.json and the API, not shown as a column
  const cols = base;
  const pct = (v) => fmtPct2(v, t);
  return (
    <div className={styles.section} id="availability">
      <p className={styles.h2}>{t.availTitle(since && fmtSince(since, t))}</p>
      <Explain className={`${styles.small} ${styles.sub2}`} t={t}>{t.availSub}</Explain>
      {provisionalUntil(now) && <p className={styles.notice} role="note">{t.availProvisional(fmtSince(provisionalUntil(now), t))}</p>}
      <div className={styles.tableWrap}>
        <table className={styles.availTable}>
          <thead>
            <tr>{cols.map((h, i) => <th key={i} className={[i && styles.num, (i === 2 || i === 4) && styles.optional].filter(Boolean).join(' ') || undefined}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map(({c, avail: a}) => (
              <tr key={c.key}>
                <td className={c.sub ? styles.availSub : undefined}>{c.doc ? <a href={docUrl(c.doc, locale)}>{name(c)}</a> : name(c)}{sinceNote(a, since, now, t)}</td>
                <td className={`${styles.num} ${cls(a)}`}>{pct(a.available_pct)}</td>
                <td className={`${styles.num} ${styles.optional}`}>{pct(a.available_incl_delayed_pct)}</td>
                <td className={styles.num}>{fmtAge(a.downtime_min, t)}</td>
                <td className={`${styles.num} ${styles.optional}`}>{fmtAge(a.delayed_min, t)}</td>
                <td className={styles.num}>{a.incidents}</td>
                {withTarget && <td className={styles.num}>{a.target_pct === undefined ? '–' : pct(a.target_pct)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// Availability of the services themselves (catalogue, S3 at CSCS), separate from the data availability:
// are the access paths operational? Computed in scripts/ogd_monitor.py (check_services)
function ServiceAvailability({services, now, t, locale}) {
  // status page and provider from the current config (services.json may come from an older check)
  const cfg = Object.fromEntries((config.services || []).map((c) => [c.key, c]));
  const list = (services || []).filter((s) => s.availability || s.status)
    .map((s) => ({...s, status_page: (cfg[s.key] || {}).status_page, provider: (cfg[s.key] || {}).provider}));
  if (!list.length) return null;
  const since = tableSince(list.map((s) => s.availability).filter(Boolean), now);
  const cols = t.svcCols;
  const svcName = (s) => (s.name && (s.name[locale] || s.name.en)) || s.key;
  return (
    <div className={styles.section} id="service-availability">
      <p className={styles.h2}>{t.svcTitle(since && fmtSince(since, t))}</p>
      <Explain className={`${styles.small} ${styles.sub2}`} t={t}>{t.svcSub}</Explain>
      <div className={styles.tableWrap}>
        <table role="table" className={`${styles.availTable} ${styles.svcTable}`}>
          <thead role="rowgroup">
            <tr role="row">{cols.map((h, i) => <th key={i} role="columnheader" className={i > 1 ? styles.num : undefined}>{h}</th>)}</tr>
          </thead>
          <tbody role="rowgroup">
            {list.map((s) => {
              const a = s.availability;
              return (
                <tr key={s.key} role="row" title={s.detail || s.downloads || undefined}>
                  <td role="cell">{svcName(s)}{sinceNote(a, since, now, t)}</td>
                  <td role="cell">
                    <span className={`${styles.status} ${styles[s.status] || ''}`}>{t.svcNow(t.svcStatus[s.status] || s.status, s.status === 'ok' ? s.response_ms : null)}</span>
                    {/* the operator's own status page; stressed while the service is down */}
                    {s.status_page && <> · <a href={s.status_page} className={s.status === 'bad' ? styles.statusPageAlert : undefined}>{t.statusPage(providerName(s, locale))}</a></>}
                  </td>
                  <td role="cell" className={styles.num} data-label={cols[2]}>{a ? fmtPct2(a.available_pct, t) : '–'}</td>
                  <td role="cell" className={styles.num} data-label={cols[3]}>{a ? fmtAge(a.downtime_min, t) : '–'}</td>
                  <td role="cell" className={styles.num} data-label={cols[4]}>{a ? a.incidents : '–'}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// pause months (1–12) as a range «Dez.–Feb.», or a list where they are not consecutive
function fmtMonths(months, t) {
  const m = (n) => new Date(Date.UTC(2000, n - 1, 1)).toLocaleDateString(t.intl, {month: 'short', timeZone: 'UTC'});
  const list = [...months];
  // consecutive across the year end (e.g. 12, 1, 2): start where the previous month is missing
  const start = list.find((n) => !list.includes(n === 1 ? 12 : n - 1));
  if (start === undefined) return '';
  const seq = [start];
  while (seq.length < list.length && list.includes(seq[seq.length - 1] % 12 + 1)) seq.push(seq[seq.length - 1] % 12 + 1);
  if (seq.length === list.length) return list.length === 1 ? m(start) : `${m(seq[0])}–${m(seq[seq.length - 1])}`;
  return list.map(m).join(', ');
}

export default function OgdMonitor({locale = 'en', dataUrl = DEFAULT_DATA_URL, refreshMinutes = 5}) {
  const t = strings(locale);
  const name = (c) => c.name[locale] || c.name.en;

  // live query per dataset: {m, measuredAt (start of the last successful query), failedAt}
  const [live, setLive] = useState({});
  const [history, setHistory] = useState(null); // {summary, items, latest, incidents, error, loadedAt}
  const [now, setNow] = useState(() => new Date());
  const liveMaxMs = 2 * refreshMinutes * 60e3; // a live result counts for two refresh intervals
  const [openGroups, setOpenGroups] = useState(() => new Set(groupFromHash()));
  const [view, setView] = useState(initialView);
  const days = VIEWS[view];
  const chooseView = (v) => {
    const u = new URL(window.location.href);
    if (v === '72h') u.searchParams.delete('view'); else u.searchParams.set('view', v);
    window.history.replaceState(null, '', u);
    setView(v);
  };
  const toggleGroup = (g) => setOpenGroups((prev) => {
    const next = new Set(prev);
    if (next.has(g)) next.delete(g); else next.add(g);
    return next;
  });
  useEffect(() => {
    const onHash = () => setOpenGroups((prev) => new Set([...prev, ...groupFromHash()]));
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // Each dataset is queried on its own and updates the page as soon as it returns; a dataset whose
  // query is still running is skipped, so that stalled queries do not pile up.
  const running = useRef(new Set());
  const loadLive = useCallback(() => {
    config.items.forEach(async (c) => {
      if (running.current.has(c.key)) return;
      running.current.add(c.key);
      const started = new Date();
      try {
        const m = await measureWithDeadline(config.stac_api, c);
        setLive((prev) => ({...prev, [c.key]: {...prev[c.key], m, measuredAt: started}}));
      } catch {
        setLive((prev) => ({...prev, [c.key]: {...prev[c.key], failedAt: new Date()}}));
      } finally {
        running.current.delete(c.key);
        setNow(new Date());
      }
    });
  }, []);

  // direct check of the STAC API for the banner; firstFailedAt: start of the current run of failed probes
  const [probe, setProbe] = useState(null);
  // network of the device (navigator.onLine) and the last return to the page after a longer absence
  const [offline, setOffline] = useState(() => typeof navigator !== 'undefined' && navigator.onLine === false);
  const [wokeAt, setWokeAt] = useState(null);
  const probeRunning = useRef(false);
  const loadProbe = useCallback(async () => {
    if (probeRunning.current) return;
    probeRunning.current = true;
    try {
      const r = await probeApi(config.stac_api);
      // streak: probes in a row with a finding; the banner needs two (apiStatus.mjs, CONFIRM_PROBES)
      setProbe((prev) => ({...r, firstFailedAt: r.ok ? null : (prev && !prev.ok && prev.firstFailedAt) || r.at,
        streak: probeFinding(r) ? ((prev && probeFinding(prev) && prev.streak) || 0) + 1 : 0}));
    } finally {
      probeRunning.current = false;
      setNow(new Date());
    }
  }, []);

  const historyRunning = useRef(false);
  const loadHistory = useCallback(async () => {
    if (historyRunning.current) return;
    historyRunning.current = true;
    try {
      const [summary, items, latest, incidentsDoc, servicesDoc, daily, incHistDoc] = await Promise.all([
        fetchJson(`${dataUrl}/history.json`),
        fetchJson(`${dataUrl}/history_items.json`),
        // latest scheduled check: download test, and fallback when the live query fails
        fetchJson(`${dataUrl}/status.json`).catch(() => []),
        fetchJson(`${dataUrl}/incidents.json`).catch(() => null),
        // service availability (catalogue, S3 at CSCS); missing before the first service check
        fetchJson(`${dataUrl}/services.json`).catch(() => null),
        // day view (30 / 90 days) and all incidents since monitoring started; missing in older deployments
        fetchJson(`${dataUrl}/daily.json`).catch(() => null),
        fetchJson(`${dataUrl}/incidents_history.json`).catch(() => null),
      ]);
      const itemsFrom = Date.now() - ITEMS_MAX_MS;
      setHistory({summary, items: items.filter((p) => +new Date(p.checked) >= itemsFrom), latest, incidents: incidentsDoc ? incidentsDoc.incidents : null,
        services: servicesDoc ? servicesDoc.services : null, daily,
        incidentsAll: incHistDoc ? incHistDoc.incidents : null, loadedAt: new Date()});
    } catch {
      // keep what was loaded before; its age shows in the notice about the scheduled check
      setHistory((prev) => (prev ? {...prev, error: true} : {error: true, summary: [], items: [], latest: []}));
    } finally {
      historyRunning.current = false;
    }
  }, [dataUrl]);

  useEffect(() => {
    const refresh = () => { setNow(new Date()); loadLive(); loadHistory(); loadProbe(); };
    refresh();
    const tick = setInterval(() => setNow(new Date()), TICK_MS);
    const poll = setInterval(refresh, refreshMinutes * 60e3);
    // timers are throttled in background tabs and stop while the computer sleeps:
    // when the page becomes visible again, rate at the current time and query soon. After a longer
    // absence the network may still be reconnecting: wait a moment, start a new probe streak, and let
    // failures of the first minute not count (wokeAt, apiStatus.mjs WAKE_GRACE_MS)
    let hiddenAt = null;
    let wakeTimer = null;
    const onVisible = () => {
      if (document.visibilityState !== 'visible') { hiddenAt = Date.now(); return; }
      const away = hiddenAt ? Date.now() - hiddenAt : 0;
      hiddenAt = null;
      if (away < WAKE_AFTER_MS) { refresh(); return; }
      setWokeAt(new Date());
      setProbe((prev) => (prev ? {...prev, streak: 0} : prev));
      clearTimeout(wakeTimer);
      wakeTimer = setTimeout(refresh, WAKE_DELAY_MS);
    };
    const onOnline = () => { setOffline(false); setWokeAt(new Date()); refresh(); };
    const onOffline = () => setOffline(true);
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      clearInterval(tick); clearInterval(poll); clearTimeout(wakeTimer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, [loadLive, loadHistory, loadProbe, refreshMinutes]);

  const rows = useMemo(() => {
    const latestByKey = Object.fromEntries(((history && history.latest) || []).map((x) => [x.key, x]));
    return config.items.map((c) => {
      const latest = latestByKey[c.key];
      const res = currentStatus(c, now, live[c.key], latest, {liveMaxMs, checkMaxMs: CHECK_MAX_MS});
      let cls = res.cls;
      // The browser only reads the catalog; whether the newest file can actually be downloaded is
      // tested by the scheduled check (every 15 min). A failed test from the last hour makes the
      // dataset down, even if the catalog looks fresh.
      const access = latest && latest.access;
      const recent = latest && now - new Date(latest.checked) < CHECK_MAX_MS;
      const noAccess = access && !access.ok && recent && ['ok', 'warn'].includes(cls) ? {...access, checked: new Date(latest.checked)} : null;
      if (noAccess) cls = 'bad';
      // forecast models: the scheduled check also counts the files of the newest model run; gaps
      // found in the last hour make an up-to-date dataset delayed
      const runGaps = c.run_check && latest && recent && latest.run_complete === false && latest.run_ref
        ? {ref: new Date(latest.run_ref), files: latest.run_files, expected: latest.run_files_expected, checked: new Date(latest.checked)} : null;
      if (runGaps && cls === 'ok') cls = 'warn';
      // availability over 30 days (or since the history starts), computed by the scheduled check
      const avail = latest && latest.availability;
      return {c, m: res.m, value: res.value, stalled: res.stalled, cls, noAccess, runGaps, source: res.source, at: res.at, avail};
    });
  }, [now, live, history, liveMaxMs]);

  // deep link: once the data are there, scroll to the opened group or dataset
  const scrolled = useRef(false);
  useEffect(() => {
    if (scrolled.current || !window.location.hash || rows.every((r) => r.cls === 'checking')) return;
    scrolled.current = true;
    const el = document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
    if (el) requestAnimationFrame(() => el.scrollIntoView());
  }, [rows]);

  const monitored = rows.filter((r) => r.cls !== 'static' && r.cls !== 'pause');
  const realtime = monitored.filter((r) => r.c.realtime);
  const nOk = (a) => a.filter((r) => r.cls === 'ok').length;
  // status of several datasets: green only when every one has a current status and is up to date;
  // grey when there is no current status (still querying, failed or expired)
  const overall = (list) => {
    const known = list.filter((r) => KNOWN.includes(r.cls));
    if (!known.length) return list.some((r) => r.cls === 'checking') ? 'checking' : 'unknown';
    const ok = nOk(known);
    if (ok < known.length) return ok === 0 ? 'bad' : 'warn';
    return known.length === list.length ? 'ok' : 'unknown';
  };
  const rtOk = nOk(realtime);
  const knownMon = monitored.filter((r) => KNOWN.includes(r.cls));
  const rtCls = overall(realtime);
  const allCls = overall(monitored);
  // headline dot: a known problem comes first (real-time datasets as they are, others as delayed),
  // then green only if everything is current and up to date, else grey
  const problem = (cls) => cls === 'warn' || cls === 'bad';
  const dotCls = problem(rtCls) ? rtCls : problem(allCls) ? 'warn'
    : rtCls === 'ok' && allCls === 'ok' ? 'ok' : [rtCls, allCls].includes('checking') ? 'checking' : 'unknown';
  // where the shown status comes from, and how old it is (oldest measurement per source)
  const oldest = (source) => {
    const ats = monitored.filter((r) => r.source === source).map((r) => +r.at);
    return ats.length ? new Date(Math.min(...ats)) : null;
  };
  const liveAt = oldest('live');
  const checkAt = oldest('check');
  const asOf = [liveAt && t.liveAt(fmtTime(liveAt, t, true)), checkAt && t.checkAt(fmtTime(checkAt, t, true))]
    .filter(Boolean).join(' · ') || t.noCurrent;

  const hist = history || {summary: [], items: []};
  const incidents = (history && history.incidents) || [];
  // day view: incidents since monitoring started (falls back to the last 30 days)
  const incidentsAll = (history && history.incidentsAll) || incidents;
  // an incident of the last 30 days is in the list on this page, older ones on the incident history page
  const listed = new Set(incidents.map((x) => x.id));
  const incidentHref = (x) => (listed.has(x.id) ? `#incident-${x.id}` : `incidents/?lang=${locale}#incident-${x.id}`);
  const api = apiState({probe, live, incidents, now, liveMaxMs, offline, wokeAt});
  const byKey = Object.fromEntries(rows.map((r) => [r.c.key, r]));
  const keyName = (k) => (byKey[k] ? name(byKey[k].c) : k);
  const allChecks = [...hist.summary.map((h) => +new Date(h.checked))];
  const firstEver = allChecks.length ? new Date(Math.min(...allChecks)) : now;
  // the scheduled check runs every 15 minutes: say so when it has stopped (e.g. workflow disabled)
  const lastCheck = allChecks.length ? new Date(Math.max(...allChecks)) : null;
  const checkOverdue = history && lastCheck && now - lastCheck > CHECK_MAX_MS;

  // short text of what was measured: latency or age of the newest data
  const describe = (r) => {
    if (r.noAccess) return t.notDownloadable(r.noAccess.host, r.noAccess.error || `HTTP ${r.noAccess.http_status}`);
    if (r.c.metric === 'latency') return r.stalled ? `${t.noNewData}, ${t.latShort(fmtAge(r.value, t))}` : t.latShort(fmtAge(r.value, t));
    return t.valAge(fmtAge(r.value, t, true));
  };

  const late = monitored.filter((r) => r.cls !== 'ok' && r.cls !== 'checking');
  const out = late.filter((r) => r.cls === 'bad');
  const delayed = late.filter((r) => r.cls === 'warn');
  const unknown = late.filter((r) => r.cls === 'unknown' || r.cls === 'stale');
  const unreachable = out.filter((r) => r.noAccess);
  const stale = out.filter((r) => !r.noAccess);
  const anyChecking = monitored.some((r) => r.cls === 'checking');
  const title = !late.length ? (anyChecking ? t.loading : t.allOk)
    : unknown.length === monitored.length ? t.noCurrent : [
    stale.length && t.noNew + stale.map((r) => `${name(r.c)} (${describe(r)})`).join(', '),
    unreachable.length && t.notDownloadableList + unreachable.map((r) => `${name(r.c)} (${r.noAccess.host})`).join(', '),
    delayed.length && t.delayedList + delayed.map((r) => name(r.c)).join(', '),
    unknown.length && t.unknownList + unknown.map((r) => name(r.c)).join(', '),
  ].filter(Boolean).join(' · ');

  const statusText = (cls) => t.status[cls];

  const itemChecks = (r) => {
    const pts = hist.items.filter((p) => p.key === r.c.key).map((p) => {
      const cls = p.status;
      // unknown: the monitor itself failed, there is no measured value
      const v = cls === 'unknown' ? '' : ` · ${r.c.metric === 'latency' ? t.latShort(fmtAge(p.value_min, t)) : t.newest(fmtAge(p.value_min, t))}`;
      const why = p.reason ? ` · ${t.reasons[p.reason] || p.reason}${p.detail ? ` (${p.detail})` : ''}` : '';
      return {t: new Date(p.checked), cls, text: `${t.status[cls] || cls}${v}${why}`};
    });
    // the live query as the newest point (results of the scheduled check are in the history already)
    if (r.source === 'live') pts.push({t: r.at, cls: r.cls, text: `${t.status[r.cls]} · ${describe(r)} (${t.live} ${fmtClock(r.at, t)})`});
    return pts;
  };

  // one compact entry per dataset: title, key figure and status on one line, slim strip, details below
  // short: for phones, so that the title keeps its width («vor 3 Std.» for «publiziert vor 3 Std. 23 Min.»)
  const keyFigure = (r, short = false) => {
    if (r.c.monitoring_pending || r.value === null || r.value === undefined) return '–';
    if (r.c.metric === 'latency') return t.valLat(fmtAge(r.value, t));
    return short ? t.valAgeShort(fmtAgeShort(r.value, t)) : t.valAge(fmtAge(r.value, t, true));
  };
  const renderItem = (r) => (
      <div key={r.c.key} id={`monitor-${r.c.key}`}
        className={[styles.service, r.c.sub && styles.sub, !['ok', 'pause'].includes(r.cls) && styles.attention].filter(Boolean).join(' ')}>
        <div className={styles.row}>
          <div className={styles.name}>
            {r.c.doc ? <a href={docUrl(r.c.doc, locale)}>{name(r.c)}</a> : name(r.c)}
            {r.c.realtime && <span className={styles.tag}>{t.realtimeTag}</span>}
          </div>
          <div className={styles.keyval}>
            <span className={`${styles.figure} ${styles.wideOnly}`}>{keyFigure(r)}</span>
            <span className={`${styles.figure} ${styles.phoneOnly}`}>{keyFigure(r, true)}</span>
            {r.cls === 'ok'
              ? <span className={`${styles.status} ${styles.ok} ${styles.dotOnly}`} title={statusText('ok')}><span className={styles.srOnly}>{statusText('ok')}</span></span>
              : <span className={`${styles.status} ${styles[r.cls]}`}>{statusText(r.cls)}</span>}
          </div>
        </div>
        {r.c.monitoring_pending
          ? <p className={styles.pending}>{t.pending}</p>
          : days
            ? <DayStrip daily={hist.daily} keys={[r.c.key]} days={days} end={now} t={t} incidents={incidentsAll}
                name={keyName} incidentHref={incidentHref} />
            : <Strip checks={itemChecks(r)} end={now} firstEver={firstEver} t={t} incidentHref={incidentHref}
                incidents={incidents.filter((x) => x.datasets.some((d) => d.key === r.c.key))} />}
        <p className={styles.statLine}>{segments(r.c.collection.replace('ch.meteoschweiz.', '')
          + (r.avail && r.c.show_availability ? ` · ${t.availSeg(fmtPct2(r.avail.available_pct, t), availSince(r.avail, now) && fmtSince(availSince(r.avail, now), t, true))}${provisionalUntil(now) ? ` (${t.availSegProvisional})` : ''}` : '') + ' · ' + (r.c.metric === 'latency'
          ? t.metaLat(fmtAge(r.c.ok_max_min, t), fmtTime(r.m.ref, t))
            + (r.m.run ? ` · ${r.m.run.complete ? t.allParams(r.m.run.expected) : t.someParams(r.m.run.files, r.m.run.expected)}` : '')
            + (r.stalled ? ` · ${t.noNewData}` : '')
            + (r.m.stations ? ` · ${t.stations(r.m.stations.ok, r.m.stations.total)}${r.m.stations.stale.length ? ` · ${t.staleList}${r.m.stations.stale.join(', ')}` : ''}` : '')
          // while paused no target: «published 36 days ago» next to «target ≤ 35 days» would read as delayed
          : (r.cls === 'pause' ? t.metaAgePaused(t.interval[r.c.interval]) : t.metaAge(fmtAge(r.c.ok_max_min, t), t.interval[r.c.interval]))
            // the absolute time only where «published … ago» is long ago
            + (r.value >= 1440 && r.m.updated ? ` · ${t.lastPub(fmtTime(r.m.updated, t))}` : '')
            + (r.m.modelRun ? ` · ${t.modelRun(fmtTime(r.m.modelRun, t))}` : '')
            + (r.runGaps ? ` · ${t.runGaps(fmtClock(r.runGaps.ref, t), r.runGaps.files, r.runGaps.expected)} (${t.check} ${fmtClock(r.runGaps.checked, t)})` : ''))
          + (r.noAccess ? ` · ${t.notDownloadable(r.noAccess.host, r.noAccess.error || `HTTP ${r.noAccess.http_status}`)} (${t.check} ${fmtClock(r.noAccess.checked, t)})` : '')
          + (r.c.season ? ` · ${t.pauseInfo(fmtMonths(r.c.season.pause_months, t))}` : '')
          // the source per dataset only where it differs from the headline (some live, this one not)
          + (r.source === 'check' && liveAt ? ` · ${t.fromCheck(fmtClock(r.at, t))}` : '')
          + (r.cls === 'stale' && r.at ? ` · ${t.lastStatus(fmtTime(r.at, t))}` : ''))}
          {/* not downloadable: link to the status page of the service behind the host */}
          {r.noAccess && serviceForHost(config.services, r.noAccess.host) && (() => {
            const sv = serviceForHost(config.services, r.noAccess.host);
            return <> <span className={styles.seg}>· <a href={sv.status_page}>{t.statusPage(providerName(sv, locale))}</a></span></>;
          })()}</p>
      </div>
  );

  // group strip: per check, green if all datasets of the group were up to date, red if none, else orange
  const groupChecks = (list) => {
    const byKey = new Map(list.map((r) => [r.c.key, r]));
    const byTime = new Map();
    for (const p of hist.items) {
      if (!byKey.has(p.key) || p.status === 'pause' || p.status === 'unknown') continue;
      if (!byTime.has(p.checked)) byTime.set(p.checked, []);
      byTime.get(p.checked).push(p);
    }
    const summarize = (n, okN, off, when) => ({
      cls: okN === n ? 'ok' : okN === 0 ? 'bad' : 'warn',
      text: `${t.ofCurrent(okN, n)} (${when})${off.length ? ` · ${off.join(', ')}` : ''}`,
    });
    const pts = [...byTime].map(([checked, ps]) => ({
      t: new Date(checked),
      ...summarize(ps.length, ps.filter((p) => p.status === 'ok').length,
        ps.filter((p) => p.status !== 'ok').map((p) => `${name(byKey.get(p.key).c)}: ${t.status[p.status] || p.status}`),
        `${t.check} ${fmtClock(checked, t)}`),
    }));
    // the live query as the newest point, only when every dataset of the group has a current live result
    const rated = list.filter((r) => r.cls !== 'pause');
    if (rated.length && rated.every((r) => r.source === 'live' && KNOWN.includes(r.cls))) {
      const at = new Date(Math.min(...rated.map((r) => +r.at)));
      pts.push({
        t: at,
        ...summarize(rated.length, nOk(rated),
          rated.filter((r) => r.cls !== 'ok').map((r) => `${name(r.c)}: ${t.status[r.cls]}`),
          `${t.live} ${fmtClock(at, t)}`),
      });
    }
    return pts;
  };

  return (
    <div className={styles.monitor}>
      <ApiBanner state={api} t={t} lastCheck={lastCheck} now={now} />
      <div className={styles.headline}>
        <span className={`${styles.bigdot} ${styles[dotCls]}`} aria-hidden="true" />
        <div>
          <p className={styles.hlTitle}>{title}</p>
          {/* without any current status, say why instead of «0 of 6» */}
          {knownMon.length
            ? <p className={styles.muted}>{t.lead(rtOk, realtime.length, asOf)}</p>
            : !anyChecking && <p className={styles.muted}>{t.noCurrentLead}</p>}
        </div>
      </div>

      <div className={styles.section}>
        <div className={styles.overviewHead}>
          <p className={styles.h2}>{t.overview}</p>
          <div className={styles.views} role="group" aria-label={t.viewLabel}>
            {Object.keys(VIEWS).map((v) => (
              <button key={v} type="button" className={styles.viewBtn} aria-pressed={view === v} onClick={() => chooseView(v)}>{t.views[v]}</button>
            ))}
          </div>
        </div>
        <p className={`${styles.small} ${styles.sub2}`}>{days ? t.overviewSubDays(days) : t.overviewSub}</p>
        <div className={`${styles.legend} ${styles.legendTop}`}>
          {['ok', 'warn', 'bad', 'pause', 'empty', 'pre'].map((k) => (
            <span key={k}><i className={`${styles.swatch} ${styles[k]}`} />{t.legend[k]}</span>
          ))}
        </div>
        <Explain className={`${styles.small} ${styles.greenMeans}`} t={t}>{t.greenMeans}</Explain>
        {history && history.error && !lastCheck && <p className={styles.notice}>{t.historyMissing(Boolean(liveAt))}</p>}
        {checkOverdue && <p className={styles.notice} role="status">{t.checkOverdue(fmtTime(lastCheck, t, true))}</p>}
        {days > 0 && provisionalUntil(now) && <p className={styles.notice} role="note">{t.daysProvisional(fmtSince(provisionalUntil(now), t))}</p>}
        {days > 0 && history && !history.daily && !history.error && <p className={styles.notice}>{t.daysMissing}</p>}
        <div className={styles.bars}>
          {GROUPS.map((g) => {
            // order as in config.json (= order of the documentation)
            const list = rows.filter((r) => r.c.group === g && r.cls !== 'static');
            if (!list.length) {
              return (
                <div key={g} className={styles.bar} id={`group-${g}`}>
                  <div className={styles.barTitle}>
                    <span className={`${styles.barName} ${styles.muted}`}>{t.groups[g]}</span>
                    <small>{t.noneYet}</small>
                  </div>
                </div>
              );
            }
            const rated = list.filter((r) => r.cls !== 'pause');
            const ok = nOk(rated);
            const cls = overall(rated);
            const open = openGroups.has(g);
            return (
              <div key={g} className={styles.bar} id={`group-${g}`}>
                <div className={styles.row}>
                  <button type="button" className={styles.toggle} aria-expanded={open} aria-controls={`group-${g}-list`} onClick={() => toggleGroup(g)}>
                    <span className={styles.chev} aria-hidden="true" />
                    <span className={styles.barTitle}>
                      <span className={styles.barName}>{t.groups[g]}</span>
                      <small>{t.nSets(list.length)}</small>
                    </span>
                  </button>
                  <span className={`${styles.status} ${styles[cls]}`}>
                    {cls === 'ok' ? t.allCurrent
                      : !rated.some((r) => KNOWN.includes(r.cls)) ? t.status[cls === 'checking' ? 'checking' : 'stale']
                        : t.ofCurrent(ok, rated.length)}
                  </span>
                </div>
                {days
                  ? <DayStrip daily={hist.daily} keys={list.map((r) => r.c.key)} days={days} end={now} t={t}
                      incidents={incidentsAll} name={keyName} incidentHref={incidentHref} />
                  : <Strip checks={groupChecks(list)} end={now} firstEver={firstEver} t={t} incidentHref={incidentHref}
                      incidents={incidents.filter((x) => x.datasets.some((d) => list.some((r) => r.c.key === d.key)))} />}
                {t.groupNote && t.groupNote[g] && (
                  <p className={styles.groupNote}>
                    {t.groupNote[g].pre}<a href={t.groupNote[g].url}>{t.groupNote[g].link}</a>{t.groupNote[g].post}
                  </p>
                )}
                <div id={`group-${g}-list`} className={styles.groupList} hidden={!open}>
                  {/* closed groups are not rendered: their strips would be computed on every update */}
                  {open && list.map(renderItem)}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <Incidents incidents={history && history.incidents} byKey={byKey} name={name} t={t} locale={locale} now={now} />

      <Availability rows={rows.filter((r) => r.avail && r.c.show_availability)} name={name} locale={locale} now={now} t={t} />

      <ServiceAvailability services={history && history.services} now={now} t={t} locale={locale} />

      <details className={styles.details}>
        <summary>{t.staticTitle}</summary>
        <div className={styles.detailBody}>
          <p className={styles.muted}>{t.staticSub}</p>
          <div className={styles.tableWrap}>
            <table>
              <thead><tr><th>{t.dataset}</th><th>{t.lastChange}</th></tr></thead>
              <tbody>
                {rows.filter((r) => r.cls === 'static').map((r) => (
                  <tr key={r.c.key}><td>{r.c.doc ? <a href={docUrl(r.c.doc, locale)}>{name(r.c)}</a> : name(r.c)}</td><td>{fmtTime(r.m.updated, t, true)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </details>

      <details className={styles.details}>
        <summary>{t.howTitle}</summary>
        <div className={styles.detailBody}>
          {t.how.map((p, i) => <p key={i}>{p}</p>)}
        </div>
      </details>
    </div>
  );
}
