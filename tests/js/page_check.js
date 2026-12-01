// Loads a rendered page with the app's real scripts in jsdom and reports what initialised (JSON on stdout).
const fs = require('fs'); const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');
const [pagePath, staticDir] = process.argv.slice(2);
let html = fs.readFileSync(pagePath, 'utf8');
const inline = p => '<script>' + fs.readFileSync(path.join(staticDir, p), 'utf8') + '</script>';
html = html.replace(/<script src="https:\/\/cdn\.tailwindcss\.com"><\/script>/, '')
  .replace(/<script>tailwind\.config[^<]*<\/script>/, '')
  .replace('<script src="/static/vendor/Sortable.min.js"></script>', inline('vendor/Sortable.min.js'))
  .replace('<script src="/static/app.js"></script>', inline('app.js'));
const errors = [];
const vc = new VirtualConsole(); vc.on('jsdomError', e => errors.push(String(e.message || e)));
const dom = new JSDOM(html, { runScripts: 'dangerously', virtualConsole: vc, url: 'http://localhost/visits/1' });
const w = dom.window;
w.fetch = () => Promise.resolve({ json: () => Promise.resolve({ findings: [], codes: [] }), text: () => Promise.resolve('') });
setTimeout(() => {
  const form = w.document.getElementById('codes-form');
  let submitted = null;
  if (form) { form.dispatchEvent(new w.Event('submit', { cancelable: true })); submitted = w.document.getElementById('codes_json').value; }
  console.log(JSON.stringify({
    errors, editor: !!(w.CodeEditor && w.CodeEditor.opts),
    rows: w.document.querySelectorAll('.code-row').length, submitted,
    hold: !!w.document.getElementById('hold-builder'), docview: !!w.DocView,
  }));
}, 300);
