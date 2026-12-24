import React, {useEffect, useState} from 'react';
import {RECENT_MS, capitalize, fmtAge, fmtClock, fmtRel, fmtSpanTz, segments, zoneName} from './format';
import styles from './styles.module.css';
import config from '../config.json';
import {providerName, servicesForIncident} from './statusPages.mjs';

// Consecutive reference times (ISO strings) as ranges, at most three, in UTC with the local time in
// brackets: «06:00–09:00 UTC (07:00–10:00 MEZ)»
function ranges(list, intervalMin, t) {
  const ts = list.map((v) => new Date(v)).sort((a, b) => a - b);
  const out = [];
  ts.forEach((d) => {
    const last = out[out.length - 1];
    if (last && d - last[1] <= intervalMin * 60e3) last[1] = d;
    else out.push([d, d]);
  });
  const text = (tz) => out.slice(0, 3).map(([a, b]) => (+a === +b ? fmtClock(a, t, tz) : `${fmtClock(a, t, tz)}–${fmtClock(b, t, tz)}`)).join(', ')
    + (out.length > 3 ? ', …' : '');
  return out.length ? `${text('UTC')} UTC (${text(undefined)} ${zoneName(out[0][0], t)})` : '';
}

// After an incident: what was delivered late, what is incomplete, what is still missing
function describeBackfill(b, t) {
  const parts = [];
  if (b.late.length) parts.push(t.bf.late(b.unit, b.late.length, ranges(b.late, b.interval_min, t), fmtAge(b.max_delay_min, t)));
  if (b.incomplete.length) {
    const first = b.incomplete[0];
    parts.push(t.bf.incomplete(b.unit, b.incomplete.length, ranges(b.incomplete.map((x) => x.ref), b.interval_min, t), first.files, b.files_expected));
  }
  if (b.missing.length) parts.push(t.bf.missing(b.unit, b.missing.length, ranges(b.missing, b.interval_min, t)));
  if (!parts.length) parts.push(t.bf.allOnTime(b.unit));
  const text = parts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1) + '.';
}

// Period of an incident or of one of its datasets: when the data were due and there again, where known
// (data_from, data_until), else the first failed and the first good check
export const shownStart = (x) => x.data_from || x.start;
export const shownEnd = (x) => (x.end === null ? null : x.data_until || x.end);

// Name of a dataset or service (svc-*) of an incident
function partName(d, byKey, name) {
  const c = byKey[d.key] ? byKey[d.key].c : config.services.find((s) => s.key === d.key);
  return c ? name(c) : d.key;
}

// Affected services (data.geo.admin.ch, S3 at CSCS) and datasets of an incident. If they did not all end at the same time, each one says until
// when it failed or that it is still failing, the ongoing ones first: otherwise an incident kept open
// by one dataset reads as if all were still affected (17 Dec 2026: ICON-CH1-EPS, recovered after 3 h,
// listed under an incident kept open by the satellite-based climate analyses).
function affected(x, byKey, name, t) {
  const label = (d) => partName(d, byKey, name);
  const services = x.services || [];
  const parts = [...services, ...x.datasets];
  const ends = new Set(parts.map(shownEnd));
  // a part with another severity than the incident (e.g. delayed in an outage of other datasets) says so
  const differs = (d) => d.severity && d.severity !== x.severity;
  if (parts.length < 2 || (ends.size < 2 && !parts.some(differs))) return parts.map(label).join(', ');
  const day = (v) => new Date(v).toLocaleDateString('en-CA', {timeZone: 'UTC'});
  const until = (v) => fmtSpanTz(v, null, t, day(v) !== day(shownStart(x)), true);
  const ongoingFirst = (list) => [...list].sort((a, b) => (b.end === null) - (a.end === null));
  return [...ongoingFirst(services), ...ongoingFirst(x.datasets)]
    .map((d) => `${label(d)} (${differs(d) ? `${t.status[d.severity]}, ` : ''}${d.end === null ? t.ongoing : t.recovered(until(shownEnd(d)))})`)
    .join(', ');
}

// Note written by hand (incident-notes.json), in the page language; web addresses become links
function noteText(text, locale) {
  const s = text[locale] || text.en || '';
  return s.split(/(https?:\/\/[^\s)]+[^\s).,;])/).map((part, i) => (
    i % 2 ? <a key={i} href={part} target="_blank" rel="noopener noreferrer">{part.replace(/^https?:\/\//, '')}</a> : part
  ));
}

// When an incident happened, in UTC with the local time in brackets. Recent incidents (ongoing or
// ended within RECENT_MS) relative («vor 3 Stunden · 17:25–18:16 UTC (18:25–19:16 MEZ)»), older ones
// with the date. The full time is always in the tooltip.
export function IncidentWhen({x, t, now}) {
  const start = new Date(shownStart(x));
  const end = x.end ? new Date(shownEnd(x)) : null;
  const full = fmtSpanTz(start, end, t, true);
  let text = full;
  if (x.ongoing) text = `${capitalize(t.sinceFor(fmtAge((now - start) / 60e3, t)))} · ${fmtSpanTz(start, null, t, now - start >= RECENT_MS)} – ${t.ongoing}`;
  else if (end && now - end < RECENT_MS) text = `${capitalize(fmtRel(start, now, t))} · ${fmtSpanTz(start, end, t, false)}`;
  return <time className={styles.incWhen} dateTime={shownStart(x)} title={x.ongoing ? `${full} – ${t.ongoing}` : full}>{text}</time>;
}

// One incident: when, severity, affected datasets, likely layer, reasons, and what came late afterwards
export function IncidentItem({x, byKey, name, t, locale, now, target}) {
  // «no new data» is replaced by what was delivered late or is missing, once that is assessed
  const covered = (r) => r === 'no_new_data' && x.datasets.filter((d) => d.reasons.includes(r)).every((d) => d.backfill);
  const services = x.services || [];
  const reasons = [...(services.length ? ['service_down'] : []), ...new Set(x.datasets.flatMap((d) => d.reasons))].filter((r) => !covered(r));
  const noted = [...services.filter((s) => s.note), ...x.datasets.filter((d) => d.backfill || d.note)];
  // «30/32» (files of an incomplete model run) as «30 of 32 files»
  const details = [...new Set(x.datasets.flatMap((d) => d.details))]
    .map((d) => { const f = /^(\d+)\/(\d+)$/.exec(d); return f ? t.filesOf(f[1], f[2]) : d; });
  return (
    <li id={`incident-${x.id}`}
      className={[styles.incident, `incident-${x.id}` === target && styles.target].filter(Boolean).join(' ')}>
      <div className={styles.row}>
        <IncidentWhen x={x} t={t} now={now} />
        <span className={`${styles.status} ${styles[x.severity]}`}>{t.status[x.severity]}</span>
      </div>
      <p className={styles.incWhat}>
        {affected(x, byKey, name, t)}
      </p>
      <p className={styles.statLine}>{segments([
        `${t.duration} ${fmtAge(x.data_duration_min ?? x.duration_min, t)}${x.ongoing ? ` (${t.ongoing})` : ''}`,
        // only a service was down: it is named above already
        x.datasets.length > 0 && `${t.layerLabel}${t.layers[x.layer]}${x.hosts ? ` (${x.hosts.join(', ')})` : ''}`,
        reasons.length ? reasons.map((r) => t.reasons[r] || r).join(', ')
          : x.datasets.some((d) => d.backfill) ? null : t.reasons.unknown,
        ...details.slice(0, 2),
        x.manual && t.manual,
      ].filter(Boolean).join(' · '))}
        {/* catalogue or storage failed: to the operator's status page (also for past incidents) */}
        {servicesForIncident(config.services, x).map((sv) => (
          <React.Fragment key={sv.key}> <span className={styles.seg}>· <a href={sv.status_page}>{t.statusPage(providerName(sv, locale))}</a></span></React.Fragment>
        ))}</p>
      {noted.length > 0 && (
        <ul className={styles.backfill}>
          {noted.map((d) => (
            <li key={d.key}>{partName(d, byKey, name)}{t.bf.colon}
              {d.note ? noteText(d.note, locale) : describeBackfill(d.backfill, t)}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

// the incident named in the URL (#incident-<id>), scrolled into view once it is shown
export function useIncidentTarget(incidents) {
  const [target, setTarget] = useState(() => (typeof window === 'undefined' ? '' : window.location.hash.slice(1)));
  useEffect(() => {
    const onHash = () => setTarget(window.location.hash.slice(1));
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);
  const idx = (incidents || []).findIndex((x) => `incident-${x.id}` === target);
  useEffect(() => {
    if (idx < 0) return;
    const el = document.getElementById(target);
    if (el) requestAnimationFrame(() => el.scrollIntoView({block: 'center'}));
  }, [target, idx]);
  return [target, idx];
}

// Incidents of the last 30 days, built by the scheduled check from the history (incidents.json)
export default function Incidents({incidents, byKey, name, t, locale, now}) {
  const [all, setAll] = useState(false);
  const [target, idx] = useIncidentTarget(incidents);
  const SHOW = 5;
  if (!incidents) return null;
  const list = all || idx >= SHOW ? incidents : incidents.slice(0, SHOW);
  return (
    <div className={styles.section} id="incidents">
      <p className={styles.h2}>{t.incidentsTitle}</p>
      <p className={`${styles.small} ${styles.sub2}`}>{t.incidentsSub} {t.timesNote}</p>
      {!incidents.length && <p className={styles.small}>{t.noIncidents}</p>}
      <ol className={styles.incidents}>
        {list.map((x) => <IncidentItem key={x.id} x={x} byKey={byKey} name={name} t={t} locale={locale} now={now} target={target} />)}
      </ol>
      <p className={styles.incFooter}>
        {!all && incidents.length > list.length && (
          <button type="button" className={styles.more} onClick={() => setAll(true)}>{t.showAll(incidents.length)}</button>
        )}
        <a className={styles.historyLink} href={`incidents/?lang=${locale}`}>{t.historyLink}</a>
      </p>
    </div>
  );
}
