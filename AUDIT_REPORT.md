# CineGusto — rapporto di audit e ottimizzazione

- **Ramo**: `audit/ottimizzazione`, partito dal commit `d603068` (stato del progetto prima dell'audit).
- **Data**: 17 dicembre 2026.
- **Tutte le modifiche**: `git log --oneline d603068..audit/ottimizzazione` e `git diff d603068..audit/ottimizzazione`.

---

## 1. Sintesi audit

### Esito

- **41 problemi confermati** e riprodotti: 6 di priorità Alta, 21 Media, 14 Bassa.
- **40 corretti**, ciascuno con commit e test. **1 proposto** (DEP-05): le protezioni aggiuntive del servizio sono in un file facoltativo da attivare e provare sul Raspberry (§4.2).
- **Due giri.** Nel primo ho corretto 36 problemi e lasciato 5 decisioni a te. Dopo la tua risposta ("Prosegui con le modifiche") ho applicato le opzioni raccomandate del §4: SEC-04, UI-11, UI-12, DEP-08, il file facoltativo di DEP-05 e il workflow di CI.
- **Test automatici**: 57 test Python e 22 test nel browser. Sul codice originale ne falliscono 38 e 20, cioè quelli che documentano i problemi. Sul codice attuale passano tutti, con Python 3.12 e 3.11.
- **Compatibilità**:
  - endpoint, risposte, struttura di `state.json` e `config.json`, formato del backup esportato, chiavi di localStorage, indirizzi `#…` e variabili d'ambiente invariati;
  - i dati e i backup della versione precedente vengono letti senza conversioni;
  - le code di modifiche salvate sui dispositivi dalla versione precedente vengono inviate normalmente.
- **Risorse** (misure sul PC):
  - memoria del server dopo un carico tipico: da 56,8 a 43,4 MB;
  - CPU del server nello stesso carico: da 1,34 a 0,37 s;
  - dati scaricati da TMDB: da 34 a 2,6 MB per 150 schede;
  - memoria JavaScript del browser: da 14,6 a 8,3 MB;
  - pagina compressa: da 21,6 a 25,9 KB (+4,3 KB, vedi §4.7);
  - il secondo giro costa circa 0,2 MB di memoria a riposo e nulla sotto carico (§3.1).

### Assunzioni

1. **Il README è la specifica.** Sul motore dei consigli README e codice non coincidevano. Ho tenuto il codice, con pesi e ordinamento invariati: id, punteggi e motivazioni sono identici prima e dopo. Ho corretto il README (ENG-01).
2. **Python 3.7.** Su questo PC non c'è un interprete 3.7 e non ho scaricato eseguibili da altre fonti. La compatibilità è verificata in due modi:
   - analisi statica, con `ast.parse(..., feature_version=(3, 7))` su server e test e ricerca di funzioni introdotte dopo la 3.7 (test `TestCompatibilita`);
   - esecuzione con Python 3.11 e 3.12.
3. **Misure.** Sono fatte sul PC (Intel i7-1255U, Ubuntu in WSL2). Per il Raspberry Pi 1 B+ do solo stime, sempre indicate come tali (§3.3).
4. **TMDB reale mai contattato.** Un finto server TMDB locale (`tests/fake_tmdb.py`) riproduce struttura e dimensioni delle risposte, compresi cast, troupe e 40 paesi di disponibilità.
5. **`.env` e la cartella `data/` reale mai letti né usati.** I test usano una cartella dati temporanea, la password fittizia `password-di-prova` e `TMDB_API_BASE` puntato al finto server.
6. **Nel dubbio, la scelta più conservativa** (primo giro):
   - nessuna nuova variabile d'ambiente;
   - nessuna modifica al servizio systemd che non potessi provare sul Raspberry;
   - nessun cambiamento di aspetto, salvo i colori del testo sotto il contrasto minimo WCAG di 4,5:1 (UI-10). I colori delle stelle, elemento grafico caratterizzante, erano lasciati alla tua decisione (UI-11).
7. **Dati illeggibili all'avvio** (permessi, scheda SD): il server ora **non parte**, invece di ripartire vuoto e sovrascrivere i dati veri. systemd ritenta ogni 5 secondi, quindi riparte da solo appena il problema è risolto. Il costo di questi tentativi sul Pi 1 è discusso in §4.2.
8. **Messaggi nuovi** (avvisi nell'app, righe di log) in italiano, nello stile di quelli esistenti.
9. **Numeri di riga.** Nella tabella `File:riga` si riferisce al **codice originale** (`git show d603068:<file>`). Per i problemi del secondo giro è indicata anche la riga prima della correzione.
10. **"Prosegui con le modifiche"** l'ho inteso come: applica tutte le raccomandazioni del §4. Con due cautele:
    - **DEP-05**: le direttive systemd non si possono provare qui su DietPi/ARMv6, e una sbagliata impedirebbe l'avvio. Sono quindi in un file facoltativo (`deploy/cinegusto-protezioni.conf`) che `install.sh` non attiva. `cinegusto.service` è invariato, e i riavvii restano come sono (opzione A);
    - **CI**: il workflow è aggiunto anche se non so se usi GitHub. Altrove è un file inerte.
11. **SEC-04, nuova variabile `ALLOWED_HOSTS`**: è facoltativa e vuota per impostazione predefinita, e i nomi e i valori predefiniti delle variabili esistenti non cambiano. Chi apre l'app con l'IP, con `localhost` o con il nome del Raspberry (anche `.local`) non nota differenze. Chi usa un altro nome deve aggiungerlo: README §7 e §14.

### Tabella dei problemi

Priorità: **Alta** = perdita di dati, sicurezza, blocco del servizio o della sincronizzazione. **Media** = errori circoscritti, prestazioni, accessibilità. **Bassa** = coerenza e pulizia.

| ID | Priorità | Area | File:riga | Problema e impatto | Stato |
|---|---|---|---|---|---|
| SEC-01 | Alta | Sicurezza | index.html:283,370,374-382,553,662,693; server.py:397-400 | Id e locandine di un backup importato (o dello stato sincronizzato) finivano non escapati negli attributi HTML, e la CSP ammetteva script in linea. Un backup manomesso eseguiva codice nella pagina in tutte le sezioni, con accesso a dati e sessione (riprodotto). | Corretto (9720fba) |
| SYN-01 | Alta | Sincronizzazione | index.html:255-266,647-650; server.py:116-125,462-463 | Un'importazione grande (oltre 5000 operazioni o 4 MB) o con una sola voce non valida veniva rifiutata per intero (400) e ritentata ogni 8 s per sempre: da lì nessuna modifica arrivava più al Raspberry. Riprodotto: 1200 voti → 0 sul server; chiave vuota → coda bloccata. | Corretto (42ac77d) |
| DAT-01 | Alta | Dati | server.py:137-149,621-652 | Con un arresto (SIGTERM) durante un salvataggio periodico, il salvataggio finale veniva saltato: una modifica già confermata al dispositivo spariva al riavvio (rev 1 → rev 0, riprodotto con scrittura rallentata). | Corretto (1b944b3) |
| SYN-02 | Alta | Sincronizzazione | index.html:250-252,267-275 | Un voto dato mentre arrivava un aggiornamento dal server veniva perso: l'aggiornamento cancellava la modifica in attesa di invio. | Corretto (15850b5) |
| SYN-03 | Alta | Sincronizzazione | index.html:261,271 | La revisione veniva presa dalla risposta di `/api/ops`: se un altro dispositivo aveva scritto nel frattempo, le sue modifiche non comparivano (fino a un ricaricamento della pagina o a una modifica successiva). | Corretto (15850b5) |
| SRV-03 | Alta | Dati / avvio | server.py:77-89,105-109,171,184-190 | `state.json` o `config.json` con contenuto inatteso (`[]`, `"rev": null`, …) mandavano in crash il server a ogni avvio (servizio fermo). Un errore di lettura (permessi, scheda SD) faceva ripartire con dati vuoti: il file veniva messo da parte come `.corrupt` o, se nemmeno questo riusciva, sovrascritto al primo salvataggio. | Corretto (b7d49ea) |
| SYN-04 | Media | Sincronizzazione | index.html:267-275 | Una risposta di `/api/state` partita prima di un invio confermato annullava sul dispositivo la modifica appena fatta. | Corretto (15850b5) |
| SYN-05 | Media | Sincronizzazione | index.html:249 | Con la memoria del browser piena l'errore veniva ignorato: coda non salvata, nessun avviso, modifiche perse chiudendo la pagina. Una copia vecchia della coda poteva poi annullare modifiche più recenti. | Corretto (6cc4df0) |
| SRV-02 | Media | Server HTTP | server.py:540-583,457-464 | Con il keep-alive, le risposte date senza leggere il corpo (401, 403, 404, 400, login senza password) lasciavano il corpo nella connessione: la richiesta successiva riceveva 400. | Corretto (0e81c1b) |
| SRV-04 | Media | Server HTTP | server.py:406-408 | Nessun timeout: ogni connessione ferma (telefono in standby, client lento) occupava un thread per sempre (40 connessioni mute → 42 thread ancora dopo 70 s). | Corretto (0e81c1b) |
| SRV-06 | Media | Server HTTP | server.py:442-449 | `SimpleCookie` scartava l'intera intestazione Cookie se un'altra app sullo stesso indirizzo (porta diversa) usava cookie con JSON, spazi o virgolette: utente scollegato senza motivo (4 casi su 5 riprodotti). | Corretto (6722cd4) |
| SRV-07 | Media | Server / prestazioni | server.py:321-363,420-435 | Il proxy chiedeva a TMDB risposte non compresse, le teneva così in cache e le ricomprimeva a ogni richiesta. La cache di 16 MB si saturava con poche schede (300 richieste a TMDB per 150 schede) e si sprecava CPU, la risorsa più scarsa del Pi 1. | Corretto (dcaefae) |
| DAT-02 | Media | Dati | server.py:143-161 | Backup giornaliero copiato in modo non atomico: a disco pieno restava un backup a metà, considerato quello del giorno. Un errore nel backup segnava inoltre lo stato come da riscrivere. | Corretto (a58c480) |
| DAT-03 | Media | Dati | server.py:67-74 | Nessun fsync della cartella dopo la rinomina: dopo un'interruzione di corrente la rinomina poteva non risultare e tornava la versione precedente del file. | Corretto (a58c480) |
| UI-01 | Media | Interfaccia | index.html:460-462,496-497,505-529,666-697 | Risposte arrivate fuori ordine (ricerca dell'avvio guidato, temi, Esplora, scheda film): una risposta vecchia sostituiva quella nuova, e si vedevano il film o i risultati sbagliati. | Corretto (38ba45d) |
| UI-02 | Media | Interfaccia | index.html:409-416 | Per te: cambiando filtro durante il calcolo venivano mostrati e memorizzati consigli calcolati con le impostazioni vecchie. | Corretto (38ba45d) |
| UI-03 | Media | Interfaccia | index.html:601,637 | Impostazioni: dopo un aggiornamento dal server il cambio di paese finiva su una copia superata delle impostazioni e andava perso. | Corretto (955909a) |
| UI-04 | Media | Accessibilità | index.html:205,666-698,714 | Scheda del film: il focus non entrava nella scheda, Tab ne usciva e alla chiusura il focus non tornava alla locandina. La finestra non aveva un nome per i lettori di schermo. | Corretto (7481c25) |
| UI-05 | Media | Accessibilità | index.html:190-211,370,422,457,474,544-546,624,688 | Stelle e filtri senza stato annunciato, sezione corrente non indicata, avvisi ed errori di accesso non annunciati, campi di ricerca senza etichetta. | Corretto (7481c25) |
| UI-07 | Media | Interfaccia | index.html:698,719-725 | Avvio guidato: chiudendo la scheda di un film la pagina veniva ridisegnata e la ricerca in corso spariva. | Corretto (38ba45d) |
| UI-08 | Media | Interfaccia / memoria | index.html:277,301-308 | Le schede TMDB complete restavano in memoria per sempre: +14 MB di memoria JavaScript per 150 film, pesante sui telefoni modesti. | Corretto (16ee8b5) |
| UI-09 | Media | Interfaccia / CSS | index.html:25-29,42,155,176,183 | Colori del tema definiti solo con `light-dark()`/`color-mix()`: su Safari prima della 17.5 (iOS 16-17.4), Chrome prima della 123 e Firefox prima della 120 la pagina restava senza colori, con intestazione e schermata di accesso trasparenti. | Corretto (ab3f4ac) |
| UI-10 | Media | Accessibilità | index.html:28,53,70,177 | Testo sotto il contrasto minimo di 4,5:1: messaggi di errore 3,6-4,0:1, sezione attiva sul telefono in tema scuro 3,6:1, tema attivo in Esplora 2,2:1. | Corretto (ab3f4ac) |
| UI-11 | Media | Accessibilità | index.html:28,103-104 (ora 28,110-111) | Stelle piene (oro) sullo sfondo chiaro a 1,5-1,8:1, stelle vuote a 1,3-1,5:1 in entrambi i temi: sotto il 3:1 richiesto per gli elementi grafici, e lo stato si distingue solo dal colore. Correzione: oro più scuro nel tema chiaro e stelle vuote più scure, solo per le stelle; il badge "voto" e gli avvisi restano come prima. | Corretto (b9fdba4) |
| SEC-04 | Media | Sicurezza | server.py:476,540 (ora 707,771) | Il server risponde a qualunque nome nell'intestazione Host. **Senza password**, un sito visitato da un dispositivo di casa potrebbe leggere e modificare i dati con la tecnica del DNS rebinding (verificato: `GET /api/state` e `POST /api/ops` con Host estraneo → 200). Con la password → 401. Correzione: si accettano solo IP, `localhost`, il nome del Raspberry (anche `.local`) e i nomi in `ALLOWED_HOSTS`; gli altri ricevono 400. | Corretto (39e4daf) |
| DEP-01 | Media | Script | install.sh:72 | Con un `.env` senza la riga `PORT`, `install.sh` usciva in silenzio (codice 1) subito dopo il riavvio del servizio, senza controllo di avvio né indirizzo. | Corretto (1bc8400) |
| DEP-02 | Media | Script | install.sh:39-44 | L'aggiornamento cancellava `server/` e `public/` prima di copiarli: un errore a metà (disco pieno, connessione SSH persa) lasciava l'app rotta. | Corretto (1bc8400) |
| SRV-05 | Bassa | Server HTTP | server.py:457-464,549-550,564-571 | Un corpo JSON valido ma diverso da un oggetto (es. `[]`) causava un 500 con traceback nel log. | Corretto (0e81c1b) |
| SEC-02 | Bassa | Sicurezza | server.py:52,338-341,532-533 | Con `TMDB_API_BASE` terminante con `\r` (file salvato da Windows) l'errore finiva nel log con l'indirizzo completo, **chiave TMDB compresa**. | Corretto (dcaefae) |
| SEC-03 | Bassa | Sicurezza | server.py:263-266,321-327 | `append_to_response` non controllato: tramite la scheda di un film il proxy inoltrava sottorisorse fuori dalla lista bianca. | Corretto (dcaefae) |
| SRV-08 | Bassa | Prestazioni | server.py:112-114,491-492 | `GET /api/state` riserializzava e ricomprimeva tutto lo stato a ogni richiesta (59 ms sul PC con 500 voti, secondi stimati sul Pi 1). | Corretto (1b5f4f3) |
| UI-06 | Bassa | Interfaccia | index.html:518-519,528 | Esplora: un errore su "Mostra altri" cancellava i risultati già mostrati; nella ricerca per affinità gli errori di TMDB apparivano come lista vuota. | Corretto (38ba45d) |
| ENG-01 | Bassa | Motore / README | index.html:337,340,435; README.md:276-281 | Il README descriveva il motore in modo diverso dal codice: simili con /20, somma dei generi su √n, qualità oltre 80 voti. Codice invariato, README corretto. | Corretto (49cd50b) |
| DEP-03 | Bassa | Script | install.sh:23-30; cinegusto.service:18 | `install.sh` controllava il `python3` del PATH, mentre il servizio usa `/usr/bin/python3`. | Corretto (1bc8400) |
| DEP-04 | Bassa | Script | install.sh:75 | Con `HOST` impostato a un indirizzo specifico, il controllo di avvio interrogava 127.0.0.1 e falliva sempre. | Corretto (1bc8400) |
| DEP-05 | Bassa | Servizio systemd | cinegusto.service:19-28 | Isolamento migliorabile, nessun limite di memoria, file dei dati creati leggibili da tutti gli utenti (umask 022: `secret.key` e `config.json` sono già 600), tentativi di riavvio senza fine se i dati non si leggono. Proposta: protezioni in un file facoltativo, da attivare sul Raspberry; riavvii invariati (opzione A). | Proposto (82666b9, §4.2) |
| DEP-06 | Bassa | Repository | `.gitattributes` assente | Con git per Windows (`core.autocrlf=true`) script e servizio sarebbero stati estratti con fine riga CRLF. | Corretto (4cc0b57) |
| DEP-07 | Bassa | Configurazione | .env.example:33 | Il modello non citava `SECURE_COOKIE` e `HOST`, documentate nel README. | Corretto (4cc0b57) |
| DOC-01 | Bassa | Documentazione | README.md:341,376 | `/api/ops` restituisce `{"ok":true,"rev":N}`, non `{"rev":N}`; l'attesa di 0,8 s vale solo per le prime 4 password errate. | Corretto (49cd50b) |
| UI-12 | Bassa | Interfaccia / CSS | index.html:29 (ora 30) | Regole `:root[data-theme=…]` mai usate: nessun codice imposta `data-theme`. Riga tolta. | Corretto (b9fdba4) |
| DEP-08 | Bassa | Script | uninstall.sh:11-13 | `uninstall.sh --tutto` cancella dati e configurazione senza conferma né copia di sicurezza. Il comportamento è documentato. Correzione: prima di cancellare salva `~/cinegusto-dati-….tar.gz` (permessi 600); se la copia non riesce non cancella nulla. | Corretto (12e1cf6) |

**Ipotesi scartate** (non confermate dalle prove):

- **Gara sui tentativi di accesso in parallelo.** 30 richieste simultanee danno 4 risposte 401 e 26 risposte 429: il limite regge.
- **Cookie con caratteri non ASCII → errore 500.** Non succede nel codice originale. Dopo SRV-06 un'espressione regolare (`TOKEN_RE`) impedisce che succeda con la nuova lettura dei cookie.

**Aree esaminate senza problemi**:

- **Protezione CSRF.** L'intestazione `X-CineGusto` è obbligatoria, il cookie è `SameSite=Strict` e il server non risponde a `OPTIONS`, quindi nessun preflight CORS viene accettato.
- **Cookie** `HttpOnly`, firma HMAC e confronto in tempo costante.
- **Chiave TMDB.** Non arriva mai al browser (verificato su `/api/me`, `/api/state` e nel log; una chiave inviata dal client viene ignorata), e `config.json` e `secret.key` hanno permessi 600.
- **Lock** su stato e cache.
- **Limiti** sul corpo delle richieste (4 MB) e sul numero di operazioni (5000).
- **Gestore di ultima istanza**, che registra l'errore nel log e risponde 500: è l'unico punto con `except Exception`.
- **Motore dei consigli**: pesi e ordinamento non toccati.
- **Solo libreria standard**, nessuna funzione successiva a Python 3.7.

---

## 2. File modificati

Diff completo dei file dell'app:

```bash
git diff d603068..audit/ottimizzazione -- server public install.sh uninstall.sh deploy .env.example .gitattributes .github README.md
```

Il diff di un singolo commit si vede con `git show <commit>`.

### `server/server.py`

- **Perché**: persistenza, avvio, HTTP, proxy TMDB, sicurezza.
- **ID e commit**:
  - DAT-01 (1b944b3);
  - SRV-03 (b7d49ea);
  - SEC-01 (9720fba, CSP);
  - SRV-02, SRV-04, SRV-05 (0e81c1b);
  - SRV-06 (6722cd4);
  - DAT-02, DAT-03 (a58c480);
  - SRV-07, SEC-02, SEC-03 (dcaefae);
  - SRV-08 (1b5f4f3);
  - SEC-04 (39e4daf).

Estratti significativi:

```python
# DAT-03: dopo la rinomina anche la cartella va resa permanente; il file temporaneo non resta in giro
        os.replace(tmp, path)
        done = True
    finally:
        if not done:
            ...os.remove(tmp)
    fsync_dir(os.path.dirname(path))

# SRV-03: file illeggibile -> non si parte (prima: si ripartiva vuoti e si sovrascriveva)
def stop_startup(path, e):
    log.error("Non riesco a leggere %s (%s): CineGusto non parte per non sovrascriverlo.", path, e)
    if isinstance(e, PermissionError) and hasattr(os, "getuid"):
        log.error("Soluzione: sudo chown -R %d:%d %s", os.getuid(), os.getgid(), DATA_DIR)
    raise SystemExit(1)

# DAT-01: un salvataggio alla volta; all'arresto si chiude lo stato (503 alle modifiche tardive) e si salva
    def close(self):
        with self.lock:
            self.closed = True
        self.flush()          # flush() prende flush_lock: attende quello periodico in corso

# SRV-02: con il keep-alive il corpo non letto viene scartato (o la connessione chiusa)
    def send_response(self, code, message=None):
        must_close = self.discard_body()
        BaseHTTPRequestHandler.send_response(self, code, message)
        if must_close:
            self.send_header("Connection", "close")

# SRV-07: risposte TMDB chieste e tenute in cache compresse
        headers = {"Accept": "application/json", "Accept-Encoding": "gzip", ...}

# SEC-01: lo script della pagina è autorizzato dalla sua impronta: 'unsafe-inline' viene ignorato
def page_csp(html):
    text = html.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    srcs = ["'sha256-%s'" % base64.b64encode(hashlib.sha256(js).digest()).decode("ascii")
            for js in INLINE_SCRIPT.findall(text)]
    return CSP % " ".join(srcs + ["'unsafe-inline'"])

# SEC-04: DNS rebinding. Il nome resta nell'intestazione Host: solo IP, nomi del Raspberry e ALLOWED_HOSTS
    def host_ok(self, path):
        raw = self.headers.get("Host")
        if not raw or "*" in ALLOWED_HOSTS:
            return True
        name = host_name(raw)
        if name is None or name in OWN_HOSTS or name in ALLOWED_HOSTS:
            return True
        ...  # una riga di log per nome (al massimo 100 nomi), poi 400 host_not_allowed
```

### `public/index.html`

- **Perché**: sicurezza dei dati importati, sincronizzazione, ordine delle risposte, accessibilità, memoria, CSS.
- **ID e commit**:
  - SEC-01 (9720fba);
  - SYN-01 (42ac77d);
  - SYN-02, SYN-03, SYN-04 (15850b5);
  - UI-03 (955909a);
  - SYN-05 (6cc4df0);
  - UI-01, UI-02, UI-06, UI-07 (38ba45d);
  - UI-04, UI-05 (7481c25);
  - UI-08 (16ee8b5);
  - UI-09, UI-10 (ab3f4ac);
  - UI-11, UI-12 (b9fdba4).

Estratti significativi:

```js
// SEC-01: solo percorsi di immagine validi; ogni id negli attributi passa da esc()
const img=(p,s='w342')=>typeof p==='string'&&/^\/[\w.-]+$/.test(p)?IMG+s+p:'';

// SYN-01: invio a pacchetti (max 500 operazioni / ~1 MB); un 400 divide il pacchetto
// fino a isolare l'operazione non valida, che viene scartata con un avviso
   if(r.status===400){if(n>1)lim=Math.ceil(n/2);else{QUEUE.splice(0,1);persistQ();dropped++;lim=MAXOPS}continue}

// SYN-03: la revisione resta valida solo se nessun altro ha scritto nel frattempo
   const j=await r.json();ACKS++;REV=j.rev===REV+1?j.rev:j.rev>REV?-1:REV;

// SYN-02, SYN-04: una risposta di /api/state superata da un invio confermato viene scartata,
// e le modifiche in attesa entrano in coda prima di sostituire lo stato
  if(ACKS!==a0)continue;
  commit();

// UI-08: in memoria solo i campi della scheda TMDB che l'app legge
 const d=trimDet(await api('/movie/'+id,{append_to_response:'credits,keywords,...'}));
```

```css
/* UI-09: stessi colori con prefers-color-scheme dove light-dark() non esiste */
@supports not (color:light-dark(#000,#fff)){ :root{--bg:#f4efe8; ...}
  @media(prefers-color-scheme:dark){:root{--bg:#10151b; ...}} }
/* UI-10: nuovo colore per il testo di errore, contrasto 4,9-7,6:1 */
--err:light-dark(#b42f28,#ff8178)
/* UI-11: variabili solo per le stelle (contrasto >= 3:1 in entrambi i temi), --gold resta per badge e avvisi */
--star:light-dark(#a87400,#f2b632);--star-off:light-dark(#8a8076,#6a7988)
/* UI-12: tolta  :root[data-theme=light]{…}:root[data-theme=dark]{…}  (mai attivata) */
```

### `install.sh`

- **Perché**: DEP-01, DEP-02, DEP-03, DEP-04 (commit 1bc8400). Fine riga LF mantenuti.

```bash
# DEP-01: una variabile assente in .env vale il predefinito, invece di far uscire lo script
env_val() { grep -E "^$1=" "$DEST/.env" | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true; }

# DEP-02: copia completa in una cartella temporanea, poi rinomine; in caso di errore si ripristina
  NEW="$(mktemp -d "$DEST/.aggiornamento.XXXXXX")"
  trap ripristina EXIT
  cp -r "$SRC/server" "$SRC/public" "$NEW/"
  for d in server public; do
    if [ -d "$DEST/$d" ]; then mv "$DEST/$d" "$NEW/$d.vecchia"; fi
    mv "$NEW/$d" "$DEST/$d"
  done
```

### `uninstall.sh`

- **Perché**: DEP-08 (commit 12e1cf6). Fine riga LF mantenuti; il comportamento senza `--tutto` è invariato.

```bash
  CASA="$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)"; CASA="${CASA:-/root}"
  COPIA="$CASA/cinegusto-dati-$(date +%Y-%m-%d-%H%M%S).tar.gz"
  ...
    if ! (umask 077; tar -czf "$COPIA" -C "$DEST" $COSA); then
      rm -f "$COPIA"
      echo "Non riesco a salvare la copia di sicurezza in $COPIA: non cancello nulla."
      exit 1
    fi
  rm -rf "$DEST"
```

### `deploy/cinegusto-protezioni.conf` (nuovo, facoltativo)

- **Perché**: DEP-05 (commit 82666b9). File aggiuntivo per `/etc/systemd/system/cinegusto.service.d/`, con `UMask=0077`, `MemoryMax=200M` e le protezioni del §4.2. `install.sh` non lo installa e `cinegusto.service` non è cambiato. Un test controlla con `systemd-analyze verify` che, unito al servizio, non contenga direttive sconosciute o valori non validi.

### `.github/workflows/test.yml` (nuovo)

- **Perché**: CI (commit dfec822). Test Python su 3.7 e 3.11, test nel browser e `shellcheck -S warning`. Si attiva solo se il progetto è su GitHub.

### `.env.example`

- **Perché**:
  - DEP-07 (commit 4cc0b57): aggiunte, commentate, `#SECURE_COOKIE=0` e `#HOST=0.0.0.0`;
  - SEC-04 (commit 39e4daf): aggiunta, commentata, `#ALLOWED_HOSTS=film.casa`.
- I valori predefiniti non cambiano.

### `.gitattributes` (nuovo)

- **Perché**: DEP-06 (commit 4cc0b57). Impone `eol=lf` per tutti i file di testo, in modo esplicito per `*.sh`, `*.service`, `*.py` e `.env*`. Le immagini sono trattate come binarie. Nessun file è cambiato: erano già tutti LF.

### `README.md`

- **Perché**: ENG-01, DOC-01, più i comportamenti nuovi (commit 49cd50b). Nel secondo giro: SEC-04, UI-11, DEP-05, DEP-08 e CI (commit 39e4daf, b9fdba4, 82666b9, 12e1cf6, dfec822).
- **Cosa è cambiato**:
  - formule del motore corrette;
  - risposta di `/api/ops` ed errori documentati;
  - tempi del blocco degli accessi;
  - avvio fermo su file illeggibili;
  - copie `.corrupt`;
  - BOM;
  - invio a pacchetti;
  - memoria del browser piena;
  - CSP con impronta;
  - proxy compresso;
  - accessibilità;
  - passi di `install.sh`;
  - nuove righe in "Risoluzione dei problemi";
  - dimensione della pagina (circa 26 KB);
  - secondo giro:
    - `ALLOWED_HOSTS` (§7, §10, §11, §12, §14, §15);
    - contrasto delle stelle;
    - protezioni facoltative del servizio (§1, §10, §13);
    - copia di sicurezza di `uninstall.sh --tutto` (§13);
    - workflow nell'elenco dei file.

### `tests/` (nuova cartella, solo per il PC)

- **Perché**: test di regressione. Il commit bb499ad li ha aggiunti prima delle correzioni; i commit dei singoli problemi li hanno estesi.
- **Contenuto**:
  - `test_server.py` e `test_scripts.py`: unittest, solo libreria standard;
  - `helpers.py` e `fake_tmdb.py`: server di prova e finto TMDB;
  - `measure.py`: misure di baseline;
  - `e2e/`: test nel browser con Node.js e Chrome, usati solo come strumento di sviluppo.

`install.sh` non copia questa cartella sul Raspberry.

### `AUDIT_REPORT.md` (nuovo)

Questo rapporto.

---

## 3. Verifica e deploy

### 3.1 Baseline e risultato (misure sul PC)

Ambiente:

- **PC**: Intel i7-1255U, Ubuntu in WSL2.
- **Python**: 3.12.3 (e 3.11.18).
- **Browser**: Node 25.9.0 e Chrome for Testing 159 senza interfaccia.

La colonna "Prima" usa il codice di `d603068` con gli stessi test e strumenti.

| Misura | Prima (`d603068`) | Dopo | Note |
|---|---|---|---|
| Test Python (57) | 19 superati, 38 falliti | 57 superati (Python 3.12 e 3.11) | i test falliti prima sono quelli che documentano i problemi |
| Test nel browser (22) | 2 superati, 20 falliti | 22 superati | i 2 superati prima sono controlli di non-regressione |
| Avvio fino a `/api/health` | 0,097 s | 0,095-0,099 s | mediana di 6 avvii, stesso disco |
| Memoria del server a riposo (RSS) | 23,8 MB | 24,1 MB | |
| Memoria dopo 500 voti + 150 schede TMDB | 56,8 MB | 43,4 MB | con Python 3.11 e 100 schede: 54,2 → 43,3 MB |
| CPU del server nello stesso carico | 1,34 s | 0,37 s | |
| Richieste a TMDB per 150 schede | 300 | 150 | prima la cache si svuotava da sola (SRV-07) |
| Dati scaricati da TMDB per 150 schede | 34,0 MB | 2,6 MB | ora con `Accept-Encoding: gzip` |
| CPU per 150 risposte servite dalla cache | 0,27 s | 0,06 s | niente ricompressione |
| `GET /api/state` con 500 voti (2,3 MB) | 59 ms a ogni richiesta | 57 ms la prima volta dopo una modifica, poi 1,2 ms | SRV-08 |
| `index.html` | 65.028 B (21.588 compressi) | 75.321 B (circa 25,9 KB compressi) | +4,3 KB trasferiti, vedi §4.7; il secondo giro aggiunge 62 B |
| Memoria JavaScript dopo i consigli su 150 film | 14,6 MB | 8,3 MB | UI-08 |
| `state.json` con 500 voti | 2.338.461 B | 2.338.461 B | stesso formato, byte identici |

**Secondo giro, rimisurato.** Nel frattempo il `python3` di sistema di questo PC è diventato 3.14.4, e i valori assoluti cambiano. Per questo ho rimisurato le tre versioni nelle stesse condizioni (Python 3.14.4, due ripetizioni ciascuna, valori quasi identici):

| Versione | Memoria a riposo | Memoria dopo il carico | CPU nel carico |
|---|---|---|---|
| Originale (`d603068`) | 27,5 MB | 61,6 MB | 1,08-1,11 s |
| Fine primo giro (`b195344`) | 28,0 MB | 48,2-48,4 MB | 0,40-0,41 s |
| Attuale | 28,1-28,2 MB | 48,3-48,4 MB | 0,43-0,48 s |

Il controllo dell'intestazione Host costa circa 0,2 MB a riposo (modulo `ipaddress`); sotto carico la differenza è dentro il rumore della misura.

Comandi usati (da Linux o WSL, nella cartella del progetto):

```bash
python3 -m unittest discover -s tests -v                       # test Python (circa 40 s)
PYTHON=python3 node --test --test-timeout=200000 tests/e2e/*.test.mjs   # test nel browser (Node >= 22 e Chrome/Chromium; se serve CHROME_BIN=/percorso/chrome)
python3 tests/measure.py --json misura.json                    # misure: 500 voti, 150 schede (--ratings, --tmdb)
python3 tests/measure.py --tmdb 100 --python /percorso/python3.11
```

Per ripetere la colonna "Prima", si lanciano gli stessi comandi in una copia del codice originale con i test attuali:

```bash
git worktree add ../cg-prima d603068 && cp -r tests ../cg-prima/
cd ../cg-prima
# stessi comandi di sopra; alla fine:
cd - && git worktree remove --force ../cg-prima
```

### 3.2 Confronto con la mappa dell'app (compatibilità)

| Elemento | Esito |
|---|---|
| Endpoint | Stessi percorsi. Nelle 24 prove della misura, stato, corpo, Content-Type e Cache-Control sono identici. Le uniche differenze sono di dimensione: `GET /api/state` vuoto ora è compresso (62 → 66 B, stesso contenuto) e `/api/tmdb/configuration` è compresso (139 → 113 B). Nuova risposta 503 `shutting_down` solo durante l'arresto. Nuova risposta 400 `host_not_allowed` solo per richieste rivolte a nomi non ammessi (SEC-04). |
| `state.json` e `config.json` | Stessa struttura. I file esistenti vengono letti (test `test_compatibilita_file_esistenti`). |
| Backup esportato dall'app | Funzione `backup()` identica (`app`, `v:1`, `exported`, `settings`, `ratings`, `watch`, `dismissed`). L'importazione accetta i backup di prima. |
| Backup giornalieri | Stesso nome e formato (`backups/state-AAAA-MM-GG.json`). |
| localStorage | Stesse chiavi (`cinegusto_recs`, `cinegusto_queue`), stesso formato. Una coda salvata dalla versione precedente viene inviata (test e2e). |
| Indirizzi `#…` | Invariati (`#per-te`, `#esplora`, `#visti`, `#da-vedere`, `#gusti`, `#impostazioni`). |
| Variabili d'ambiente | Stessi nomi e valori predefiniti (`TestConfigurazione`). Una sola variabile nuova e facoltativa, `ALLOWED_HOSTS`, vuota per impostazione predefinita. |
| Motore dei consigli | Con 150 voti: stessi film, stessi punteggi (6 decimali), stesse motivazioni, stesse card, stessa scheda film, stessi risultati in Esplora e stessa pagina Gusti prima e dopo UI-08. |

### 3.3 Stime per il Raspberry Pi 1 B+ (non misurate)

Su un Pi 1 B+ (ARMv6 a 700 MHz, un core) Python è in genere da 20 a 50 volte più lento di questo PC: è un ordine di grandezza preso da benchmark pubblici, non una misura. Con questa ipotesi:

- **Avvio**: invariato, qualche secondo come prima.
- **`GET /api/state` con 500 voti**: prima circa 1-3 s di CPU a ogni apertura dell'app su ogni dispositivo. Ora succede solo la prima volta dopo una modifica; le richieste successive costano circa 25-60 ms.
- **Risposte TMDB dalla cache**: prima circa 35-90 ms di CPU ciascuna, per via della ricompressione. Ora circa 8-20 ms.
- **Download da TMDB**: il 92% di dati in meno. Sul Pi 1, che decifra HTTPS senza accelerazione, è probabilmente il guadagno più grande quando si calcolano i consigli: secondi di CPU in meno.
- **Memoria**: su ARM a 32 bit i valori assoluti sono più bassi che sul PC; la riduzione dopo un carico (circa −13 MB sul PC) dovrebbe essere simile in proporzione.

### 3.4 Prove manuali (dopo l'aggiornamento)

| Prova | Come | Risultato atteso |
|---|---|---|
| Accesso | Apri `http://IP:8080`, inserisci una password sbagliata, poi quella giusta; ricarica la pagina. Ripeti usando solo la tastiera (Tab, Invio). | Messaggio "Password errata" dopo circa 1 s, poi l'app. Dopo il ricaricamento resti dentro. |
| Voto | Apri un film (clic sulla locandina), dai 4 stelle, premi Esc. | Il focus va sul pulsante di chiusura, Tab resta nella scheda, le stelle mostrano il voto, Esc chiude e il focus torna sulla locandina. Il film compare in Visti. |
| Lista | Nella scheda di un film premi "+ Da vedere", poi toglilo. | Compare e sparisce da Da vedere. |
| Ricerca | In Esplora scrivi un titolo, poi subito un altro. | Restano solo i risultati dell'ultima ricerca. In caso di errore su "Mostra altri" i risultati già mostrati restano. |
| Consigli | Apri Per te; mentre calcola, attiva o disattiva "Solo sulle mie piattaforme". | Consigli coerenti con il filtro finale. Percentuali e motivazioni come prima dell'aggiornamento. |
| Esportazione e importazione | Impostazioni → Esporta backup; poi importa lo stesso file e un backup fatto con la versione precedente. | Messaggio "Importati N film" in entrambi i casi. Un backup con voci rovinate dà "(N voci non valide ignorate)" e la sincronizzazione continua. |
| Uso offline | Metti il telefono in modalità aereo (o `sudo systemctl stop cinegusto`), vota un film, poi riattiva la rete (o `sudo systemctl start cinegusto`). | Compare "Non sincronizzato" in alto; entro circa 8 s dal ritorno della rete sparisce e il voto è sul Raspberry. |
| Due dispositivi insieme | Telefono e PC aperti: vota sul telefono, poi torna sulla scheda del PC; vota film diversi sui due quasi insieme. | Il voto del telefono compare sul PC senza ricaricare; entrambi i voti restano su tutti e due i dispositivi. |
| Riavvio | Vota e subito dopo `sudo systemctl restart cinegusto`. | Il voto c'è ancora dopo il riavvio. |
| Tema | Passa il telefono da tema chiaro a scuro. | Colori corretti in entrambi i temi, messaggi d'errore ben leggibili, stelle piene e vuote ben distinguibili (oro un po' più scuro nel tema chiaro). |
| Nome dell'indirizzo | Apri l'app con l'IP, poi con `http://NOME-HOST.local:8080` se usi avahi, poi con gli eventuali nomi tuoi (router, Pi-hole). | Con IP e `.local` funziona. Con un nome tuo che non hai messo in `ALLOWED_HOSTS` compare "Nome non riconosciuto": aggiungilo e riavvia. |

### 3.5 Aggiornare il Raspberry, passo per passo

1. **Backup**, sul Raspberry via SSH:

   ```bash
   sudo tar czf ~/cinegusto-backup-$(date +%F).tar.gz -C /opt/cinegusto data .env
   mv ~/cinegusto ~/cinegusto-prima      # tiene il pacchetto vecchio per un eventuale ritorno indietro
   ```

   Poi, da PowerShell sul PC: `scp dietpi@IP-DEL-RASPBERRY:~/cinegusto-backup-*.tar.gz .`
2. **Copia dal PC Windows**. Controlla di essere sul ramo giusto: `git branch --show-current` deve rispondere `audit/ottimizzazione`. Poi, da PowerShell:

   ```powershell
   cd $HOME\Documents\cinegusto
   scp -r .\cinegusto dietpi@IP-DEL-RASPBERRY:~/
   ```

   Arrivano anche `tests/` e `.git/`: non servono sul Raspberry ma non danno fastidio, e `install.sh` copia solo `server/` e `public/`.
3. **Installazione** sul Raspberry:

   ```bash
   cd ~/cinegusto && sudo bash install.sh
   ```

   L'ultima riga attesa è `CineGusto è attivo. Aprilo da un dispositivo della tua rete:  http://…:8080`.
4. **Controlli**:

   ```bash
   curl -s http://127.0.0.1:8080/api/health     # {"ok": true, "version": "1.0.0"}
   systemctl status cinegusto                   # active (running)
   journalctl -u cinegusto -n 50                # "in ascolto su …", nessun ERROR
   python3 --version                            # deve essere 3.7 o più recente
   ```

   **Importante (SEC-04):** se apri l'app con un nome diverso dall'IP, da `localhost` e da `NOME-HOST.local`, per esempio un nome impostato sul router o su Pi-hole, aggiungilo prima ad `ALLOWED_HOSTS` in `/opt/cinegusto/.env`, poi `sudo systemctl restart cinegusto`. Altrimenti quel nome riceve "Nome non riconosciuto". Il nome rifiutato compare nel log: `journalctl -u cinegusto | grep Rifiutata`.

   Ricarica la pagina su ogni dispositivo: la nuova versione arriva da sola alla prima apertura. Le modifiche ancora in coda sui dispositivi restano valide.
5. **Prove manuali** del §3.4.
   - **Facoltativo, protezioni aggiuntive (DEP-05).** Attivale solo dopo che le prove manuali sono andate bene: README §13, "Protezioni aggiuntive del servizio". Se il servizio non riparte, si tolgono con due comandi indicati nello stesso paragrafo.
6. **Facoltativo: test Python sul Raspberry** (verifica Python 3.7 e ARMv6; sul Pi 1 richiede qualche minuto): `cd ~/cinegusto && python3 -m unittest discover -s tests`. Usano porte e cartelle temporanee e non toccano il servizio né `/opt/cinegusto`. Sul Pi 1 un test con tempi stretti può fallire per lentezza: conta soprattutto che non ci siano errori di sintassi o di import.

**Ritorno alla versione precedente**:

- Il formato dei dati non è cambiato, quindi la versione vecchia legge anche i dati scritti dalla nuova. Basta: `cd ~/cinegusto-prima && sudo bash install.sh`.
- Se servisse anche ripristinare i dati:

  ```bash
  sudo systemctl stop cinegusto
  sudo tar xzf ~/cinegusto-backup-AAAA-MM-GG.tar.gz -C /opt/cinegusto
  sudo chown -R dietpi:dietpi /opt/cinegusto/data
  sudo systemctl start cinegusto
  ```

### 3.6 Non verificato

| Cosa | Perché | Come verificarlo |
|---|---|---|
| Esecuzione con Python 3.7 | Interprete non disponibile qui. Solo l'analisi statica (sintassi 3.7 e funzioni usate) è stata verificata. | Passo 6 del §3.5, oppure la CI del §4.6. |
| `shellcheck` | Non installato qui. Ho usato `bash -n`, la rilettura e l'esecuzione isolata dei blocchi di `install.sh` in `tests/test_scripts.py`. | `shellcheck install.sh uninstall.sh` (§4.6). |
| `install.sh` e `uninstall.sh` completi | Per istruzione non li ho eseguiti, perché modificano un sistema reale. | Passi 3-4 del §3.5. |
| Tempi e memoria sul Raspberry | Nessun accesso al Pi; le cifre del §3.3 sono stime. | `journalctl`, `systemctl status cinegusto` (memoria), tempi percepiti. |
| Servizio systemd su DietPi | `systemd-analyze verify` superato solo con systemd 255 del PC. | Passo 4 del §3.5. |
| Protezioni facoltative (DEP-05) su DietPi/ARMv6 | Accettate da `systemd-analyze verify` sul PC, mai avviate con quelle direttive. `MemoryMax` dipende dal kernel del Raspberry. | README §13, poi `systemd-analyze security cinegusto` e prove manuali. |
| `uninstall.sh --tutto` completo | Eseguito solo il blocco della copia, in cartelle temporanee (`TestDisinstallaTutto`); `getent` e `chown` sostituiti nel test. | Solo se un giorno disinstalli: la copia compare nella home. |
| Workflow di CI | Mai eseguito; YAML non validato con un parser (PyYAML non disponibile), solo riletto. | Alla prima esecuzione su GitHub. |
| `ALLOWED_HOSTS` con nomi reali | Provato con richieste HTTP con intestazione Host impostata a mano; i test nel browser usano `127.0.0.1`. Il nome del Raspberry è quello di `socket.gethostname()`. | Prova "Nome dell'indirizzo" del §3.4. |
| Interruzione di corrente reale | La sequenza fsync → rinomina → fsync della cartella è verificata con test sulle chiamate, non togliendo la corrente. | — |
| Safari, Firefox e browser vecchi | Test solo su Chrome 159. Le alternative CSS di UI-09 sono verificate simulando un browser senza `light-dark()`/`color-mix()`. | Aprire l'app su un iPhone con iOS 16-17.4, se disponibile. |
| Lettori di schermo | Verificati focus, ruoli e attributi ARIA nel DOM, non con VoiceOver, TalkBack o NVDA. | Prova rapida con VoiceOver o TalkBack sulla scheda del film. |
| TMDB reale | Usato un finto server con risposte realistiche. Se TMDB rispondesse non compresso, il server comprime da sé (testato). | Uso normale dell'app dopo l'aggiornamento. |

Nessun segreto compare nei commit, nei log o in questo rapporto: `.env` non è mai stato letto né aggiunto a git, e nella storia compaiono solo le chiavi finte dei test.

---

## 4. Decisioni in sospeso

Le decisioni dei §4.1-4.7 sono state prese con la tua risposta "Prosegui con le modifiche" e applicate con l'opzione raccomandata: ogni paragrafo termina con l'**Esito**. Restano aperti due punti che dipendono da te:

- **Attivare le protezioni facoltative sul Raspberry** (§4.2). Il file è pronto, ma solo una prova sul Pi dice se vanno bene.
- **Mettere il progetto su GitHub**, se vuoi usare la CI (§4.6).

### 4.1 SEC-04 — Controllo dell'intestazione Host (DNS rebinding)

**Problema.** Con il DNS rebinding un sito malevolo fa risolvere il proprio nome all'IP del Raspberry e diventa "stessa origine" della tua app. Senza password può così leggere e modificare i dati e usare la tua chiave TMDB tramite il proxy. Con la password resta solo un fastidio: può provare password dal tuo browser e far scattare il blocco temporaneo per il tuo IP.

**Opzioni**:

- **(a)** Lasciare com'è e tenere sempre una password. Il modello `.env` la prevede e `install.sh` avvisa se è ancora `cambiami`.
- **(b)** Accettare solo indirizzi IP, `localhost`, il nome del Raspberry (anche con `.local`) e i nomi elencati in una nuova variabile facoltativa, per esempio `ALLOWED_HOSTS`. Gli altri nomi ricevono 400 con un messaggio in italiano. Circa 15 righe nel server.
- **(c)** Come (b), ma solo quando `APP_PASSWORD` è vuota.

**Rischi.** Con (b) o (c), se apri l'app con un nome DNS non previsto (per esempio un nome locale configurato su Pi-hole), smette di funzionare finché non lo aggiungi alla variabile.

**Raccomandazione**: (b). Il caso senza password è proprio quello in cui il rischio è reale, e chi usa nomi propri può aggiungerli.

**Esito**: applicata (b), commit 39e4daf.

- Sono ammessi indirizzi IP (anche IPv6), `localhost`, il nome del Raspberry e lo stesso con `.local`, più i nomi di `ALLOWED_HOSTS` (separati da virgola; `*` disattiva il controllo).
- Le richieste senza intestazione Host sono accettate: i browser la mandano sempre.
- La risposta è 400 con un messaggio in italiano. Nel log c'è una riga per ogni nome rifiutato, per al massimo 100 nomi.
- Test: `TestHost` (5 test) e un caso keep-alive in `TestHTTP`.

### 4.2 DEP-05 — Servizio systemd: isolamento, memoria, riavvii

**Problema.** Il servizio è già ragionevolmente protetto (`ProtectSystem=strict`, `NoNewPrivileges`, utente non root), ma restano quattro punti. Non li ho toccati perché non posso provarli su DietPi con ARMv6: una direttiva sbagliata impedirebbe l'avvio.

1. **File dei dati leggibili da tutti.** `state.json` e i backup vengono creati con permessi 644, quindi altri utenti o servizi del Raspberry possono leggerli (non `secret.key` e `config.json`, già 600). Proposta: `UMask=0077` nel servizio e `chmod 700 /opt/cinegusto/data` in `install.sh`. Rischio: un tuo eventuale script che legge i dati con un altro utente non funzionerebbe più.
2. **Nessun limite di memoria.** Proposta: `MemoryMax=200M`, ampio rispetto ai circa 45 MB misurati dopo un carico tipico. Rischio: sui kernel per Raspberry il controller della memoria dei cgroup può essere disattivato e la direttiva verrebbe ignorata. Da verificare con `cat /sys/fs/cgroup/cgroup.controllers`, che deve contenere `memory`.
3. **Altre protezioni a costo zero**:

   ```ini
   PrivateDevices=true
   ProtectKernelTunables=true
   ProtectKernelModules=true
   ProtectControlGroups=true
   RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
   RestrictNamespaces=true
   LockPersonality=true
   RestrictRealtime=true
   SystemCallArchitectures=native
   CapabilityBoundingSet=
   ```

4. **Riavvii senza fine.** Se i dati non si leggono, il servizio esce e systemd riprova ogni 5 s per sempre. Sul Pi 1 ogni tentativo costa qualche secondo di CPU, cioè forse il 20-40% della CPU finché non correggi (stima).
   - Opzione A: lasciare così. Dopo la correzione riparte da solo.
   - Opzione B: un codice di uscita dedicato con `RestartPreventExitStatus=`. Si ferma al primo errore, ma dopo la correzione serve `sudo systemctl restart cinegusto`.

**Raccomandazione**:

- Prova i punti 1-3 sul Raspberry con un file aggiuntivo (`sudo systemctl edit cinegusto`, poi riavvio). Controlla `systemd-analyze security cinegusto` e il funzionamento dell'app, poi portali in `deploy/cinegusto.service`.
- Per il punto 4 consiglio l'opzione A: l'evento è raro e l'avvio automatico dopo la correzione è comodo.

**Esito**: commit 82666b9.

- I punti 1-3 sono in `deploy/cinegusto-protezioni.conf`, da copiare a mano in `/etc/systemd/system/cinegusto.service.d/` (README §13).
- Al posto di `chmod 700` sulla cartella basta `UMask=0077`: `state.json` e i backup diventano privati al primo salvataggio.
- Il punto 4 resta com'è (opzione A).
- **Ancora da fare, da parte tua**: la prova sul Raspberry. Se va bene puoi lasciare il file dov'è, perché sopravvive agli aggiornamenti. Spostare le direttive in `cinegusto.service` è facoltativo.

### 4.3 UI-11 — Contrasto delle stelle

**Problema.** Le stelle hanno un contrasto basso:

- stelle piene, oro `#f2b632`, su sfondo chiaro: 1,45-1,82:1;
- stelle vuote: 1,28-1,51:1 in entrambi i temi.

Il minimo per gli elementi grafici è 3:1. Chi vede poco fatica a distinguere il voto; i lettori di schermo invece ora lo annunciano (UI-05).

**Opzioni**:

- **(a)** Lasciare l'aspetto attuale.
- **(b)** Solo nel tema chiaro, oro più scuro `#a87400` (3,2-4,1:1). Stelle vuote `#8a8076` nel tema chiaro (3,1-3,9:1) e `#6a7988` nello scuro (3,2-4,1:1). Le stelle piene nel tema scuro vanno già bene (7,8-10:1).

**Rischi.** Con (b) l'oro del tema chiaro diventa meno brillante.

**Raccomandazione**: (b). Sono due variabili CSS.

**Esito**: applicata (b), commit b9fdba4.

- Le stelle usano due variabili nuove (`--star`, `--star-off`), presenti anche nelle alternative per i browser senza `light-dark()`.
- `--gold` non cambia, quindi badge "voto", avvisi e indicatore "Non sincronizzato" restano identici.
- Nuovo test nel browser che misura il contrasto nei due temi, anche nel browser vecchio simulato. Prima della correzione falliva: 1,82:1.

### 4.4 UI-12 — Regole `data-theme` inutilizzate

**Problema.** `:root[data-theme=light|dark]` (index.html:30) non è mai attivato: l'app segue sempre il tema del sistema.

**Opzioni**:

- **(a)** Togliere la riga.
- **(b)** Aggiungere in Impostazioni la scelta "Chiaro / Scuro / Come il sistema". È una funzionalità nuova: andrebbe anche nelle alternative CSS di UI-09.

**Raccomandazione**: (a), a meno che tu non voglia la scelta del tema.

**Esito**: applicata (a), commit b9fdba4.

### 4.5 DEP-08 — `uninstall.sh --tutto` senza rete di sicurezza

**Problema.** Un comando richiamato per sbaglio dalla cronologia cancella in modo irreversibile dati e configurazione.

**Opzioni**:

- **(a)** Lasciare com'è.
- **(b)** Chiedere di scrivere `CANCELLA` quando lo script è lanciato da un terminale.
- **(c)** Salvare automaticamente `~/cinegusto-dati-AAAA-MM-GG.tar.gz` prima di cancellare.

**Rischi.** (b) cambia l'uso dello script da terminale; (c) occupa un po' di spazio nella home.

**Raccomandazione**: (c). Non cambia il modo d'uso e rende l'errore recuperabile.

**Esito**: applicata (c), commit 12e1cf6.

- La copia `~/cinegusto-dati-AAAA-MM-GG-hhmmss.tar.gz` va nella home di chi ha lanciato `sudo`, con permessi 600 perché contiene `.env`.
- Ha la stessa struttura del backup completo del README §13 e si ripristina allo stesso modo.
- Se la copia non riesce (per esempio con il disco pieno), lo script esce senza cancellare nulla.
- Test: `TestDisinstallaTutto` (3 test).

### 4.6 CI (integrazione continua)

**Proposta.** Non è stata aggiunta al repository. Se metti il progetto su GitHub, anche privato, un workflow può eseguire a ogni modifica:

- i test Python con Python 3.7: copre il punto non verificato più importante;
- i test nel browser;
- `shellcheck`.

```yaml
# .github/workflows/test.yml
name: test
on: [push, pull_request]
jobs:
  python:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        image: ["python:3.7-slim-buster", "python:3.11-slim"]
    container: ${{ matrix.image }}
    steps:
      - uses: actions/checkout@v4
      - run: python -m unittest discover -s tests -v
  e2e:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 22 }
      - uses: browser-actions/setup-chrome@v1
        id: chrome
      - run: node --test --test-timeout=200000 tests/e2e/*.test.mjs
        env: { CHROME_BIN: "${{ steps.chrome.outputs.chrome-path }}", PYTHON: python3 }
  shell:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: shellcheck install.sh uninstall.sh
```

**Alternativa senza GitHub**: lanciare a mano i comandi del §3.1 prima di ogni copia sul Raspberry.

**Raccomandazione**: la CI, se usi GitHub. Il workflow è una bozza da provare alla prima esecuzione: non l'ho potuto eseguire qui.

**Esito**: aggiunto in `.github/workflows/test.yml` (commit dfec822). Rispetto alla bozza sopra:

- immagine `python:3.11-slim-bookworm`;
- `fail-fast: false`, così un errore su 3.7 non nasconde il risultato su 3.11;
- `shellcheck -S warning`, che segnala solo problemi veri e non preferenze di stile.

Il workflow non è mai stato eseguito. Senza GitHub resta un file inerte.

### 4.7 Dimensione della pagina

**Problema.** `index.html` compresso passa da 21,6 a 25,9 KB (+4,3 KB):

- circa 2,7 KB sono le correzioni;
- circa 1,6 KB i commenti che spiegano le scelte non ovvie (sincronizzazione, coda, memoria).

In rete locale la differenza è di pochi millisecondi. La pagina viene servita già compressa dalla memoria e rivalidata con ETag, quindi il Raspberry non spende CPU in più.

**Opzioni**:

- **(a)** Tenere i commenti, utili per la manutenzione.
- **(b)** Accorciarli.

**Raccomandazione**: (a).

**Esito**: (a), nessuna modifica. Il secondo giro aggiunge 62 B alla pagina.
