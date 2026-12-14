import {build} from 'vite';
import {fileURLToPath} from 'node:url';
import {dirname} from 'node:path';

const entry = fileURLToPath(new URL('./publishing-surface.tsx', import.meta.url));
const origin = 'http://localhost:5173';

// Build the real editors in memory and block all outbound requests. No API server or model keys.
export async function bundle() {
  const output = await build({
    configFile: false,
    logLevel: 'error',
    root: dirname(dirname(entry)),
    build: {
      write: false, minify: false, cssCodeSplit: false,
      rollupOptions: {input: entry, output: {entryFileNames: 'publishing.js'}},
    },
  });
  const files = new Map(output.output.map(f => ['/' + f.fileName, f.type === 'chunk' ? f.code : f.source]));
  const styles = [...files.keys()].filter(n => n.endsWith('.css')).map(n => '<link rel="stylesheet" href="' + n + '">').join('');
  files.set('/', '<!doctype html><html lang="zh"><meta charset="utf-8">' + styles +
    '<body style="margin:0"><div id="root" style="display:flex;height:100vh"></div><script type="module" src="/publishing.js"></script></body></html>');
  return files;
}

export async function surface(browser, files, width = 960, height = 780) {
  const page = await browser.newPage({viewport: {width, height}, acceptDownloads: true});
  page.setDefaultTimeout(8000);
  const errors = [], requests = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && files.has(url.pathname)) return route.fulfill({
      body: files.get(url.pathname),
      contentType: url.pathname === '/' ? 'text/html' : url.pathname.endsWith('.css') ? 'text/css' : 'text/javascript',
    });
    requests.push(url.href);
    return route.abort();
  });
  await page.goto(origin);
  await page.waitForFunction(() => !!window.publishing);
  const open = async setup => {
    await page.evaluate(setup => {
      window.publishing.open(setup);
      return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))));
    }, setup);
    await page.locator('.fp-editor').waitFor();
  };
  const state = () => page.evaluate(() => {
    const {data, changes, notifications, selected, asked} = window.publishing;
    return {data, changes, notifications, selected: selected?.text, asked: asked?.text};
  });
  const button = name => page.getByRole('button', {name, exact: true});
  return {page, open, state, button, errors, requests};
}
