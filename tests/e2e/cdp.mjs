// Driver minimo per Chrome DevTools Protocol, senza dipendenze (Node >= 22: WebSocket globale).
// Solo per lo sviluppo: avvia Chrome/Chromium headless, apre pagine in profili separati
// (= dispositivi diversi), esegue JavaScript, intercetta e ritarda risposte, emula l'offline.
// Le richieste verso internet (locandine, Google Fonts) sono bloccate: i test restano locali.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, rmSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';

export function findChrome() {
  const cands = [process.env.CHROME_BIN];
  const pw = join(homedir(), '.cache', 'ms-playwright');
  if (existsSync(pw)) {
    for (const d of readdirSync(pw).filter((d) => /^chromium-\d+$/.test(d)).sort().reverse()) {
      cands.push(join(pw, d, 'chrome-linux64', 'chrome'), join(pw, d, 'chrome-linux', 'chrome'));
    }
  }
  cands.push('/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable');
  return cands.find((c) => c && existsSync(c)) || null;
}

class Conn {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map(); this.listeners = new Set();
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id) {
        const p = this.pending.get(msg.id);
        if (!p) return;
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(msg.error.message + (msg.error.data ? ': ' + msg.error.data : '')));
        else p.resolve(msg.result);
      } else for (const l of this.listeners) l(msg);
    };
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const msg = { id, method, params };
    if (sessionId) msg.sessionId = sessionId;
    this.ws.send(JSON.stringify(msg));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
}

export class Page {
  constructor(conn, sessionId, contextId) {
    this.c = conn; this.s = sessionId; this.contextId = contextId;
    this.errors = []; this.console = []; this.requests = []; this.paused = [];
    this.holdRules = [];
    conn.on((m) => {
      if (m.sessionId !== this.s) return;
      const p = m.params;
      if (m.method === 'Runtime.exceptionThrown') this.errors.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text);
      else if (m.method === 'Runtime.consoleAPICalled') {
        const text = p.args.map((a) => a.value ?? a.description ?? '').join(' ');
        this.console.push({ type: p.type, text });
      } else if (m.method === 'Log.entryAdded') {
        if (p.entry.level === 'error' && !/ERR_BLOCKED_BY_CLIENT|net::ERR_|Failed to load resource/.test(p.entry.text)) this.errors.push(p.entry.text);
      } else if (m.method === 'Network.requestWillBeSent') {
        this.requests.push({ url: p.request.url, method: p.request.method, postData: p.request.postData, t: Date.now() });
      } else if (m.method === 'Page.loadEventFired') { this._onLoad?.(); }
      else if (m.method === 'Fetch.requestPaused') this._paused(p);
    });
  }
  send(method, params) { return this.c.send(method, params, this.s); }
  async init() {
    await this.send('Page.enable'); await this.send('Runtime.enable'); await this.send('Log.enable');
    // corpo delle POST negli eventi al massimo 64 KB: messaggi CDP enormi bloccano il canale WebSocket
    await this.send('Network.enable', { maxPostDataSize: 65536 });
    await this.send('Network.setBlockedURLs', { urls: ['*image.tmdb.org*', '*fonts.googleapis.com*', '*fonts.gstatic.com*', '*youtube.com*', '*themoviedb.org/*'] });
    // raccoglie le violazioni CSP in window.__csp
    await this.send('Page.addScriptToEvaluateOnNewDocument', {
      source: "window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+(e.blockedURI||'')+' '+(e.sample||'')));",
    });
  }
  async goto(url) {
    const loaded = new Promise((r) => (this._onLoad = r));
    await this.send('Page.navigate', { url });
    await Promise.race([loaded, sleep(15000)]);
  }
  async eval(expr) {
    const r = await this.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error('eval: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
    return r.result.value;
  }
  async waitFor(expr, timeout = 10000, what = expr) {
    const t0 = Date.now();
    let last;
    while (Date.now() - t0 < timeout) {
      try { last = await this.eval(expr); if (last) return last; } catch (e) { last = e.message; }
      await sleep(50);
    }
    throw new Error('Timeout in attesa di: ' + what + ' (ultimo valore: ' + JSON.stringify(last) + ')');
  }
  click(sel) { return this.eval(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});if(!e)throw new Error('manca '+${JSON.stringify(sel)});e.click();return true})()`); }
  async type(sel, text) {
    return this.eval(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});e.focus();e.value=${JSON.stringify(text)};e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
  }
  async key(key, code = key, keyCode = 0, modifiers = 0, text) {
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: keyCode, modifiers, ...(text ? { text } : {}) });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: keyCode, modifiers });
  }
  async setOffline(offline) {
    await this.send('Network.emulateNetworkConditions', { offline, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
    await this.eval(`window.dispatchEvent(new Event(${JSON.stringify(offline ? 'offline' : 'online')}))`);
  }
  async setFile(sel, path) {
    const { root } = await this.send('DOM.getDocument', { depth: -1, pierce: true });
    const { nodeId } = await this.send('DOM.querySelector', { nodeId: root.nodeId, selector: sel });
    await this.send('DOM.setFileInputFiles', { nodeId, files: [path] });
  }
  // Trattiene le risposte che corrispondono a urlRegex finché non si chiama release()
  async hold(urlRegex) {
    if (!this._fetchOn) {
      await this.send('Fetch.enable', { patterns: [{ urlPattern: '*/api/*', requestStage: 'Response' }] });
      this._fetchOn = true;
    }
    const rule = { re: urlRegex, held: [] };
    this.holdRules.push(rule);
    return {
      held: rule.held,
      release: async (n = Infinity) => {
        const out = rule.held.splice(0, n);
        for (const id of out) await this.send('Fetch.continueRequest', { requestId: id });
        return out.length;
      },
      stop: async () => { this.holdRules = this.holdRules.filter((r) => r !== rule); for (const id of rule.held.splice(0)) await this.send('Fetch.continueRequest', { requestId: id }); },
    };
  }
  _paused(p) {
    const rule = this.holdRules.find((r) => r.re.test(p.request.url));
    if (rule) rule.held.push(p.requestId);
    else this.send('Fetch.continueRequest', { requestId: p.requestId }).catch(() => {});
  }
  async csp() { return this.eval('window.__csp||[]'); }
  async close() { try { await this.c.send('Target.disposeBrowserContext', { browserContextId: this.contextId }); } catch (e) { /* già chiuso */ } }
}

export async function launch() {
  const bin = findChrome();
  if (!bin) return null;
  const userDir = mkdtempSync(join(tmpdir(), 'cg-chrome-'));
  const proc = spawn(bin, ['--headless=new', '--no-sandbox', '--disable-gpu', '--remote-debugging-port=0', '--user-data-dir=' + userDir,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking', 'about:blank'],
  { stdio: ['ignore', 'ignore', 'pipe'] });
  const wsUrl = await new Promise((resolve, reject) => {
    let buf = '';
    const t = setTimeout(() => reject(new Error('Chrome non risponde')), 20000);
    proc.stderr.on('data', (d) => {
      buf += d;
      const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
      if (m) { clearTimeout(t); resolve(m[1]); }
    });
    proc.on('exit', () => reject(new Error('Chrome terminato: ' + buf.slice(-300))));
  });
  const ws = new WebSocket(wsUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  ws.onclose = (e) => { if (!ws._closing) console.error('[cdp] canale chiuso', e.code, e.reason); };
  const conn = new Conn(ws);
  return {
    conn,
    // Ogni pagina ha un suo profilo (cookie e localStorage separati): un "dispositivo"
    async newPage() {
      const { browserContextId } = await conn.send('Target.createBrowserContext', { disposeOnDetach: true });
      const { targetId } = await conn.send('Target.createTarget', { url: 'about:blank', browserContextId });
      const { sessionId } = await conn.send('Target.attachToTarget', { targetId, flatten: true });
      const page = new Page(conn, sessionId, browserContextId);
      await page.init();
      return page;
    },
    async close() {
      ws._closing = true;
      try { ws.close(); } catch (e) { /* ok */ }
      proc.kill('SIGKILL');
      await sleep(200);
      rmSync(userDir, { recursive: true, force: true });
    },
  };
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
