// Incident history: every incident since monitoring started, newest first, by month (UTC).
// Built by the scheduled check from the monthly archive and the current history (incidents_history.json).
import React, {useEffect, useState} from 'react';
import config from '../config.json';
import strings from './strings';
import styles from './styles.module.css';
import {fetchJson} from './stac.mjs';
import {IncidentItem, useIncidentTarget} from './Incidents';

const TICK_MS = 60e3;

export default function IncidentHistory({locale = 'en', dataUrl = './data'}) {
  const t = strings(locale);
  const [doc, setDoc] = useState(null); // {incidents, first} or {error}
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    let cancelled = false;
    (async () => {
      // older deployments only have the last 30 days
      const d = await fetchJson(`${dataUrl}/incidents_history.json`)
        .catch(() => fetchJson(`${dataUrl}/incidents.json`))
        .catch(() => null);
      const daily = await fetchJson(`${dataUrl}/daily.json`).catch(() => null);
      if (!cancelled) setDoc(d ? {incidents: d.incidents, first: daily && daily.first_check} : {error: true});
    })();
    const tick = setInterval(() => setNow(new Date()), TICK_MS);
    return () => { cancelled = true; clearInterval(tick); };
  }, [dataUrl]);
  const incidents = doc && doc.incidents;
  const [target] = useIncidentTarget(incidents);

  const byKey = Object.fromEntries(config.items.map((c) => [c.key, {c}]));
  const name = (c) => c.name[locale] || c.name.en;
  // months (UTC), newest first
  const months = [];
  (incidents || []).forEach((x) => {
    const m = x.start.slice(0, 7);
    if (!months.length || months[months.length - 1].m !== m) months.push({m, list: []});
    months[months.length - 1].list.push(x);
  });
  const monthName = (m) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString(t.intl, {timeZone: 'UTC', month: 'long', year: 'numeric'});
  const since = doc && doc.first
    ? new Date(doc.first).toLocaleDateString(t.intl, {timeZone: 'UTC', day: 'numeric', month: 'long', year: 'numeric'}) : null;

  return (
    <div className={styles.monitor}>
      <p><a href={`./?lang=${locale}`}>{t.backToOverview}</a></p>
      <div className={styles.section} id="incidents">
        <p className={styles.h2}>{t.historyTitle}</p>
        <p className={`${styles.small} ${styles.sub2}`}>{t.historySub(since)} {t.timesNote}</p>
        {!doc && <p className={styles.small}>{t.loadingHistory}</p>}
        {doc && doc.error && <p className={styles.notice}>{t.historyMissing(false)}</p>}
        {incidents && !incidents.length && <p className={styles.small}>{t.noIncidents}</p>}
        {months.map(({m, list}) => (
          <section key={m} className={styles.month} aria-labelledby={`month-${m}`}>
            <h2 id={`month-${m}`} className={styles.monthTitle}>{monthName(m)} <small>{t.nIncidents(list.length)}</small></h2>
            <ol className={styles.incidents}>
              {list.map((x) => <IncidentItem key={x.id} x={x} byKey={byKey} name={name} t={t} locale={locale} now={now} target={target} />)}
            </ol>
          </section>
        ))}
      </div>
    </div>
  );
}
