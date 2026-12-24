// Title, summary and duration of an incident for the collapsed entry: written by hand in
// incident-notes.json where available, else formed here from what the monitor recorded.
// Pure functions (texts passed in), tested in tests/incidentText.test.mjs.

const inLocale = (text, locale) => (text && (text[locale] || text.en)) || '';

// What went wrong with the datasets, in the words of the page
function problem(x, t) {
  const reasons = new Set(x.datasets.flatMap((d) => d.reasons));
  if (reasons.has('download_failed') || reasons.has('check_failed')) return t.inc.notAvailable;
  if (reasons.size === 1 && reasons.has('run_incomplete')) return t.inc.incomplete;
  // down with data that did arrive, only late
  if (reasons.size === 1 && reasons.has('late')) return t.inc.late;
  return x.datasets.some((d) => d.severity === 'bad') ? t.inc.noCurrent : t.inc.late;
}

// Up to two datasets by name, more of them by their groups («Bodenmessdaten, Radardaten»).
// nameOf(key) and groupOf(key) come from config.json.
export function incidentTitle(x, t, locale, nameOf, groupOf) {
  const own = inLocale(x.title, locale);
  if (own) return own;
  const parts = (x.services || []).map((s) => `${nameOf(s.key)}${t.bf.colon}${t.inc.service}`);
  if (x.datasets.length) {
    const groups = [...new Set(x.datasets.map((d) => groupOf(d.key)).filter(Boolean))].sort()
      .map((g) => t.groups[g].split(' · ').pop());
    const what = x.datasets.length > 2 && groups.length ? groups : x.datasets.map((d) => nameOf(d.key));
    parts.push(`${what.join(', ')}${t.bf.colon}${problem(x, t)}`);
  }
  return parts.join('; ');
}

// What users noticed, in one or two sentences; empty where the title says it all
export function incidentSummary(x, t, locale, fmtDelay) {
  const own = inLocale(x.summary, locale);
  if (own) return own;
  const out = [];
  if (x.datasets.length > 2) out.push(t.inc.sets(x.datasets.length));
  const files = x.datasets.length === 1 && x.datasets[0].details.map((d) => /^(\d+)\/(\d+)$/.exec(d)).find(Boolean);
  if (files) out.push(t.inc.files(files[1], files[2]));
  const delays = x.datasets.map((d) => d.backfill).filter((b) => b && b.unit === 'image' && b.late.length).map((b) => b.max_delay_min);
  if (delays.length) out.push(t.inc.delay(fmtDelay(Math.max(...delays))));
  return out.join(' ');
}

// Minutes between two times as shown (without seconds), so that the duration matches «17:15–17:26»
export function shownMinutes(start, end) {
  const min = (d) => Math.floor(+new Date(d) / 60e3);
  return min(end) - min(start);
}
