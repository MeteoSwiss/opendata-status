import React from 'react';
import {fmtRange, fmtTime} from './format';
import styles from './styles.module.css';

const FSDI_STATUS = 'https://docs.geo.admin.ch/page/status-page.html';

// Banner about the STAC API itself (state from apiStatus.mjs): down, limited, or recently resolved.
// Shown above the headline; nothing when the API works normally.
export default function ApiBanner({state, t}) {
  if (!state || !state.level) return null;
  const a = t.api;
  const incidentLink = state.incident && (
    <> <a href={`#incident-${state.incident.id}`}>{a.details}</a>.</>
  );

  if (state.level === 'resolved') {
    return (
      <div className={`${styles.apiBanner} ${styles.apiResolved}`} role="status">
        <p className={styles.apiTitle}>{a.resolvedTitle}</p>
        <p>{a.resolved(fmtRange(state.since, state.end, t))}{incidentLink}</p>
      </div>
    );
  }

  const down = state.level === 'down';
  return (
    <div className={`${styles.apiBanner} ${down ? styles.apiDown : styles.apiLimited}`} role={down ? 'alert' : 'status'}>
      <p className={styles.apiTitle}>{down ? a.downTitle : a.limitedTitle}</p>
      <p>
        {down ? a.down : a.limited}
        {state.since && <> {a.since(fmtTime(state.since, t))}</>}
        {incidentLink}
      </p>
      <p>{down ? a.pageDown : a.pageLimited}</p>
      <p className={styles.apiAuto}>{a.auto[0]}<a href={FSDI_STATUS}>{a.auto[1]}</a>{a.auto[2]}</p>
    </div>
  );
}
