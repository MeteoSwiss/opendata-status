// History strips: one bar per hour over the last 72 hours (Strip), or one bar per day (UTC) over the
// last 30 or 90 days (DayStrip). Both show a popup per bar and click through to the incident behind a
// failed bar.
import React, {useEffect, useMemo, useRef, useState} from 'react';
import {fmtPct, fmtSpanTz} from './format';
import {shownEnd, shownStart} from './Incidents';
import styles from './styles.module.css';

const HOURS = 72;
const HOUR_MS = 3600e3;
const DAY_MS = 86400e3;
// unknown (error of the monitor itself) ranks like pause: it never hides a measured status of the hour
const RANK = {pause: 0, unknown: 0, ok: 1, warn: 2, bad: 3};

// open an incident: in the list on this page (#incident-<id>) or on the incident history page
const open = (href) => { if (href) window.location.href = href; };

// a tap selects the closest failed bar within this distance: on phones a bar is only 3 to 4 px wide
const SNAP_PX = 12;

// The bar itself: bins [{cls, head, lines, href}], with pointer and keyboard navigation and a popup.
// Mouse: hovering shows the popup, a click opens the incident. Touch: a tap shows the popup, which
// stays open and has a link to the incident; a tap outside closes it.
function BinStrip({bins, label, labels, t}) {
  const [sel, setSel] = useState(-1);
  const [touch, setTouch] = useState(false);
  const ref = useRef(null);
  const box = useRef(null);
  const n = bins.length;
  const index = (ev) => {
    const r = ref.current.getBoundingClientRect();
    return Math.min(n - 1, Math.max(0, Math.floor(((ev.clientX - r.left) / r.width) * n)));
  };
  const nearest = (ev) => {
    const i = index(ev);
    const reach = Math.floor(SNAP_PX / (ref.current.getBoundingClientRect().width / n));
    for (let d = 0; d <= reach; d++) {
      const hit = [i - d, i + d].find((k) => bins[k] && ['warn', 'bad'].includes(bins[k].cls));
      if (hit !== undefined) return hit;
    }
    return i;
  };
  const openByTouch = touch && sel >= 0;
  useEffect(() => {
    if (!openByTouch) return undefined;
    const close = (ev) => { if (!box.current.contains(ev.target)) setSel(-1); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [openByTouch]);
  const onKey = (ev) => {
    setTouch(false);
    if (ev.key === 'ArrowLeft') { ev.preventDefault(); setSel((s) => Math.max(0, (s < 0 ? n : s) - 1)); }
    else if (ev.key === 'ArrowRight') { ev.preventDefault(); setSel((s) => Math.min(n - 1, s < 0 ? n - 1 : s + 1)); }
    else if (ev.key === 'Escape') setSel(-1);
    else if (ev.key === 'Enter' && sel >= 0) open(bins[sel].href);
  };
  const b = sel >= 0 ? bins[sel] : null;
  const left = sel >= 0 ? `clamp(0px, calc(${((sel + 0.5) / n) * 100}% - 140px), calc(100% - 280px))` : 0;

  return (
    <div className={styles.history} ref={box}>
      <div
        ref={ref}
        className={styles.strip}
        style={n === HOURS ? undefined : {gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))`, gap: n > 45 ? '1px' : undefined}}
        role="img"
        tabIndex={0}
        aria-label={label}
        onPointerMove={(ev) => setSel(index(ev))}
        onPointerDown={(ev) => {
          const mouse = ev.pointerType === 'mouse';
          setTouch(!mouse);
          // touch: wait for the tap (onClick), a finger that scrolls the page also starts here
          if (mouse) setSel(index(ev));
        }}
        onPointerCancel={() => setSel(-1)}
        onClick={(ev) => {
          if (touch) setSel(nearest(ev));
          else if (bins[index(ev)]) open(bins[index(ev)].href);
        }}
        onPointerLeave={(ev) => { if (ev.pointerType === 'mouse') setSel(-1); }}
        onFocus={() => { if (!touch) setSel((s) => (s < 0 ? n - 1 : s)); }}
        onBlur={() => { if (!touch) setSel(-1); }}
        onKeyDown={onKey}>
        {bins.map((bin, i) => (
          <div key={i} className={[styles.bin, bin.cls && styles[bin.cls], i === sel && styles.sel].filter(Boolean).join(' ')} />
        ))}
      </div>
      {b && (
        <div className={`${styles.pop}${touch ? ` ${styles.popTouch}` : ''}`} style={{left}}>
          <p className={styles.muted}>{b.head}</p>
          {b.lines.map((line, k) => <p key={k}>{line}</p>)}
          {b.href && (touch
            ? <p><a className={styles.popLink} href={b.href} onClick={() => setSel(-1)}>{t.toIncidentLink}</a></p>
            : <p className={styles.toIncident}>{t.toIncident}</p>)}
        </div>
      )}
      <div className={styles.labels}><span>{labels[0]}</span><span>{labels[1]}</span></div>
    </div>
  );
}

// incidents overlapping [from, to)
const overlapping = (incidents, from, to, end) => incidents.filter((x) => new Date(x.start) < to && (x.end ? new Date(x.end) : end) >= from);

export default function Strip({checks, end, firstEver, t, incidents = [], incidentHref = () => null}) {
  const bins = useMemo(() => {
    const out = [];
    // bars aligned to full hours; the last bar is the current hour
    const top = Math.floor(+end / HOUR_MS) * HOUR_MS;
    // sort the checks into their hours once, instead of searching all checks for every hour
    const byHour = new Map();
    checks.forEach((c) => {
      const h = Math.floor(+c.t / HOUR_MS) * HOUR_MS;
      if (!byHour.has(h)) byHour.set(h, []);
      byHour.get(h).push(c);
    });
    for (let i = 0; i < HOURS; i++) {
      const from = new Date(top - (HOURS - 1 - i) * HOUR_MS);
      const to = new Date(+from + HOUR_MS);
      const inBin = byHour.get(+from) || [];
      let cls = '';
      if (inBin.length) cls = inBin.reduce((w, c) => (RANK[c.cls] > RANK[w] ? c.cls : w), inBin[0].cls);
      else if (firstEver && to < firstEver) cls = 'pre';
      // incident behind a failed hour, for the click through to the incident list
      const inc = cls === 'bad' || cls === 'warn' ? overlapping(incidents, from, to, end)[0] : null;
      out.push({
        cls,
        head: fmtSpanTz(from, to, t, true),
        lines: inBin.length ? inBin.map((c) => c.text) : [cls === 'pre' ? t.pre : t.noCheck],
        href: inc ? incidentHref(inc) : null,
      });
    }
    return out;
  }, [checks, end, firstEver, incidents, t, incidentHref]);
  const nBad = bins.filter((b) => b.cls === 'bad').length;
  const nWarn = bins.filter((b) => b.cls === 'warn').length;
  return <BinStrip bins={bins} t={t} label={t.stripLabel(nBad, nWarn)} labels={[t.hoursAgo, t.now]} />;
}

// One bar per day (UTC) over `days` days for the datasets `keys`, from daily.json. Colour: the most
// severe incident of these datasets on that day (as on common status pages), green if the day had
// checks and no incident, «paused» if it had only paused checks, else no check or before monitoring.
// The popup shows the share of checks up to date and the incidents of the day.
export function DayStrip({daily, keys, days, end, t, incidents = [], name, incidentHref = () => null}) {
  const bins = useMemo(() => {
    const byDay = Object.fromEntries(((daily && daily.daily) || []).map((d) => [d.day, d]));
    const first = daily && daily.first_check ? new Date(daily.first_check) : null;
    const mine = incidents.filter((x) => x.datasets.some((d) => keys.includes(d.key)));
    const top = Math.floor(+end / DAY_MS) * DAY_MS;
    const out = [];
    for (let i = 0; i < days; i++) {
      const from = new Date(top - (days - 1 - i) * DAY_MS);
      const to = new Date(+from + DAY_MS);
      const d = byDay[from.toISOString().slice(0, 10)];
      let ok = 0;
      let rated = 0;
      let other = 0;
      if (d) {
        keys.forEach((k) => {
          const c = d.items[k];
          if (!c) return;
          ok += c[0];
          rated += c[0] + c[1] + c[2];
          other += c[3];
        });
      }
      const incs = rated ? overlapping(mine, from, to, end) : [];
      let cls = '';
      // a service outage in the incident does not make its delayed datasets «down»
      const severity = (x) => (!(x.services || []).length ? x.severity
        : x.datasets.some((ds) => keys.includes(ds.key) && ds.severity === 'bad') ? 'bad' : 'warn');
      if (incs.length) cls = incs.some((x) => severity(x) === 'bad') ? 'bad' : 'warn';
      else if (rated) cls = 'ok';
      else if (other) cls = 'pause';
      else if (first && to <= first) cls = 'pre';
      const lines = [];
      if (rated) lines.push(t.dayShare(fmtPct(ok / rated, t), rated));
      else lines.push(cls === 'pause' ? t.status.pause : cls === 'pre' ? t.pre : t.noCheckDay);
      incs.slice(0, 3).forEach((x) => {
        const names = x.datasets.filter((ds) => keys.includes(ds.key)).map((ds) => name(ds.key));
        lines.push(`${fmtSpanTz(new Date(shownStart(x)), x.end ? new Date(shownEnd(x)) : null, t, false)} · ${t.status[severity(x)]} · ${names.join(', ')}`);
      });
      if (incs.length > 3) lines.push(t.moreIncidents(incs.length - 3));
      out.push({
        cls,
        head: `${from.toLocaleDateString(t.intl, {timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'long', year: 'numeric'})} (UTC)`,
        lines,
        href: incs.length ? incidentHref(incs[0]) : null,
      });
    }
    return out;
  }, [daily, keys, days, end, t, incidents, name, incidentHref]);
  const nBad = bins.filter((b) => b.cls === 'bad').length;
  const nWarn = bins.filter((b) => b.cls === 'warn').length;
  return <BinStrip bins={bins} t={t} label={t.dayStripLabel(days, nBad, nWarn)} labels={[t.daysAgoLabel(days), t.today]} />;
}
