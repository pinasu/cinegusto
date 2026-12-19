// Gemini: i consigli di "Per te" arrivano solo da Gemini, preparati e salvati dal server.
// Usa il finto Gemini locale (tests/fake_gemini.py): nessuna chiamata a Google.
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { fakeRating } from './data.mjs';
import { SUGGESTED, startGemini } from './gemini.mjs';
import { openApp, startStack } from './stack.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';

async function seed(s, ids, onlyMine = false) {
  const ops = ids.map((id) => ({ c: 'ratings', k: String(id), v: fakeRating(id, 5) }));
  ops.push({ c: 'settings', k: 'onlyMine', v: onlyMine }, { c: 'settings', k: 'provInit', v: true },
    { c: 'settings', k: 'providers', v: [8, 119] }, { c: 'settings', k: 'region', v: 'IT' });
  assert.equal((await s.api.ops(ops)).status, 200);
}

describe('Gemini', { skip }, () => {
  let browser, gem;
  before(async () => { browser = await launch(); gem = await startGemini(); });
  after(async () => { await browser?.close(); gem?.stop(); });

  test('Per te: solo consigli di Gemini, con ✦ e il film amato da cui nascono', async () => {
    const s = await startStack({ env: gem.env });
    await seed(s, [501, 502, 503]);
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 30000, 'consigli');
      const cards = await p.eval("[...document.querySelectorAll('#recOut .card')].map(c=>({id:+c.dataset.id,t:c.querySelector('.why')?.textContent||'',ai:!!c.querySelector('.why.ai')}))");
      assert.ok(cards.length >= 3);
      for (const c of cards) {
        assert.ok(SUGGESTED.includes(c.id), 'solo film proposti da Gemini e verificati su TMDB');
        assert.ok(c.ai);
        assert.match(c.t, /^Come Film 50[123]: Stessa malinconia/);
      }
      assert.match(await p.eval("document.getElementById('aiNote').textContent"), /Aggiornati .*la notte|valuta altri film/);
      assert.equal(await p.eval("!!document.getElementById('refresh')"), false, 'nessun pulsante Aggiorna');
      // "Non mi interessa" e "Da vedere" tolgono il film dai consigli, anche dopo aver ricaricato
      const [a, b] = cards.map((c) => c.id);
      await p.click(`.card[data-id="${a}"] [data-dismiss]`);
      await p.click(`.card[data-id="${b}"] [data-wl]`);
      await sleep(1200);
      await p.eval('location.reload();true');
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 15000, 'consigli dopo il ricaricamento');
      const left = await p.eval("[...document.querySelectorAll('#recOut .card')].map(c=>+c.dataset.id)");
      assert.ok(!left.includes(a) && !left.includes(b), 'scartato e in lista non tornano: ' + left);
      // scheda film: analisi solo a richiesta
      await p.click(`.card[data-id="${left[0]}"] .poster`);
      await p.waitFor("document.getElementById('aiAsk')", 8000, 'pulsante Chiedi a Gemini');
      await p.click('#aiAsk');
      await p.waitFor("/memoria e perdita/.test(document.getElementById('aiBox').textContent)", 10000, 'analisi del film');
    } finally { await p.close(); await s.stop(); }
  });

  test('il filtro "Solo sulle mie piattaforme" agisce subito sui consigli salvati', async () => {
    const s = await startStack({ env: gem.env });
    await seed(s, [511, 512, 513], true);
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("document.getElementById('aiNote').textContent.startsWith('Aggiornati')", 30000, 'consigli pronti');
      const on = await p.eval("document.querySelectorAll('#recOut .card').length");
      await p.click('#onlyMine');
      await sleep(200);
      const off = await p.eval("document.querySelectorAll('#recOut .card').length");
      assert.ok(off >= on && off >= 3, `con il filtro ${on}, senza ${off}`);
      await p.click('#onlyMine');
      await sleep(200);
      assert.equal(await p.eval("document.querySelectorAll('#recOut .card').length"), on);
    } finally { await p.close(); await s.stop(); }
  });

  test('primo lotto non riuscito: nessun film e un avviso chiaro', async () => {
    const s = await startStack({ env: gem.env });
    await gem.force(429);
    await seed(s, [601, 602, 603]);
    const p = await openApp(browser, s, '#per-te');
    try {
      await p.waitFor("/esaurito/.test(document.getElementById('aiNote')?.textContent||'')", 30000, 'avviso');
      assert.equal(await p.eval("document.querySelectorAll('#recOut .card').length"), 0);
    } finally { await p.close(); await s.stop(); }
  });

  test('senza chiave Gemini Per te non propone film; Gusti e Impostazioni con e senza', async () => {
    const s = await startStack({ env: gem.env });
    await seed(s, [701, 702, 703]);
    const p = await openApp(browser, s, '#gusti');
    try {
      await p.waitFor("document.querySelectorAll('#aiTaste .chip').length>0", 20000, 'temi profondi');
      assert.match(await p.eval("document.getElementById('aiTaste').textContent"), /elaborazione del lutto/);
      await p.eval("location.hash='impostazioni';true");
      await p.waitFor("/Gemini attivo/.test(document.getElementById('view').textContent)", 5000, 'stato in Impostazioni');
    } finally { await p.close(); await s.stop(); }
    const s2 = await startStack();
    await seed(s2, [701, 702, 703]);
    const p2 = await openApp(browser, s2, '#per-te');
    try {
      await p2.waitFor("/I consigli arrivano da Gemini/.test(document.getElementById('view').textContent)", 8000, 'messaggio senza chiave');
      assert.equal(await p2.eval("document.querySelectorAll('.card').length"), 0);
      await p2.eval("location.hash='impostazioni';true");
      await p2.waitFor("/Google AI Studio/.test(document.getElementById('view').textContent)", 5000, 'istruzioni');
      await p2.eval("location.hash='gusti';true");
      await sleep(300);
      assert.equal(await p2.eval("!!document.getElementById('aiTaste')"), false);
    } finally { await p2.close(); await s2.stop(); }
  });
});
