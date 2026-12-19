// Sicurezza lato browser: escape dei dati (anche da backup importati) e Content-Security-Policy.
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { backupFile, fakeRating } from './data.mjs';
import { openApp, startStack } from './stack.mjs';
import { startGemini } from './gemini.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';

describe('sicurezza', { skip }, () => {
  let browser;
  before(async () => { browser = await launch(); });
  after(async () => { await browser?.close(); });

  test('un backup importato con dati malevoli non esegue codice in nessuna sezione', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#impostazioni');
    try {
      const x = 'window.__xss=(window.__xss||0)+1';
      const evilRating = { ...fakeRating(77, 5), id: `77" onmouseover="${x}" autofocus onfocus="${x}`, poster: `/p.jpg" onerror="${x}`,
        title: `<img src=x onerror="${x}">`, note: `<svg onload="${x}">`, date: '<b>2001</b>' };
      evilRating.d.dir = [[1, `<img src=x onerror="${x}">`]];
      evilRating.d.kw = [[2, `<img src=x onerror="${x}">`]];
      const f = backupFile({
        ratings: { 77: evilRating },
        watch: { 88: { id: `88" onfocus="${x}" autofocus x="`, title: '<i>t</i>', poster: `/q.jpg" onerror="${x}`, g: [18], va: 7, at: 1 } },
        settings: { region: `IT"><img src=x onerror="${x}">`, providers: [`8" onerror="${x}`], onlyMine: true },
      });
      await p.setFile('#importFile', f);
      await p.waitFor("document.getElementById('toast').textContent.length>0", 5000, 'toast');
      for (const h of ['#visti', '#da-vedere', '#gusti', '#impostazioni', '#per-te']) {
        await p.eval(`location.hash=${JSON.stringify(h)};true`);
        await sleep(700);
      }
      await p.eval("location.hash='#visti';true");
      await sleep(500);
      assert.equal(await p.eval('window.__xss||0'), 0, 'nessun gestore iniettato deve essere eseguito');
      assert.equal(await p.eval("document.querySelectorAll('[onerror],[onload],[onfocus],[onmouseover]').length"), 0, 'nessun attributo evento nel DOM');
    } finally { await p.close(); await s.stop(); }
  });

  test('la CSP blocca un gestore di evento in linea anche se finisse nella pagina', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      await p.eval(`document.body.insertAdjacentHTML('beforeend','<img id="inl" src="/nonesiste.png" onerror="window.__inl=1">');true`);
      await sleep(800);
      assert.equal(await p.eval('window.__inl||0'), 0, 'il gestore onerror non deve essere eseguito');
      assert.ok((await p.csp()).some((v) => /^script-src/.test(String(v))), 'violazione CSP segnalata');
    } finally { await p.close(); await s.stop(); }
  });

  test('la pagina rispetta la CSP: nessuna violazione e nessun errore JavaScript nelle sei sezioni e nella scheda', async () => {
    const gem = await startGemini();
    const s = await startStack({ env: gem.env });
    const p = await openApp(browser, s);
    try {
      await p.waitFor("document.querySelectorAll('#obOut .card').length>0", 15000, 'card');
      // tre voti alti per arrivare ai consigli
      for (let i = 0; i < 3; i++) {
        const id = await p.eval(`document.querySelectorAll('#obOut .card')[${i}].dataset.id`);
        await p.click(`.card[data-id="${id}"] .stars button[data-star="5"]`);
        await sleep(300);
      }
      await p.waitFor("document.querySelectorAll('#recOut .card').length>0", 30000, 'consigli di Gemini');
      for (const h of ['#esplora', '#visti', '#da-vedere', '#gusti', '#impostazioni', '#per-te']) {
        await p.eval(`location.hash=${JSON.stringify(h)};true`);
        await sleep(600);
      }
      await p.click('#recOut .card .poster');
      await p.waitFor("document.querySelector('#modal h2')", 10000, 'scheda film');
      await sleep(300);
      assert.deepEqual(await p.csp(), [], 'violazioni CSP');
      assert.deepEqual(p.errors, [], 'errori JavaScript');
    } finally { await p.close(); await s.stop(); gem.stop(); }
  });
});
