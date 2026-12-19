// Sincronizzazione tra browser e server: coda, importazioni, aggiornamenti concorrenti.
// Esecuzione:  node --test tests/e2e/      (serve Chrome/Chromium: CHROME_BIN se non lo trova)
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { findChrome, launch, sleep } from './cdp.mjs';
import { backupFile, fakeRating, manyRatings } from './data.mjs';
import { openApp, startStack } from './stack.mjs';

const skip = findChrome() ? false : 'Chrome/Chromium non trovato (imposta CHROME_BIN)';

async function until(fn, timeout = 15000, what = 'condizione') {
  const t0 = Date.now();
  let last;
  while (Date.now() - t0 < timeout) { last = await fn(); if (last) return last; await sleep(100); }
  throw new Error('Timeout: ' + what + ' (ultimo: ' + JSON.stringify(last)?.slice(0, 200) + ')');
}
const firstCardId = (p) => p.waitFor("document.querySelector('#obOut .card')?.dataset.id", 15000, 'card');
const visibility = (p) => p.eval("document.dispatchEvent(new Event('visibilitychange'));true");

describe('sincronizzazione', { skip }, () => {
  let browser;
  before(async () => { browser = await launch(); });
  after(async () => { await browser?.close(); });

  test('base: un voto arriva al server; offline resta in coda e parte al ritorno della rete', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      const id = await firstCardId(p);
      await p.click(`.card[data-id="${id}"] .stars button[data-star="5"]`);
      await until(async () => (await s.api.state()).ratings[id]?.stars === 5, 8000, 'voto sul server');
      await p.setOffline(true);
      const id2 = await p.eval(`document.querySelectorAll('#obOut .card')[1].dataset.id`);
      await p.click(`.card[data-id="${id2}"] .stars button[data-star="4"]`);
      await p.waitFor("document.getElementById('sync').classList.contains('on')", 8000, 'indicatore Non sincronizzato');
      assert.ok((await p.eval("localStorage.getItem('cinegusto_queue')")).includes(`"k":"${id2}"`), 'la modifica è salvata nella coda locale');
      await p.setOffline(false);
      await until(async () => (await s.api.state()).ratings[id2]?.stars === 4, 15000, 'voto offline arrivato');
      await p.waitFor("!document.getElementById('sync').classList.contains('on')", 8000, 'indicatore spento');
      assert.deepEqual(p.errors, []);
    } finally { await p.close(); await s.stop(); }
  });

  test('un backup con una voce non valida non blocca la sincronizzazione', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#impostazioni');
    try {
      const f = backupFile({ ratings: { '': { id: '', title: 'Vuoto', stars: 5, at: 1 }, ['x'.repeat(80)]: { id: 1, stars: 4, at: 1 }, 550: fakeRating(550, 5) } });
      await p.setFile('#importFile', f);
      await p.waitFor("document.getElementById('toast').textContent.startsWith('Importati')", 5000, 'toast importazione');
      await until(async () => (await s.api.state()).ratings['550'], 15000, 'il film valido importato arriva al server');
      // e la coda non resta bloccata: una modifica successiva arriva
      await p.eval("const s=document.getElementById('reg');s.value='FR';s.dispatchEvent(new Event('change',{bubbles:true}));true");
      await until(async () => (await s.api.state()).settings.region === 'FR', 15000, 'modifica successiva arrivata');
    } finally { await p.close(); await s.stop(); }
  });

  test('una coda locale con operazioni rifiutate dal server (salvata da una versione precedente) non blocca le altre', async () => {
    const s = await startStack();
    const queue = [{ c: 'ratings', k: '', v: { id: 0, stars: 5 } }, { c: 'watch', k: '603', v: { id: 603, title: 'Matrix', at: 1 } },
      { c: 'altro', k: '1', v: 1 }, { c: 'dismissed', k: '42', v: 1 }];
    const p = await openApp(browser, s, '#impostazioni', { localStorage: [['cinegusto_queue', JSON.stringify(queue)]] });
    try {
      const st = await until(async () => { const st = await s.api.state(); return st.watch['603'] && st.dismissed['42'] && st; }, 15000, 'operazioni valide arrivate');
      assert.equal(st.watch['603'].title, 'Matrix');
      await until(async () => p.eval("localStorage.getItem('cinegusto_queue')==='[]'"), 5000, 'coda svuotata');
      await p.waitFor("!document.getElementById('sync').classList.contains('on')", 5000, 'sincronizzato');
    } finally { await p.close(); await s.stop(); }
  });

  test('importare un backup voluminoso (1200 voti, oltre 4 MB, e 6000 scartati) arriva tutto al server', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#impostazioni');
    try {
      const dismissed = {};
      for (let i = 0; i < 6000; i++) dismissed[900000 + i] = 1;
      const f = backupFile({ ratings: manyRatings(1200), dismissed });
      await p.setFile('#importFile', f);
      await p.waitFor("document.getElementById('toast').textContent.startsWith('Importati')", 10000, 'toast importazione');
      const st = await until(async () => { const st = await s.api.state(); return Object.keys(st.ratings).length === 1200 && Object.keys(st.dismissed).length === 6000 && st; }, 60000, 'tutti i dati sul server');
      assert.equal(Object.keys(st.ratings).length, 1200);
    } finally { await p.close(); await s.stop(); }
  });

  test('memoria del browser piena: avviso e nessuna copia vecchia della coda che annullerebbe modifiche più recenti', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      const id = await firstCardId(p);
      // riempie localStorage lasciando circa 300 KB liberi
      await p.eval("(()=>{let lo=0,hi=12e6;while(hi-lo>10000){const m=(lo+hi)>>1;try{localStorage.setItem('riempitivo','x'.repeat(m));lo=m}catch(e){hi=m}}localStorage.setItem('riempitivo','x'.repeat(Math.max(0,lo-300000)));return lo})()");
      await p.setOffline(true);
      await p.click(`.card[data-id="${id}"] .stars button[data-star="5"]`);
      await until(async () => p.eval(`(localStorage.getItem('cinegusto_queue')||'').includes('"k":"${id}"')`), 5000, 'voto in coda');
      await p.eval("location.hash='#impostazioni';true");
      await p.waitFor("document.getElementById('imp')", 5000, 'impostazioni');
      await p.setFile('#importFile', backupFile({ ratings: manyRatings(300) })); // circa 1,4 MB: la coda non entra più
      await p.waitFor("/memoria/i.test(document.getElementById('toast').textContent)", 5000, 'avviso di memoria piena');
      assert.equal(await p.eval("localStorage.getItem('cinegusto_queue')"), null, 'la copia vecchia della coda (solo il primo voto) non deve restare');
      await p.setOffline(false);
      await until(async () => Object.keys((await s.api.state()).ratings).length === 301, 20000, 'tutto sincronizzato al ritorno della rete');
      await until(async () => p.eval("localStorage.getItem('cinegusto_queue')==='[]'"), 5000, 'coda di nuovo salvata');
    } finally { await p.close(); await s.stop(); }
  });

  test('un voto dato mentre arriva un aggiornamento dal server non va perso', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      const id = await firstCardId(p);
      await s.api.ops([{ c: 'dismissed', k: '999999', v: 1 }]); // un altro dispositivo cambia qualcosa
      const h = await p.hold(/\/api\/state/);
      await visibility(p);
      await until(() => h.held.length === 1, 5000, 'GET /api/state trattenuta');
      await p.click(`.card[data-id="${id}"] .stars button[data-star="4"]`);
      await h.release(); await h.stop();
      await until(async () => (await s.api.state()).ratings[id]?.stars === 4, 8000, 'il voto deve arrivare al server');
      assert.equal(await p.eval(`backup().ratings[${id}]?.stars`), 4);
      assert.equal(await p.eval(`backup().dismissed[999999]`), 1, 'e la modifica dell\'altro dispositivo è visibile');
    } finally { await p.close(); await s.stop(); }
  });

  test('una risposta di /api/state più vecchia di un invio già confermato non annulla la modifica', async () => {
    const s = await startStack();
    const p = await openApp(browser, s);
    try {
      const id = await firstCardId(p);
      await s.api.ops([{ c: 'dismissed', k: '999998', v: 1 }]);
      const h = await p.hold(/\/api\/state/);
      await visibility(p);
      await until(() => h.held.length === 1, 5000, 'GET /api/state trattenuta');
      const sent = p.requests.length;
      await p.click(`.card[data-id="${id}"] .stars button[data-star="3"]`);
      await until(async () => (await s.api.state()).ratings[id]?.stars === 3, 8000, 'invio confermato dal server');
      await until(() => p.requests.slice(sent).some((r) => r.url.endsWith('/api/ops')), 3000, 'POST /api/ops');
      await sleep(300);
      await h.release(); await h.stop();
      await sleep(600);
      assert.equal(await p.eval(`backup().ratings[${id}]?.stars`), 3, 'il voto resta anche sul dispositivo');
    } finally { await p.close(); await s.stop(); }
  });

  test('due dispositivi: le modifiche dell\'altro arrivano anche se nel frattempo ho scritto io', async () => {
    const s = await startStack();
    const A = await openApp(browser, s);
    try {
      const id = await firstCardId(A);
      // "B" aggiunge un film alla lista
      await s.api.ops([{ c: 'watch', k: '603', v: { id: 603, title: 'Matrix', date: '1999-03-31', poster: '', g: [], at: 1 } }]);
      // A vota (il server applica dopo la modifica di B)
      await A.click(`.card[data-id="${id}"] .stars button[data-star="5"]`);
      await until(async () => (await s.api.state()).ratings[id], 8000, 'voto di A sul server');
      await sleep(300);
      await visibility(A);
      await A.waitFor("backup().watch['603']?.title==='Matrix'", 5000, 'A vede la modifica di B');
    } finally { await A.close(); await s.stop(); }
  });

  test('cambiare paese nelle Impostazioni dopo un aggiornamento dal server viene salvato', async () => {
    const s = await startStack();
    const p = await openApp(browser, s, '#impostazioni');
    try {
      await p.waitFor("document.querySelectorAll('.pbtn').length>0", 10000, 'piattaforme');
      await sleep(500);
      await s.api.ops([{ c: 'dismissed', k: '1', v: 1 }]);
      await visibility(p);
      await until(async () => p.eval('backup().dismissed[1]===1'), 5000, 'aggiornamento ricevuto');
      await p.eval("const s=document.getElementById('reg');s.value='FR';s.dispatchEvent(new Event('change',{bubbles:true}));true");
      await until(async () => (await s.api.state()).settings.region === 'FR', 8000, 'paese salvato sul server');
    } finally { await p.close(); await s.stop(); }
  });

  test('riavvio dell\'app: le impostazioni sul server non vengono sovrascritte dai valori predefiniti', async () => {
    const s = await startStack();
    // impostazioni "scelte dall'utente" già sul server (es. da un altro dispositivo)
    await s.api.ops([
      { c: 'settings', k: 'region', v: 'CH' },
      { c: 'settings', k: 'providers', v: [986, 337] },
      { c: 'settings', k: 'onlyMine', v: true },
      { c: 'settings', k: 'provInit', v: true },
    ]);
    const p = await openApp(browser, s); // pagina nuova = riavvio dell'app, coda locale vuota
    try {
      await firstCardId(p);
      await p.waitFor("!document.getElementById('sync').classList.contains('on')", 8000, 'sincronizzato');
      await sleep(300); // margine per un eventuale invio improprio all'avvio
      const st = await s.api.state();
      assert.equal(st.settings.region, 'CH', 'la regione scelta non va persa al riavvio');
      assert.deepEqual(st.settings.providers, [986, 337], 'le piattaforme scelte non tornano ai valori predefiniti');
      assert.equal(st.settings.provInit, true, 'provInit non deve tornare false (rilancerebbe le piattaforme predefinite)');
    } finally { await p.close(); await s.stop(); }
  });
});
