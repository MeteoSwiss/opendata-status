// Builds the static page into dist/: index.html, incidents/index.html (incident history), assets/main.{js,css}, static/ (logos, favicon), config.json, data/, api/v1/status.json.
// `npm start` serves it on http://localhost:8000 with local data from ./data or ./seed.
import * as esbuild from 'esbuild';
import fs from 'node:fs';

const serve = process.argv.includes('--serve');
const repo = process.env.GITHUB_REPOSITORY;
const source = repo ? `https://github.com/${repo}` : '#';

fs.rmSync('dist', {recursive: true, force: true});
fs.mkdirSync('dist/data', {recursive: true});
const html = fs.readFileSync('index.html', 'utf8').replace('__SOURCE_URL__', source);
fs.writeFileSync('dist/index.html', html);
// incident history: same bundle in incidents/, with <base href="../"> so that assets, data and links
// resolve as on the status page
fs.mkdirSync('dist/incidents', {recursive: true});
fs.writeFileSync('dist/incidents/index.html', html
  .replace('<head>', '<head>\n  <base href="../">')
  .replace('<title>Open Data Status MeteoSchweiz</title>', '<title>Vorfall-Historie · Open Data Status MeteoSchweiz</title>')
  .replace('<script>window.SOURCE_URL', "<script>window.PAGE = 'incidents'; window.SOURCE_URL"));
fs.copyFileSync('config.json', 'dist/config.json');
fs.writeFileSync('dist/.nojekyll', '');
// logos (as on opendatadocs.meteoswiss.ch), favicon, icons
fs.cpSync('static', 'dist', {recursive: true});
// local preview: use existing history if present (the workflow copies fresh data afterwards)
for (const dir of ['data', 'seed']) {
  if (fs.existsSync(`${dir}/history.json`)) {
    for (const f of fs.readdirSync(dir).filter((f) => f.endsWith('.json'))) fs.copyFileSync(`${dir}/${f}`, `dist/data/${f}`);
    break;
  }
}

// public JSON endpoint: written by scripts/ogd_monitor.py, published as api/v1/status.json
if (fs.existsSync('data/api-status.json')) {
  fs.mkdirSync('dist/api/v1', {recursive: true});
  fs.copyFileSync('data/api-status.json', 'dist/api/v1/status.json');
}
if (fs.existsSync('data/incidents.json')) {
  fs.mkdirSync('dist/api/v1', {recursive: true});
  fs.copyFileSync('data/incidents.json', 'dist/api/v1/incidents.json');
}

const options = {
  entryPoints: ['src/main.jsx'],
  bundle: true,
  minify: !serve,
  sourcemap: serve,
  outdir: 'dist/assets',
  jsx: 'automatic',
  loader: {'.module.css': 'local-css'},
  target: ['es2019'],
  define: {'process.env.NODE_ENV': serve ? '"development"' : '"production"'},
  logLevel: 'info',
};

if (serve) {
  const ctx = await esbuild.context(options);
  await ctx.watch();
  await ctx.serve({servedir: 'dist', port: 8000});
  console.log('http://localhost:8000');
} else {
  await esbuild.build(options);
}
