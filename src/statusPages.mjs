// Status pages of the operators (config.json, services[].status_page), so that a failure that points at
// a service links to that service: FSDI for the catalogue and data.geo.admin.ch, CSCS for rgw.cscs.ch.
// Only for failures of a service: delayed data or no new data are a matter of the data delivery.
// Pure functions (services passed in), tested in tests/stac.test.mjs.

// Service of a host (e.g. rgw.cscs.ch), or null
export function serviceForHost(services, host) {
  return (services || []).find((s) => s.status_page && (s.hosts || []).includes(host)) || null;
}

// Services that fit an incident: layer catalog → catalogue; layer storage → the services of its hosts
export function servicesForIncident(services, x) {
  if (x.layer === 'catalog') return (services || []).filter((s) => s.kind === 'catalog' && s.status_page);
  if (x.layer === 'storage') {
    const out = (x.hosts || []).map((h) => serviceForHost(services, h)).filter(Boolean);
    return out.filter((s, i) => out.indexOf(s) === i);
  }
  return [];
}

export function providerName(s, locale) {
  return (s.provider && (s.provider[locale] || s.provider.en)) || s.key;
}
