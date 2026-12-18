// Gemini (facoltativo): consigli "per affinità profonda", temi nei Gusti, scheda film.
// Usa il finto Gemini locale (tests/fake_gemini.py): nessuna chiamata a Google.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import net from 'node:net';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { fakeRating } from './data.mjs';
import { ROOT, openApp, startStack } from './stack.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';
const PY = process.env.PYTHON || 'python3';
const FAKE_GEMINI_KEY = 'AIzaFAKE-chiave-di-prova-0123456789';
const SUGGESTED = [7001, 7002, 7003, 7004, 7005];

const freePort = () => new Promise((r) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });

async function startGemini() {
  const port = await freePort();
  const proc = spawn(PY, [join(ROOT, 'tests', 'fake_gemini.py'), '--port', String(port)], { stdio: 'ignore' });
  for (let i = 0; i < 100; i++) {
    try { await fetch(`http://127.0.0.1:${port}/x`); break; } catch (e) { await sleep(50); }
  }
  return { base: `http://127.0.0.1:${port}/v1beta`, port, stop: () => proc.kill('SIGTERM'),
    force: (...st) => fetch(`http://127.0.0.1:${port}/__control/force?statuses=${st.join(',')}`),
    delay: (ms) => fetch(`http://127.0.0.1:${port}/__control/delay?ms=${ms}`) };
}

async function seed(s, ids) {
  const ops = ids.map((id) => ({ c: 'ratings', k: String(id), v: fakeRating(id, 5) }));
  // tutte le piattaforme del finto TMDB: il filtro "solo sulle mie" non toglie i film proposti
  ops.push({ c: 'settings', k: 'onlyMine', v: false }, { c: 'settings', k: 'provInit', v: true });
  assert.equal((await s.api.ops(ops)).status, 200);
}

describe('Gemini', { skip }, () => {
  let browser, gem;
  before(async () => { browser = await launch(); gem = await startGemini(); });
  after(async () => { await browser?.close(); gem?.stop(); });

  test('Per te: i film proposti da Gemini compaiono con ✦ e il film amato da cui nascono', async () => {
    const s = await startStack({ env: { GEMINI_KEY: FAKE_GEMINI_KEY, GEMINI_API_BASE: gem.base } });
    await seed(s, [501, 502, 503]);
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 30000, 'consigli');
      const ai = await p.eval("[...document.querySelectorAll('#recOut .why.ai')].map(e=>({t:e.textContent,id:+e.closest('.card').dataset.id}))");
      assert.ok(ai.length >= 3, 'almeno 3 consigli da Gemini: ' + JSON.stringify(ai));
      for (const a of ai) {
        assert.ok(SUGGESTED.includes(a.id), 'solo film verificati su TMDB');
        assert.match(a.t, /^Come Film 50[123]: Stessa malinconia/);
      }
      assert.equal(await p.eval("document.getElementById('aiNote').hidden"), true);
      // scheda film: analisi solo a richiesta (un film mai analizzato non costa messaggi a Gemini)
      await p.click(`.card[data-id="${ai[0].id}"] .poster`);
      await p.waitFor("document.getElementById('aiAsk')", 8000, 'pulsante Chiedi a Gemini');
      await p.click('#aiAsk');
      await p.waitFor("/memoria e perdita/.test(document.getElementById('aiBox').textContent)", 10000, 'analisi del film');
    } finally { await p.close(); await s.stop(); }
  });

  test('Gemini lento: i consigli classici compaiono subito, quelli ✦ si aggiungono dopo', async () => {
    const s = await startStack({ env: { GEMINI_KEY: FAKE_GEMINI_KEY, GEMINI_API_BASE: gem.base } });
    await seed(s, [801, 802, 803]);
    await gem.delay(4000);
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 3500, 'consigli classici prima di Gemini');
      assert.equal(await p.eval("document.querySelectorAll('#recOut .why.ai').length"), 0);
      assert.match(await p.eval("document.getElementById('aiNote').textContent"), /Gemini sta cercando/);
      await p.waitFor("document.querySelectorAll('#recOut .why.ai').length>=3", 30000, 'consigli di Gemini aggiunti');
      assert.equal(await p.eval("document.getElementById('aiNote').hidden"), true);
    } finally { await p.close(); await s.stop(); await gem.delay(0); }
  });

  test('Gemini non disponibile: consigli classici e un avviso, nessun errore', async () => {
    const s = await startStack({ env: { GEMINI_KEY: FAKE_GEMINI_KEY, GEMINI_API_BASE: gem.base } });
    await seed(s, [601, 602, 603]);
    await gem.force(429); // la prima richiesta (analisi dei film amati) fallisce: niente consigli da Gemini
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 30000, 'consigli classici');
      assert.equal(await p.eval("document.querySelectorAll('#recOut .why.ai').length"), 0);
      assert.match(await p.eval("document.getElementById('aiNote').textContent"), /esaurito.*consigli classici/);
    } finally { await p.close(); await s.stop(); }
  });

  test('Gusti e Impostazioni mostrano Gemini; senza chiave non compare nulla', async () => {
    const s = await startStack({ env: { GEMINI_KEY: FAKE_GEMINI_KEY, GEMINI_API_BASE: gem.base } });
    await seed(s, [701, 702, 703]);
    const p = await openApp(browser, s, '#gusti');
    try {
      await p.waitFor("document.querySelectorAll('#aiTaste .chip').length>0", 20000, 'temi profondi');
      assert.match(await p.eval("document.getElementById('aiTaste').textContent"), /elaborazione del lutto/);
      await p.eval("location.hash='impostazioni';true");
      await p.waitFor("/Gemini attivo/.test(document.getElementById('view').textContent)", 5000, 'stato in Impostazioni');
    } finally { await p.close(); await s.stop(); }
    const s2 = await startStack();
    const p2 = await openApp(browser, s2, '#impostazioni');
    try {
      await p2.waitFor("/Google AI Studio/.test(document.getElementById('view').textContent)", 5000, 'istruzioni');
      await p2.eval("location.hash='gusti';true");
      await sleep(300);
      assert.equal(await p2.eval("!!document.getElementById('aiTaste')"), false);
    } finally { await p2.close(); await s2.stop(); }
  });
});
