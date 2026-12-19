// Finto Gemini per i test nel browser (tests/fake_gemini.py come processo a parte).
import { spawn } from 'node:child_process';
import net from 'node:net';
import { join } from 'node:path';
import { sleep } from './cdp.mjs';
import { ROOT } from './stack.mjs';

export const FAKE_GEMINI_KEY = 'AIzaFAKE-chiave-di-prova-0123456789';
export const SUGGESTED = [7001, 7002, 7003, 7004, 7005];
const PY = process.env.PYTHON || 'python3';

const freePort = () => new Promise((r) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });

export async function startGemini() {
  const port = await freePort();
  const proc = spawn(PY, [join(ROOT, 'tests', 'fake_gemini.py'), '--port', String(port)], { stdio: 'ignore' });
  for (let i = 0; i < 100; i++) {
    try { await fetch(`http://127.0.0.1:${port}/x`); break; } catch (e) { await sleep(50); }
  }
  const base = `http://127.0.0.1:${port}/v1beta`;
  return {
    base, port, stop: () => proc.kill('SIGTERM'),
    // variabili per startStack: Gemini attivo, controllo dei consigli ogni secondo
    env: { GEMINI_KEY: FAKE_GEMINI_KEY, GEMINI_API_BASE: base, RECS_CHECK_SECONDS: '1' },
    force: (...st) => fetch(`http://127.0.0.1:${port}/__control/force?statuses=${st.join(',')}`),
  };
}
