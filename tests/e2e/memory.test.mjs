// Memoria del browser: le schede TMDB complete non devono accumularsi senza limite.
// Scenario: 150 voti importati senza dati TMDB (es. da un backup esterno): aprendo
// "Per te" l'app scarica la scheda di ognuno (generi, registi, temi per percentuali e Gusti). Misura dell'heap JavaScript dopo la garbage collection.
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { backupFile, manyRatings } from './data.mjs';
import { openApp, startStack } from './stack.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';
// Misure su Chrome 159: 14,7 MB prima della correzione UI-08, 8,3 MB dopo
export const HEAP_LIMIT_MB = Number(process.env.CG_HEAP_LIMIT_MB || 11);

async function heapMB(p) {
  await p.send('HeapProfiler.enable');
  await p.send('HeapProfiler.collectGarbage');
  await sleep(200);
  await p.send('HeapProfiler.collectGarbage');
  const h = await p.send('Runtime.getHeapUsage');
  return h.usedSize / 1048576;
}

describe('memoria', { skip }, () => {
  let browser;
  before(async () => { browser = await launch(); });
  after(async () => { await browser?.close(); });

  test(`dopo aver scaricato le schede di 150 film l'heap resta sotto ${HEAP_LIMIT_MB} MB`, async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#impostazioni');
    try {
      const base = await heapMB(p);
      await p.setFile('#importFile', backupFile({ ratings: manyRatings(150, { withD: false }) }));
      await p.waitFor("document.getElementById('toast').textContent.startsWith('Importati')", 8000, 'importazione');
      await p.eval("location.hash='#per-te';true");
      await p.waitFor("document.documentElement.dataset.cgDetails==='ok'", 120000, 'schede dei film votati');
      await sleep(1000);
      const used = await heapMB(p);
      console.log(`# heap: prima ${base.toFixed(1)} MB, dopo ${used.toFixed(1)} MB (+${(used - base).toFixed(1)} MB)`);
      assert.ok(used < HEAP_LIMIT_MB, `heap ${used.toFixed(1)} MB oltre ${HEAP_LIMIT_MB} MB`);
    } finally { await p.close(); await s.stop(); }
  });
});
