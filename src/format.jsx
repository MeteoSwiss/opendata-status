// Formatting of durations, times, percentages and status lines. Times are shown in Europe/Zurich,
// except where a function says otherwise (day and hour popups: UTC with the local time in brackets).
import React, {useEffect, useState} from 'react';
import styles from './styles.module.css';

const ZONE = 'Europe/Zurich';
// a time counts as recent for this long: shown relative («3 hours ago») instead of with its date
export const RECENT_MS = 24 * 3600e3;

// Creating a date formatter is slow (toLocaleString does so on nearly every call), and the strips format
// thousands of times: keep one formatter per language and options.
const formatters = new Map();
function formatter(locale, options) {
  const key = `${locale}|${JSON.stringify(options)}`;
  if (!formatters.has(key)) formatters.set(key, new Intl.DateTimeFormat(locale, options));
  return formatters.get(key);
}

// ago: after «vor» (German dative: «vor 2 Tagen»)
export function fmtAge(min, t, ago = false) {
  if (min === null || min === undefined || Number.isNaN(min)) return t.unit.noData;
  const m = Math.max(0, Math.round(min));
  if (m < 60) return `${m} ${t.unit.min}`;
  if (m < 48 * 60) {
    const h = Math.floor(m / 60);
    const r = m % 60;
    return `${h} ${t.unit.h}${r ? ` ${r} ${t.unit.min}` : ''}`;
  }
  return `${Math.round(m / 1440)} ${ago ? t.unit.daysAgo : t.unit.days}`;
}

// Age for narrow screens: from two hours in full hours («3 Std.» instead of «3 Std. 23 Min.»)
export function fmtAgeShort(min, t) {
  return fmtAge(min >= 120 && min < 48 * 60 ? Math.round(min / 60) * 60 : min, t, true);
}

export function fmtTime(date, t, withYear = false, tz = ZONE) {
  if (!date) return '–';
  const o = {timeZone: tz, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'};
  if (withYear) o.year = 'numeric';
  return formatter(t.intl, o).format(new Date(date));
}

// Time span; on the same day the date only once: «27.11., 04:38–11:14»
export function fmtRange(start, end, t, tz = ZONE) {
  const day = (d) => dayIn(d, tz);
  if (end && day(start) === day(end)) return `${fmtTime(start, t, false, tz)}–${fmtClock(end, t, tz)}`;
  return `${fmtTime(start, t, false, tz)} – ${end ? fmtTime(end, t, false, tz) : ''}`;
}

// Seconds of a measured response time: one decimal below 10 s («0,3 s»), whole seconds above («25 s»)
export function fmtSec(ms, t) {
  const s = ms / 1000;
  return `${(s < 10 ? Math.round(s * 10) / 10 : Math.round(s)).toLocaleString(t.intl)}\u00a0s`;
}

export function fmtClock(date, t, tz = ZONE) {
  return formatter(t.intl, {timeZone: tz, hour: '2-digit', minute: '2-digit'}).format(new Date(date));
}

// Short name of the local time zone at that time: «MEZ»/«MESZ», «CET»/«CEST», «UTC+1»/«UTC+2»
export function zoneName(date, t) {
  const p = formatter(t.intl, {timeZone: ZONE, timeZoneName: 'short'}).formatToParts(new Date(date));
  const z = p.find((x) => x.type === 'timeZoneName');
  return z ? z.value : ZONE;
}

const dayIn = (d, tz) => formatter('en-CA', {timeZone: tz}).format(new Date(d));

// time or span in one time zone; the date only with withDate or where the span crosses midnight
export const fmtSpan = (start, end, t, tz = ZONE, withDate = true) => span(start, end, t, tz, withDate);
function span(start, end, t, tz, withDate) {
  const sameDay = !end || dayIn(start, tz) === dayIn(end, tz);
  if (!withDate && sameDay) return end ? `${fmtClock(start, t, tz)}–${fmtClock(end, t, tz)}` : fmtClock(start, t, tz);
  if (!end) return fmtTime(start, t, false, tz);
  return sameDay ? `${fmtTime(start, t, false, tz)}–${fmtClock(end, t, tz)}` : `${fmtTime(start, t, false, tz)} – ${fmtTime(end, t, false, tz)}`;
}

// Time or span in UTC with the local time in brackets: «18.12., 17:25–18:16 UTC (18:25–19:16 MEZ)».
// The local part repeats the date only where the local day differs from the UTC day.
// withDate false (recent times): «17:25–18:16 UTC (18:25–19:16 MEZ)».
// inner: inside text that is already in brackets, the local time follows after a comma instead.
export function fmtSpanTz(start, end, t, withDate = true, inner = false) {
  const shifted = [start, end].filter(Boolean).some((d) => dayIn(d, 'UTC') !== dayIn(d, ZONE));
  const local = `${span(start, end, t, ZONE, withDate && shifted)} ${zoneName(start, t)}`;
  return `${span(start, end, t, 'UTC', withDate)} UTC${inner ? `, ${local}` : ` (${local})`}`;
}

// Relative time: «vor 3 Stunden», «il y a 25 minutes», «yesterday»
export function fmtRel(date, now, t) {
  const s = (+new Date(date) - +now) / 1000;
  const rtf = new Intl.RelativeTimeFormat(t.intl, {numeric: 'auto'});
  const a = Math.abs(s);
  if (a < 3600) return rtf.format(Math.round(s / 60), 'minute');
  if (a < 86400) return rtf.format(Math.round(s / 3600), 'hour');
  return rtf.format(Math.round(s / 86400), 'day');
}

export const capitalize = (s) => s.charAt(0).toUpperCase() + s.slice(1);

export function fmtPct(v, t) {
  if (v === null || v === undefined || Number.isNaN(v)) return '–';
  const n = (Math.round(v * 1000) / 10).toLocaleString(t.intl);
  return t.intl === 'en-GB' ? `${n}%` : `${n} %`;
}

// Split a status line at " · " so that each part wraps as a whole on narrow screens.
export function segments(text) {
  return text.split(' · ').map((part, i) => (
    <React.Fragment key={i}>{i > 0 && ' '}<span className={styles.seg}>{i > 0 && '· '}{part}</span></React.Fragment>
  ));
}

// Phone width, same limit as in the style sheets
const PHONE = '(max-width: 650px)';
function usePhone() {
  const [phone, setPhone] = useState(() => window.matchMedia(PHONE).matches);
  useEffect(() => {
    const mq = window.matchMedia(PHONE);
    const onChange = () => setPhone(mq.matches);
    onChange();
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return phone;
}

// Explanatory text: a paragraph on wide screens, on phones closed behind «What does this mean?»
export function Explain({className, t, children}) {
  if (!usePhone()) return <p className={className}>{children}</p>;
  return (
    <details className={styles.explain}>
      <summary>{t.explain}</summary>
      <p className={styles.small}>{children}</p>
    </details>
  );
}
