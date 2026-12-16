// Avvia finto TMDB + server.py in cartelle temporanee (mai data/ reale né .env) per i test E2E.
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import net from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { sleep } from './cdp.mjs';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
export const PASSWORD = 'password-di-prova';
export const FAKE_V3_KEY = '0123456789abcdef0123456789abcdef';
const PY = process.env.PYTHON || 'python3';

function freePort() {
  return new Promise((r) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });
}

async function waitHttp(url, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { const r = await fetch(url); if (r.status < 500) return; } catch (e) { /* non ancora */ }
    await sleep(50);
  }
  throw new Error('Non risponde: ' + url);
}

export async function startStack({ env = {}, dataDir } = {}) {
  const tmp = mkdtempSync(join(tmpdir(), 'cg-e2e-'));
  const tmdbPort = await freePort();
  const tmdb = spawn(PY, [join(ROOT, 'tests', 'fake_tmdb.py'), '--port', String(tmdbPort)], { stdio: 'ignore' });
  const port = await freePort();
  const srvEnv = {
    PATH: process.env.PATH, DATA_DIR: dataDir || join(tmp, 'data'), PUBLIC_DIR: join(ROOT, 'public'),
    APP_PASSWORD: PASSWORD, TMDB_KEY: FAKE_V3_KEY, TMDB_API_BASE: `http://127.0.0.1:${tmdbPort}/3`,
    HOST: '127.0.0.1', PORT: String(port), PYTHONDONTWRITEBYTECODE: '1', ...env,
  };
  let log = '';
  const srv = spawn(PY, [join(ROOT, 'server', 'server.py')], { env: srvEnv, stdio: ['ignore', 'pipe', 'pipe'] });
  srv.stdout.on('data', (d) => (log += d));
  srv.stderr.on('data', (d) => (log += d));
  await waitHttp(`http://127.0.0.1:${tmdbPort}/3/configuration`);
  await waitHttp(`http://127.0.0.1:${port}/api/health`);
  const base = `http://127.0.0.1:${port}`;
  let cookie = null;
  const api = {
    async login() {
      const r = await fetch(base + '/api/login', { method: 'POST', headers: { 'X-CineGusto': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ password: PASSWORD }) });
      cookie = r.headers.get('set-cookie').split(';')[0];
      return cookie;
    },
    async state() {
      if (!cookie) await api.login();
      return (await fetch(base + '/api/state', { headers: { Cookie: cookie } })).json();
    },
    async ops(ops) {
      if (!cookie) await api.login();
      const r = await fetch(base + '/api/ops', { method: 'POST', headers: { Cookie: cookie, 'X-CineGusto': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ ops }) });
      return { status: r.status, body: await r.json() };
    },
  };
  return {
    base, port, dataDir: srvEnv.DATA_DIR, api, log: () => log, proc: srv,
    // i prossimi N codici di risposta del finto TMDB (es. 500, 500)
    async forceTmdb(...statuses) { await fetch(`http://127.0.0.1:${tmdbPort}/__control/force?statuses=${statuses.join(',')}`); },
    async stop() {
      srv.kill('SIGTERM'); tmdb.kill('SIGTERM');
      await Promise.race([new Promise((r) => srv.once('exit', r)), sleep(5000)]);
      if (!dataDir) rmSync(tmp, { recursive: true, force: true });
    },
  };
}

// Apre l'app e fa l'accesso dalla schermata di login, come un utente
export async function openApp(browser, stack, hash = '', { localStorage: ls } = {}) {
  const page = await browser.newPage();
  if (ls) { // dati locali già presenti prima dell'avvio dell'app (es. coda di una versione precedente)
    await page.goto(stack.base + '/favicon.svg');
    await page.eval(`(${JSON.stringify(ls)}).forEach(([k,v])=>localStorage.setItem(k,v));true`);
  }
  await page.goto(stack.base + '/' + hash);
  await page.waitFor("!document.getElementById('login').hidden", 10000, 'schermata di accesso');
  await page.eval(`document.getElementById('pw').value=${JSON.stringify(PASSWORD)};document.getElementById('loginF').requestSubmit();true`);
  await page.waitFor("document.getElementById('login').hidden && document.querySelector('#view').children.length>0", 10000, 'app caricata');
  return page;
}
