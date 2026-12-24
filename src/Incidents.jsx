import React, {useEffect, useState} from 'react';
import {RECENT_MS, capitalize, fmtAge, fmtClock, fmtRel, fmtSpan, fmtSpanTz, zoneName} from './format';
import styles from './styles.module.css';
import config from '../config.json';
import {incidentSummary, incidentTitle, shownMinutes} from './incidentText.mjs';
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
function partName(key, byKey, name) {
  const c = byKey[key] ? byKey[key].c : config.services.find((s) => s.key === key);
  return c ? name(c) : key;
}

// Note written by hand (incident-notes.json), in the page language; web addresses become links
function noteText(text, locale) {
  const s = text[locale] || text.en || '';
  return s.split(/(https?:\/\/[^\s)]+[^\s).,;])/).map((part, i) => (
    i % 2 ? <a key={i} href={part} target="_blank" rel="noopener noreferrer">{part.replace(/^https?:\/\//, '')}</a> : part
  ));
}

// When an incident happened, in local time; ongoing and recent ones (ended within RECENT_MS) also
// relative («vor 3 Stunden · 18:25–19:16»). UTC is in the tooltip and in the details.
export function IncidentWhen({x, t, now}) {
  const start = new Date(shownStart(x));
  const end = x.end ? new Date(shownEnd(x)) : null;
  const full = fmtSpanTz(start, end, t, true);
  const span = (withDate) => fmtSpan(start, end, t, undefined, withDate);
  let text = `${span(true)} · ${end ? fmtAge(shownMinutes(start, end), t) : ''}`;
  if (x.ongoing) text = `${capitalize(t.sinceFor(fmtAge((now - start) / 60e3, t)))} · ${span(now - start >= RECENT_MS)} – ${t.ongoing}`;
  else if (end && now - end < RECENT_MS) text = `${capitalize(fmtRel(start, now, t))} · ${span(false)} · ${fmtAge(shownMinutes(start, end), t)}`;
  return <time className={styles.incWhen} dateTime={shownStart(x)} title={x.ongoing ? `${full} – ${t.ongoing}` : full}>{text}</time>;
}

// Affected services and datasets with status and period, the ongoing ones first: in an incident kept
// open by one dataset, the others do not read as if they were still affected
function AffectedTable({x, byKey, name, t}) {
  const ongoingFirst = (list) => [...list].sort((a, b) => (b.end === null) - (a.end === null));
  const span = (d, tz) => {
    const v = fmtSpan(shownStart(d), shownEnd(d), t, tz, true);
    return d.end === null ? t.inc.since(v) : v;
  };
  return (
    <div className={styles.tableWrap}>
      {/* roles: on phones the rows are laid out as blocks, which would otherwise drop the table semantics */}
      <table className={styles.incTable} role="table">
        <thead role="rowgroup">
          <tr role="row">{['part', 'status', 'local', 'utc'].map((k) => <th key={k} role="columnheader">{t.inc[k]}</th>)}</tr>
        </thead>
        <tbody role="rowgroup">
          {[...ongoingFirst(x.services || []), ...ongoingFirst(x.datasets)].map((d) => (
            <tr key={d.key + d.start} role="row">
              <td role="cell">{partName(d.key, byKey, name)}</td>
              <td role="cell"><span className={`${styles.status} ${styles[d.severity]}`}>{t.status[d.severity]}</span></td>
              <td role="cell" data-label={t.inc.local}>{span(d)}</td>
              <td role="cell" data-label={t.inc.utc}>{span(d, 'UTC')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// One incident. Closed: what, status, when, how long, what users noticed. Opened: cause, affected
// datasets, what came late, notes on the measurement. Ongoing incidents and the one named in the URL
// are open from the start.
export function IncidentItem({x, byKey, name, t, locale, now, target}) {
  const isTarget = `incident-${x.id}` === target;
  const [open, setOpen] = useState(x.ongoing || isTarget);
  useEffect(() => { if (isTarget) setOpen(true); }, [isTarget]);

  const nameOf = (key) => partName(key, byKey, name);
  const summary = incidentSummary(x, t, locale, (min) => fmtAge(min, t));
  const services = x.services || [];
  const pages = servicesForIncident(config.services, x);
  // «30/32» (files of an incomplete model run) as «30 of 32 files»
  const details = [...new Set(x.datasets.flatMap((d) => d.details))]
    .map((d) => { const f = /^(\d+)\/(\d+)$/.exec(d); return f ? t.filesOf(f[1], f[2]) : d; });
  const reasons = [...new Set(x.datasets.flatMap((d) => d.reasons))].map((r) => t.reasons[r] || r);
  const measured = [...(reasons.length || !x.datasets.length ? reasons : [t.reasons.unknown]), ...details.slice(0, 2)];
  const backfills = x.datasets.filter((d) => d.backfill);
  const notes = [...services, ...x.datasets].filter((d) => d.note);
  return (
    <li id={`incident-${x.id}`} className={[styles.incident, isTarget && styles.target].filter(Boolean).join(' ')}>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary className={styles.incSummary}>
          <span className={styles.incHead}>
            <span className={styles.incTitle}>{incidentTitle(x, t, locale, nameOf, (key) => byKey[key] && byKey[key].c.group)}</span>
            <span className={`${styles.status} ${styles[x.severity]}`}>{t.status[x.severity]}</span>
          </span>
          <IncidentWhen x={x} t={t} now={now} />
          {summary && <span className={styles.incWhat}>{summary}</span>}
        </summary>
        <div className={styles.incBody}>
          <p><strong>{t.inc.cause}{t.bf.colon}</strong>
            {x.cause ? noteText(x.cause, locale) : <>{t.inc.causeUnknown}
              {/* derived from what failed; for a single dataset it would only repeat the table */}
              {x.datasets.length > 0 && x.layer !== 'dataset' && ` ${t.layerLabel}${t.layers[x.layer]}${x.hosts ? ` (${x.hosts.join(', ')})` : ''}.`}</>}
            {/* catalogue or storage failed: to the operator's status page (also for past incidents) */}
            {pages.map((sv) => <React.Fragment key={sv.key}> <a href={sv.status_page}>{capitalize(t.statusPage(providerName(sv, locale)))}</a></React.Fragment>)}</p>
          <AffectedTable x={x} byKey={byKey} name={name} t={t} />
          {backfills.length > 0 && (
            <div><strong>{t.inc.delivery}</strong>
              <ul className={styles.backfill}>
                {backfills.map((d) => <li key={d.key}>{nameOf(d.key)}{t.bf.colon}{describeBackfill(d.backfill, t)}</li>)}
              </ul>
            </div>
          )}
          {(notes.length > 0 || x.note) && (
            <div><strong>{t.inc.notes}</strong>
              <ul className={styles.backfill}>
                {notes.map((d) => <li key={d.key}>{nameOf(d.key)}{t.bf.colon}{noteText(d.note, locale)}</li>)}
                {x.note && <li>{noteText(x.note, locale)}</li>}
              </ul>
            </div>
          )}
          {(measured.length > 0 || x.manual) && (
            <p className={styles.statLine}>{t.inc.measured}{t.bf.colon}{[...measured, x.manual && t.manual].filter(Boolean).join(' · ')}</p>
          )}
        </div>
      </details>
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
