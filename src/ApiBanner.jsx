import React from 'react';
import {partState} from './apiStatus.mjs';
import {fmtClock, fmtRange, fmtSec, fmtTime} from './format';
import styles from './styles.module.css';

const FSDI_STATUS = 'https://docs.geo.admin.ch/page/status-page.html';
// The scheduled check is due every 15 minutes, but GitHub starts it late at times (median about 23,
// often up to 40 minutes apart): only an older last check means the values below may be out of date
const LAST_CHECK_STALE_MS = 45 * 60e3;
const PARTS = ['search', 'catalog', 'download'];

// Banner about the STAC API itself (state from apiStatus.mjs): down, limited, or recently resolved.
// Shown above the headline; nothing when the API works normally.
// It describes the situation once for all datasets: since when, which part of the API is affected
// (search, catalog, downloads, as measured by the browser), what still works, and how current the
// values on this page are.
export default function ApiBanner({state, t, lastCheck, now}) {
  if (!state || !state.level) return null;
  const a = t.api;
  const incidentLink = state.incident && (
    <> <a href={`#incident-${state.incident.id}`}>{a.details}</a>.</>
  );

  // the device itself has no network: say so instead of blaming the STAC API
  if (state.level === 'offline') {
    return (
      <div className={`${styles.apiBanner} ${styles.apiOffline}`} role="status">
        <p className={styles.apiTitle}>{a.offlineTitle}</p>
        <p>{a.offlineLead}</p>
      </div>
    );
  }

  if (state.level === 'resolved') {
    return (
      <div className={`${styles.apiBanner} ${styles.apiResolved}`} role="status">
        <p className={styles.apiTitle}>{a.resolvedTitle}</p>
        <p>{a.resolved(fmtRange(state.since, state.end, t))}{incidentLink}</p>
      </div>
    );
  }

  const down = state.level === 'down';
  const parts = state.parts || null;
  const st = (k) => (parts ? partState(parts[k], k) : null);
  const describe = (p, k) => {
    const s = partState(p, k);
    if (s === 'ok') return a.partOk(fmtSec(p.ms, t));
    if (s === 'slow') return a.partSlow(fmtSec(p.ms, t));
    if (p.status) return a.partError(p.status, fmtSec(p.ms, t));
    if (p.timeout) return a.partTimeout(fmtSec(p.ms, t));
    return a.partFailed;
  };
  // downloads work while search or catalog do not: say that files can still be fetched directly
  const direct = st('download') === 'ok' && (st('search') !== 'ok' || st('catalog') !== 'ok');
  const stale = lastCheck && now - lastCheck > LAST_CHECK_STALE_MS;

  return (
    <div className={`${styles.apiBanner} ${down ? styles.apiDown : styles.apiLimited}`} role={down ? 'alert' : 'status'}>
      <p className={styles.apiTitle}>{down ? a.downTitle : a.limitedTitle}</p>
      <p>
        {down ? a.downLead : a.limitedLead}
        {state.since && <> {a.since(fmtTime(state.since, t))}</>}
        {incidentLink}
      </p>
      {parts && (
        <ul className={styles.apiParts}>
          {PARTS.filter((k) => parts[k]).map((k) => (
            <li key={k} className={styles[`part_${partState(parts[k], k)}`]}>
              <strong>{a.part[k][0]}</strong>
              {a.part[k][1] && <> (<code>{a.part[k][1]}</code>)</>}{a.colon}{describe(parts[k], k)}
            </li>
          ))}
        </ul>
      )}
      <p>{direct ? a.adviceDirect : down ? a.adviceDown : a.adviceRetry}</p>
      <p>
        {lastCheck
          ? a.lastCheck(fmtTime(lastCheck, t), stale)
          : (down ? a.pageDown : a.pageLimited)}
      </p>
      <p className={styles.apiAuto}>
        {state.measuredAt && <>{a.measured(fmtClock(state.measuredAt, t))} </>}
        {a.auto[0]}<a href={FSDI_STATUS}>{a.auto[1]}</a>{a.auto[2]}
      </p>
    </div>
  );
}
