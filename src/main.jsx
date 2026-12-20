import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import OgdMonitor from './OgdMonitor';
import IncidentHistory from './IncidentHistory';
import Header from './Header';
import './page.css';

// Page frame: header, title, intro, footer. Language from ?lang=, else browser language, else German.
// Two pages share this frame: the status page (index.html) and the incident history (incidents/index.html,
// window.PAGE = 'incidents', with <base href="../"> so that all relative paths stay the same).
const LOCALES = ['de', 'fr', 'it', 'en'];
const PAGE = {
  de: {history: 'Vorfall-Historie', intro: 'Sind die offenen Daten von MeteoSchweiz vollständig und rechtzeitig verfügbar, und sind die STAC API (BGDI) und der S3-Speicher am CSCS operationell?', docs: 'Dokumentation', source: 'Quellcode', lang: 'Sprache', home: 'Open Data Status, Startseite', nav: 'Hauptnavigation'},
  fr: {history: 'Historique des incidents', intro: 'Les données ouvertes de MétéoSuisse sont-elles complètes et disponibles à temps, et l’API STAC (IFDG) et le stockage S3 du CSCS sont-ils opérationnels ?', docs: 'Documentation', source: 'Code source', lang: 'Langue', home: 'Open Data Status, page d’accueil', nav: 'Navigation principale'},
  it: {history: 'Cronologia degli incidenti', intro: 'I dati aperti di MeteoSvizzera sono completi e disponibili in tempo, e l’API STAC (IFDG) e lo storage S3 del CSCS sono operativi?', docs: 'Documentazione', source: 'Codice sorgente', lang: 'Lingua', home: 'Open Data Status, pagina iniziale', nav: 'Navigazione principale'},
  en: {history: 'Incident history', intro: 'Are MeteoSwiss’ open data complete and on time, and are the STAC API (FSDI) and the S3 storage at CSCS operational?', docs: 'Documentation', source: 'Source code', lang: 'Language', home: 'Open Data Status, home', nav: 'Main navigation'},
};
const DOCS = {de: 'https://opendatadocs.meteoswiss.ch/de', fr: 'https://opendatadocs.meteoswiss.ch/fr', it: 'https://opendatadocs.meteoswiss.ch/it', en: 'https://opendatadocs.meteoswiss.ch'};

function initialLocale() {
  const q = new URLSearchParams(location.search).get('lang');
  if (LOCALES.includes(q)) return q;
  const b = (navigator.language || '').slice(0, 2);
  return LOCALES.includes(b) ? b : 'de';
}

function App() {
  const [locale, setLocale] = useState(initialLocale);
  const p = PAGE[locale];
  useEffect(() => { document.documentElement.lang = locale; }, [locale]);
  const choose = (l) => {
    const u = new URL(location.href);
    u.searchParams.set('lang', l);
    history.replaceState(null, '', u);
    setLocale(l);
  };
  const source = window.SOURCE_URL || '#';
  const incidentsPage = window.PAGE === 'incidents';
  useEffect(() => { document.title = incidentsPage ? `${p.history} · Open Data Status MeteoSchweiz` : 'Open Data Status MeteoSchweiz'; }, [incidentsPage, p]);
  return (
    <>
      <Header locale={locale} locales={LOCALES} onLocale={choose} docsUrl={DOCS[locale]} sourceUrl={source} t={p} />
      <main className="page">
        {/* on wide screens the header carries the title; the heading stays for screen readers */}
        <h1 className="page-title">Open Data Status <span className="beta">Beta</span>{incidentsPage && <> · {p.history}</>}</h1>
        {incidentsPage
          ? <IncidentHistory key={locale} locale={locale} />
          : <>
            <p className="intro">
              {p.intro}
            </p>
            <OgdMonitor key={locale} locale={locale} />
          </>}
      </main>
      <footer className="page footer">
        <span>MeteoSchweiz · MétéoSuisse · MeteoSvizzera · MeteoSwiss</span>
        <span><a href={DOCS[locale]}>{p.docs}</a> · <a href={`incidents/?lang=${locale}`}>{p.history}</a> · <a href="api/v1/status.json" type="application/json">JSON</a> · <a href={source}>{p.source}</a></span>
      </footer>
    </>
  );
}

createRoot(document.getElementById('root')).render(<App />);
