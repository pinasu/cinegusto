// Dati sintetici per i test: voti con la stessa forma che salva l'app (rate() + compact()).
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const W = 'amore notte segreto viaggio città guerra fratello destino ombra memoria tempo isola fuga verità'.split(' ');

function rnd(seed) {
  let s = seed % 2147483647; if (s <= 0) s += 2147483646;
  return () => (s = (s * 16807) % 2147483647) / 2147483647;
}

export function slim(id, r) {
  return { id, title: 'Film ' + id + ' ' + W[Math.floor(r() * W.length)], date: `${1960 + Math.floor(r() * 60)}-05-12`,
    poster: `/p${id}.jpg`, g: [28, 18], va: +(5 + r() * 3).toFixed(1), vc: Math.floor(r() * 20000) };
}

// Voce di "ratings" realistica (circa 4,7 KB in JSON con withD)
export function fakeRating(id, stars = 4, withD = true) {
  const r = rnd(id);
  const o = { id, title: 'Film ' + id, date: '2001-01-01', poster: `/p${id}.jpg`, g: [18, 53], stars, at: 1700000000000 + id };
  if (withD) {
    o.d = { g: [18, 53], kw: Array.from({ length: 20 }, (_, i) => [id * 100 + i, 'tema ' + W[i % W.length] + ' ' + i]),
      dir: [[id + 7, 'Regista ' + id]], cast: Array.from({ length: 6 }, (_, i) => [id * 10 + i, 'Attore ' + i]),
      rec: Array.from({ length: 20 }, (_, i) => slim(id * 1000 + i, r)), sim: Array.from({ length: 12 }, (_, i) => slim(id * 1000 + 500 + i, r)), rt: 120 };
  }
  return o;
}

export function manyRatings(n, { start = 1000, withD = true } = {}) {
  const out = {};
  for (let i = 0; i < n; i++) { const id = start + i * 3; out[id] = fakeRating(id, 1 + (i % 5), withD); }
  return out;
}

// Scrive un file di backup nel formato esportato dall'app e ne restituisce il percorso
export function backupFile(parts) {
  const d = mkdtempSync(join(tmpdir(), 'cg-bk-'));
  const f = join(d, 'cinegusto-backup.json');
  const obj = { app: 'CineGusto', v: 1, exported: new Date().toISOString(), settings: parts.settings,
    ratings: parts.ratings || {}, watch: parts.watch || {}, dismissed: parts.dismissed || {}, ...(parts.raw || {}) };
  writeFileSync(f, JSON.stringify(obj));
  return f;
}
