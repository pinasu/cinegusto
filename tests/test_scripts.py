# -*- coding: utf-8 -*-
"""Test degli script di installazione e del servizio (unittest, solo libreria standard).

install.sh e uninstall.sh NON vengono mai eseguiti: modificano un sistema reale.
Si controllano la sintassi (bash -n), i fine riga e alcuni blocchi di install.sh
estratti dal file ed eseguiti da soli in cartelle temporanee (senza systemctl).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import ROOT  # noqa: E402

INSTALL = os.path.join(ROOT, "install.sh")
UNINSTALL = os.path.join(ROOT, "uninstall.sh")
SERVICE = os.path.join(ROOT, "deploy", "cinegusto.service")
DROPIN = os.path.join(ROOT, "deploy", "cinegusto-protezioni.conf")
BASH = shutil.which("bash")


def read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


def block(start, end):
    """Testo di install.sh da `start` (incluso) a `end` (escluso)."""
    s = read(INSTALL)
    a = s.index(start)
    return s[a:s.index(end, a)]


def run_bash(script, **env):
    e = {"PATH": os.environ.get("PATH", "")}
    e.update(env)
    return subprocess.run([BASH, "-c", "set -euo pipefail\n" + script], env=e,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)


@unittest.skipUnless(BASH, "bash non disponibile")
class TestScript(unittest.TestCase):
    def test_sintassi(self):
        for path in (INSTALL, UNINSTALL):
            r = subprocess.run([BASH, "-n", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_fine_riga_lf(self):
        for path in (INSTALL, UNINSTALL, SERVICE, DROPIN, os.path.join(ROOT, ".env.example"), os.path.join(ROOT, "server", "server.py")):
            with open(path, "rb") as f:
                self.assertNotIn(b"\r", f.read(), path)

    def test_gitattributes_tiene_lf(self):
        ga = read(os.path.join(ROOT, ".gitattributes"))
        for pat in ("*.sh", "*.service", "*.py", ".env*"):
            self.assertRegex(ga, r"(?m)^%s\s.*eol=lf" % pat.replace(".", r"\.").replace("*", r"\*"), pat)

    def test_dopo_il_riavvio_senza_port_nel_env(self):
        """Con .env senza PORT (o HOST) lo script deve arrivare al controllo di avvio."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, ".env"), "w") as f:
            f.write("APP_PASSWORD=x\nTMDB_KEY=\n")
        code = block("systemctl restart cinegusto\n", 'printf "== Attendo l\'avvio"').replace("systemctl restart cinegusto\n", "")
        r = run_bash(code + '\necho "porta=$PORT_VAL controllo=$CHECK_HOST"\n', DEST=d)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertIn("porta=8080 controllo=127.0.0.1", r.stdout.decode())
        with open(os.path.join(d, ".env"), "a") as f:
            f.write("PORT=9090\nHOST=192.168.1.20\n")
        r = run_bash(code + '\necho "porta=$PORT_VAL controllo=$CHECK_HOST"\n', DEST=d)
        self.assertIn("porta=9090 controllo=192.168.1.20", r.stdout.decode())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "da root i permessi non fanno fallire la copia")
    def test_copia_interrotta_lascia_intatta_la_versione_installata(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src, dest = os.path.join(d, "src"), os.path.join(d, "dest")
        for base, tag in ((src, "nuova"), (dest, "vecchia")):
            for sub in ("server", "public"):
                os.makedirs(os.path.join(base, sub))
                with open(os.path.join(base, sub, "file.txt"), "w") as f:
                    f.write(tag)
        open(os.path.join(src, ".env.example"), "w").close()
        bad = os.path.join(src, "public", "illeggibile.txt")
        open(bad, "w").close()
        os.chmod(bad, 0)                       # la copia fallisce a metà
        self.addCleanup(os.chmod, bad, 0o644)
        # "echo COPIA-OK": il blocco finisce con  [ -f README.md ] && cp ...  (stato 1 senza README)
        code = block('echo "== Copio i file in $DEST', 'if [ -f "$DEST/.env" ]') + "\necho COPIA-OK\n"
        r = run_bash(code, SRC=src, DEST=dest)
        self.assertNotEqual(r.returncode, 0)
        for sub in ("server", "public"):
            with open(os.path.join(dest, sub, "file.txt")) as f:
                self.assertEqual(f.read(), "vecchia", sub + ": la versione installata deve restare intatta")
        self.assertEqual([x for x in os.listdir(dest) if x.startswith(".aggiornamento")], [], "cartella temporanea rimossa")
        # senza errori l'aggiornamento avviene
        os.chmod(bad, 0o644)
        r = run_bash(code, SRC=src, DEST=dest)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertIn("COPIA-OK", r.stdout.decode())
        for sub in ("server", "public"):
            with open(os.path.join(dest, sub, "file.txt")) as f:
                self.assertEqual(f.read(), "nuova")
        self.assertEqual(sorted(os.listdir(dest)), [".env.example", "data", "public", "server"])

    def test_interruzione_tra_le_rinomine_ripristina_la_versione_installata(self):
        """Se lo script si ferma dopo aver spostato la versione vecchia ma prima di mettere
        al suo posto la nuova, la cartella non deve restare vuota."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src, dest = os.path.join(d, "src"), os.path.join(d, "dest")
        for base, tag in ((src, "nuova"), (dest, "vecchia")):
            for sub in ("server", "public"):
                os.makedirs(os.path.join(base, sub))
                with open(os.path.join(base, sub, "file.txt"), "w") as f:
                    f.write(tag)
        open(os.path.join(src, ".env.example"), "w").close()
        os.makedirs(os.path.join(dest, ".aggiornamento.resto"))   # resto di un'esecuzione uccisa
        code = block('echo "== Copio i file in $DEST', 'if [ -f "$DEST/.env" ]')
        # simula l'interruzione: il secondo mv verso $DEST fallisce
        code = code.replace('    mv "$NEW/$d" "$DEST/$d"\n', '    [ "$d" = public ] && exit 1\n    mv "$NEW/$d" "$DEST/$d"\n')
        r = run_bash(code, SRC=src, DEST=dest)
        self.assertNotEqual(r.returncode, 0)
        with open(os.path.join(dest, "server", "file.txt")) as f:
            self.assertEqual(f.read(), "nuova")
        with open(os.path.join(dest, "public", "file.txt")) as f:
            self.assertEqual(f.read(), "vecchia", "la versione installata di public/ va rimessa a posto")
        self.assertEqual(sorted(os.listdir(dest)), ["data", "public", "server"])

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze non disponibile")
    def test_servizio_valido(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        unit = os.path.join(d, "cinegusto.service")
        shutil.copyfile(SERVICE, unit)
        os.chmod(unit, 0o644)
        r = subprocess.run(["systemd-analyze", "verify", unit], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertNotIn("Unknown", r.stdout.decode())

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze non disponibile")
    def test_protezioni_facoltative_valide(self):
        """DEP-05: il file aggiuntivo, unito al servizio, è accettato da systemd senza
        direttive sconosciute (la prova vera resta sul Raspberry)."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        extra = read(DROPIN).split("[Service]\n", 1)[1]
        unit = os.path.join(d, "cinegusto.service")
        with open(unit, "w") as f:
            f.write(read(SERVICE).replace("\n[Install]", "\n" + extra + "\n[Install]"))
        os.chmod(unit, 0o644)
        r = subprocess.run(["systemd-analyze", "verify", unit], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("Unknown", out)
        self.assertNotIn("Invalid", out)
        self.assertIn("UMask=0077", extra)
        self.assertNotIn("cinegusto-protezioni", read(INSTALL), "deve restare facoltativo")


# ---------------------------------------------------------------------------
# DEP-08: uninstall.sh --tutto salva dati e configurazione prima di cancellare
# ---------------------------------------------------------------------------
HOME_LOOKUP = 'getent passwd "${SUDO_USER:-root}" | cut -d: -f6'


def tutto_block():
    s = read(UNINSTALL)
    a = s.index('if [ "${1:-}" = "--tutto" ]; then\n')
    body = s[a:s.index("\nelse\n", a)] + "\nfi\n"
    return body.replace('"${1:-}"', '"--tutto"')


@unittest.skipUnless(BASH, "bash non disponibile")
class TestDisinstallaTutto(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.dest = os.path.join(self.d, "opt")
        self.home = os.path.join(self.d, "home")
        os.makedirs(os.path.join(self.dest, "data", "backups"))
        os.makedirs(self.home)
        with open(os.path.join(self.dest, "data", "state.json"), "w") as f:
            f.write('{"rev": 3}')
        with open(os.path.join(self.dest, ".env"), "w") as f:
            f.write("APP_PASSWORD=finta\n")

    def run_block(self, home):
        code = tutto_block()
        self.assertIn(HOME_LOOKUP, code)
        return run_bash(code.replace(HOME_LOOKUP, 'echo "$CASA"'), DEST=self.dest, CASA=home)

    def test_copia_prima_di_cancellare(self):
        import tarfile
        r = self.run_block(self.home)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertFalse(os.path.exists(self.dest))
        files = [f for f in os.listdir(self.home) if f.startswith("cinegusto-dati-") and f.endswith(".tar.gz")]
        self.assertEqual(len(files), 1, files)
        path = os.path.join(self.home, files[0])
        self.assertEqual(os.stat(path).st_mode & 0o077, 0, "la copia contiene la password: solo il proprietario")
        with tarfile.open(path) as t:
            names = t.getnames()
            self.assertIn("data/state.json", names)
            self.assertIn(".env", names)
            self.assertEqual(t.extractfile("data/state.json").read(), b'{"rev": 3}')
        self.assertIn(files[0], r.stdout.decode())

    def test_se_la_copia_fallisce_non_cancella_nulla(self):
        r = self.run_block(os.path.join(self.d, "non-esiste"))
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "data", "state.json")))
        self.assertIn("non cancello nulla", r.stdout.decode())

    def test_senza_dati_cancella_senza_copia(self):
        shutil.rmtree(os.path.join(self.dest, "data"))
        os.remove(os.path.join(self.dest, ".env"))
        r = self.run_block(self.home)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertFalse(os.path.exists(self.dest))
        self.assertEqual(os.listdir(self.home), [])


if __name__ == "__main__":
    unittest.main()
