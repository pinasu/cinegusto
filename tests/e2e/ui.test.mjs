// Interfaccia: risposte asincrone fuori ordine, focus e accessibilità, stati di errore.
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { fakeRating } from './data.mjs';
import { ROOT, openApp, startStack } from './stack.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';
const TITLES = "[...document.querySelectorAll('#obOut .card h3')].map(e=>e.textContent).join('|')";

async function until(fn, timeout = 10000, what = 'condizione') {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) { if (await fn()) return true; await sleep(50); }
  throw new Error('Timeout: ' + what);
}

describe('interfaccia', { skip }, () => {
  let browser;
  before(async () => { browser = await launch(); });
  after(async () => { await browser?.close(); });

  test('ricerca dell\'avvio guidato: una risposta vecchia non sovrascrive quella nuova', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>0", 15000, 'film famosi');
      const h = await p.hold(/search\/movie\?.*query=primo/);
      await p.type('#obq', 'primo');
      await until(() => h.held.length === 1, 5000, 'prima ricerca trattenuta');
      const popular = await p.eval(TITLES);
      await p.type('#obq', 'secondo');
      await p.waitFor(`(${TITLES})!==${JSON.stringify(popular)}`, 5000, 'risultati di "secondo"');
      const second = await p.eval(TITLES);
      await h.release(); await h.stop();
      await sleep(500);
      assert.equal(await p.eval(TITLES), second);
    } finally { await p.close(); await s.stop(); }
  });

  test('scheda film: se apro un altro film mentre il primo carica, resta quello aperto per ultimo', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>1", 15000, 'card');
      const [a, b] = await p.eval("[...document.querySelectorAll('#obOut .card')].slice(0,2).map(c=>c.dataset.id)");
      const h = await p.hold(new RegExp(`/api/tmdb/movie/${a}\\?`));
      await p.click(`.card[data-id="${a}"] .poster`);
      await until(() => h.held.length === 1, 5000, 'scheda A trattenuta');
      await p.key('Escape', 'Escape', 27);
      await p.waitFor(`document.querySelector('.card[data-id="${b}"] .poster')`, 8000, 'card B dopo la chiusura');
      await p.click(`.card[data-id="${b}"] .poster`);
      await p.waitFor(`/Film ${b}\\b/.test(document.querySelector('#modal h2')?.textContent||'')`, 8000, 'scheda B');
      await h.release(); await h.stop();
      await sleep(500);
      assert.match(await p.eval("document.querySelector('#modal h2')?.textContent||''"), new RegExp(`Film ${b}\\b`));
    } finally { await p.close(); await s.stop(); }
  });

  test('scheda film da tastiera: il focus entra, Tab resta dentro, Esc chiude e il focus torna alla locandina', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>0", 15000, 'card');
      const id = await p.eval("document.querySelector('#obOut .card').dataset.id");
      await p.eval(`document.querySelector('.card[data-id="${id}"] .poster').focus();true`);
      await p.key('Enter', 'Enter', 13, 0, '\r');
      await p.waitFor("document.querySelector('#modal h2')", 8000, 'scheda');
      await sleep(200);
      assert.ok(await p.eval("!!document.activeElement.closest('#modal')"), 'il focus è dentro la scheda');
      assert.ok(await p.eval("(()=>{const l=document.getElementById('modal').getAttribute('aria-labelledby');return !!(l&&document.getElementById(l)?.textContent)})()"), 'la finestra ha un nome accessibile');
      for (let i = 0; i < 30; i++) {
        await p.key('Tab', 'Tab', 9);
        assert.ok(await p.eval("!!document.activeElement.closest('#modal')"), 'Tab non deve uscire dalla scheda (passo ' + i + ')');
      }
      await p.key('Escape', 'Escape', 27);
      await p.waitFor("!document.getElementById('ov').classList.contains('on')", 3000, 'chiusura');
      await sleep(200);
      assert.ok(await p.eval(`!!document.activeElement?.matches('.card[data-id="${id}"] .poster')`), 'il focus torna alla locandina');
    } finally { await p.close(); await s.stop(); }
  });

  test('accessibilità: stati dei pulsanti, sezione corrente, annunci e nomi dei campi', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>0", 15000, 'card');
      const id = await p.eval("document.querySelector('#obOut .card').dataset.id");
      await p.click(`.card[data-id="${id}"] .stars button[data-star="4"]`);
      await sleep(100);
      assert.deepEqual(await p.eval(`[...document.querySelectorAll('.stars[data-rate="${id}"] button')].map(b=>b.getAttribute('aria-pressed'))`),
        ['false', 'false', 'false', 'true', 'false'], 'la stella del voto corrente è "premuta"');
      assert.equal(await p.eval("document.querySelector('#tabs a[data-v=\"per-te\"]').getAttribute('aria-current')"), 'page', 'sezione corrente');
      assert.ok(await p.eval("['status','alert'].includes(document.getElementById('toast').getAttribute('role'))||!!document.getElementById('toast').getAttribute('aria-live')"), 'i messaggi brevi vengono annunciati');
      assert.ok(await p.eval("document.getElementById('loginErr').getAttribute('role')==='alert'||!!document.getElementById('loginErr').getAttribute('aria-live')"), 'gli errori di accesso vengono annunciati');
      const unnamed = async () => p.eval("[...document.querySelectorAll('#view input:not([type=hidden]),#view select')].filter(e=>!(e.labels&&e.labels.length)&&!e.getAttribute('aria-label')&&!e.getAttribute('aria-labelledby')).map(e=>e.id||e.outerHTML.slice(0,40))");
      assert.deepEqual(await unnamed(), [], 'campi senza nome (Per te)');
      for (const h of ['#esplora', '#visti', '#impostazioni']) {
        await p.eval(`location.hash=${JSON.stringify(h)};true`); await sleep(500);
        assert.deepEqual(await unnamed(), [], 'campi senza nome in ' + h);
      }
      await p.eval("location.hash='#esplora';true"); await sleep(400);
      await p.click('#exg [data-g="18"]');
      assert.equal(await p.eval("document.querySelector('#exg [data-g=\"18\"]').getAttribute('aria-pressed')"), 'true', 'i filtri a chip indicano se sono attivi');
    } finally { await p.close(); await s.stop(); }
  });

  test('Esplora: un errore su "Mostra altri" non cancella i risultati già mostrati', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#esplora');
    try {
      await p.waitFor("document.getElementById('exgo')", 5000, 'Esplora');
      await p.eval("document.getElementById('exmine').checked=false;document.getElementById('exsort').value='popularity.desc';true");
      await p.click('#exgo');
      await p.waitFor("document.getElementById('exmore')", 15000, 'primi risultati');
      const n = await p.eval("document.querySelectorAll('#exOut .card').length");
      await s.forceTmdb(500, 500, 500, 500, 500, 500, 500, 500, 500);
      await p.click('#exmore');
      await p.waitFor("document.querySelector('#exOut .err')", 15000, 'messaggio di errore');
      assert.equal(await p.eval("document.querySelectorAll('#exOut .card').length"), n, 'i risultati restano');
    } finally { await p.close(); await s.stop(); }
  });

  test('Esplora per affinità: se TMDB non risponde il problema viene segnalato, non nascosto', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#esplora');
    try {
      await p.waitFor("document.getElementById('exgo')", 5000, 'Esplora');
      await p.eval("document.getElementById('exmine').checked=false;true");
      await p.click('#exgo');
      await p.waitFor("document.getElementById('exmore')", 15000, 'primi risultati');
      const n = await p.eval("document.querySelectorAll('#exOut .card').length");
      await s.forceTmdb(500, 500, 500, 500, 500, 500, 500, 500, 500);
      await p.click('#exmore');
      await p.waitFor("document.querySelector('#exOut .err')", 15000, 'messaggio di errore');
      assert.equal(await p.eval("document.querySelectorAll('#exOut .card').length"), n, 'i risultati restano');
      assert.ok(await p.eval("!!document.getElementById('exmore')"), 'si può riprovare');
    } finally { await p.close(); await s.stop(); }
  });

  test('avvio guidato: chiudere la scheda di un film non cancella la ricerca in corso', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>0", 15000, 'film famosi');
      await p.type('#obq', 'inception');
      await p.waitFor("document.querySelector('#obOut .card h3')?.textContent && document.getElementById('obq').value==='inception'", 5000, 'risultati');
      await sleep(600);
      const before = await p.eval(TITLES);
      await p.click('#obOut .card .poster');
      await p.waitFor("document.querySelector('#modal h2')", 8000, 'scheda');
      await p.key('Escape', 'Escape', 27);
      await sleep(800);
      assert.equal(await p.eval("document.getElementById('obq')?.value"), 'inception', 'la ricerca resta nel campo');
      assert.equal(await p.eval(TITLES), before, 'e restano i suoi risultati');
    } finally { await p.close(); await s.stop(); }
  });

  test('Per te: se cambio il filtro mentre i consigli si calcolano, alla fine valgono le impostazioni nuove', async () => {
    const s = await startStack();
    await s.api.ops([
      { c: 'ratings', k: '101', v: fakeRating(101, 5) }, { c: 'ratings', k: '104', v: fakeRating(104, 5) }, { c: 'ratings', k: '107', v: fakeRating(107, 4) },
      { c: 'settings', k: 'providers', v: [8, 119] }, { c: 'settings', k: 'provInit', v: true }, { c: 'settings', k: 'onlyMine', v: true }, { c: 'settings', k: 'region', v: 'IT' },
    ]);
    const p = await browser.newPage();
    try {
      const h = await p.hold(/discover\/movie/);
      await p.goto(s.base + '/#per-te');
      await p.waitFor("!document.getElementById('login').hidden", 8000, 'login');
      await p.eval("document.getElementById('pw').value='password-di-prova';document.getElementById('loginF').requestSubmit();true");
      await until(() => h.held.length > 0, 10000, 'calcolo in corso');
      await p.click('#onlyMine');        // spegne "Solo sulle mie piattaforme" durante il calcolo
      await sleep(300);
      await h.stop();                     // da qui le risposte passano
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 20000, 'consigli');
      await sleep(1500);
      const sig = await p.eval("JSON.parse(localStorage.getItem('cinegusto_recs')).sig");
      assert.ok(sig.endsWith('falseIT'), 'i consigli mostrati sono calcolati con il filtro spento (firma: ' + sig.slice(-12) + ')');
      assert.equal(await p.eval("document.getElementById('onlyMine').checked"), false);
    } finally { await p.close(); await s.stop(); }
  });

  // UI-11: stelle piene e vuote distinguibili (contrasto >= 3:1, WCAG 1.4.11) nei due temi,
  // anche nei browser senza light-dark() (simulati rendendo la funzione sconosciuta)
  test('stelle del voto: contrasto sufficiente nei temi chiaro e scuro, anche su browser vecchi', async () => {
    const lum = (rgb) => { const [r, g, b] = rgb.match(/[\d.]+/g).slice(0, 3).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
    const html = readFileSync(join(ROOT, 'public', 'index.html'), 'utf8');
    const old = html.replace(/<style>[\s\S]*<\/style>/, (css) => css.replaceAll('light-dark(', 'xlight-dark('));
    const probe = `(()=>{document.body.insertAdjacentHTML('beforeend','<div class="panel" id="tp"><div class="stars"><button class="on">★</button><button>★</button></div></div>');
      const st=getComputedStyle,b=document.querySelectorAll('#tp .stars button');
      return {on:st(b[0]).color,off:st(b[1]).color,panel:st(document.getElementById('tp')).backgroundColor,bg:st(document.body).backgroundColor}})()`;
    for (const [name, page] of [['attuale', html], ['vecchio', old]]) {
      const pub = mkdtempSync(join(tmpdir(), 'cg-stelle-'));
      cpSync(join(ROOT, 'public'), pub, { recursive: true });
      writeFileSync(join(pub, 'index.html'), page);
      const s = await startStack({ env: { PUBLIC_DIR: pub } });
      try {
        for (const scheme of ['light', 'dark']) {
          const p = await browser.newPage();
          try {
            await p.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: scheme }] });
            await p.goto(s.base + '/');
            await p.waitFor("!document.getElementById('login').hidden", 8000, 'pagina di accesso');
            const c = await p.eval(probe);
            for (const bg of [c.panel, c.bg]) {
              for (const k of ['on', 'off']) {
                assert.ok(ratio(c[k], bg) >= 3, `${name}/${scheme}: stella ${k} ${c[k]} su ${bg} = ${ratio(c[k], bg).toFixed(2)}:1`);
              }
            }
          } finally { await p.close(); }
        }
      } finally { await s.stop(); rmSync(pub, { recursive: true, force: true }); }
    }
  });
});
