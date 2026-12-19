# CineGusto 🎬 — guida completa (Linux)

CineGusto è un'app web personale per **segnare i film che hai visto**, dar loro un voto da 1 a 5 stelle e **ricevere consigli basati sui tuoi gusti**, mostrando solo i film disponibili **sulle piattaforme di streaming che usi**.

Gira su qualsiasi sistema Linux (un Raspberry Pi, un NAS, un vecchio PC, un server di casa), come servizio di sistema che parte all'accensione, e la apri da qualsiasi dispositivo della rete (telefono, tablet, PC) con un indirizzo come `http://192.168.1.50:8080`. Voti, liste e preferenze sono salvati sul server, quindi **sono gli stessi su tutti i dispositivi**.

> Non usa Docker né altre dipendenze: servono solo Python 3 e systemd, che ci sono già su quasi tutte le distribuzioni Linux (Debian, Ubuntu, Raspberry Pi OS, DietPi, Arch, Fedora…). L'installazione è la stessa ovunque.

---

## Indice

1. [Contenuto del pacchetto](#1-contenuto-del-pacchetto)
2. [Requisiti](#2-requisiti)
3. [Ottenere la chiave TMDB](#3-ottenere-la-chiave-tmdb)
4. [Copiare il pacchetto sul server](#4-copiare-il-pacchetto-sul-server)
5. [Installazione](#5-installazione)
6. [Primo avvio](#6-primo-avvio)
7. [Aprire l'app dai tuoi dispositivi](#7-aprire-lapp-dai-tuoi-dispositivi)
8. [Le funzionalità, una per una](#8-le-funzionalità-una-per-una)
9. [Come funziona il motore dei consigli](#9-come-funziona-il-motore-dei-consigli)
10. [Architettura e scelte tecniche](#10-architettura-e-scelte-tecniche)
11. [API del server](#11-api-del-server)
12. [Configurazione (.env)](#12-configurazione-env)
13. [Gestione quotidiana: aggiornare, backup, log](#13-gestione-quotidiana-aggiornare-backup-log)
14. [Risoluzione dei problemi](#14-risoluzione-dei-problemi)
15. [Sicurezza e limiti noti](#15-sicurezza-e-limiti-noti)
16. [Crediti](#16-crediti)

---

## 1. Contenuto del pacchetto

```
cinegusto/
├── README.md                  questa guida
├── install.sh                 installa o aggiorna CineGusto (sudo bash install.sh)
├── uninstall.sh               lo disinstalla
├── .env                       la TUA configurazione (password, chiave TMDB…)
├── .env.example               modello di configurazione, con le spiegazioni
├── server/
│   └── server.py              il server: un solo file, solo libreria standard di Python
├── public/                    l'app che si apre nel browser
│   ├── index.html             tutta l'interfaccia (HTML + CSS + JavaScript)
│   ├── manifest.webmanifest   per "Aggiungi a schermata Home"
│   └── favicon.svg, icon-*.png, apple-touch-icon.png
├── deploy/
│   ├── cinegusto.service      definizione del servizio systemd
│   └── cinegusto-protezioni.conf  protezioni aggiuntive facoltative (§13)
├── tests/                     test automatici: servono solo sul PC (vedi AUDIT_REPORT.md)
├── .github/workflows/test.yml gli stessi test eseguiti da GitHub, se ci metti il progetto
├── AUDIT_REPORT.md            rapporto dell'ultima revisione del codice
└── data/                      vuota: i dati veri vivono in /opt/cinegusto/data
```

Dopo l'installazione, tutto si trova in **`/opt/cinegusto`**:

```
/opt/cinegusto/
├── .env              configurazione in uso
├── server/  public/  copia dell'app
└── data/
    ├── state.json    voti, liste, preferenze
    ├── config.json   chiave TMDB inserita dall'app (se non è in .env)
    ├── secret.key    segreto per firmare gli accessi (non condividerlo)
    ├── ai.json       analisi dei film fatte da Gemini
    ├── recs.json     i consigli di Per te preparati da Gemini, e quando sono stati aggiornati
    └── backups/      un backup al giorno, gli ultimi 14
```

---

## 2. Requisiti

- **Un sistema Linux con systemd** (Debian, Ubuntu, Raspberry Pi OS, DietPi, Arch, Fedora…), collegato alla rete di casa. Va bene anche una macchina modesta: bastano 512 MB di RAM.
- **Python 3.7 o più recente**. Se manca, `install.sh` lo installa da solo con `apt` (su distribuzioni non Debian/Ubuntu installa prima `python3` col gestore pacchetti della tua distribuzione).
- Accesso al server via **SSH** con il tuo utente (deve poter usare `sudo`).
- Una **chiave TMDB** gratuita (§3).

Per verificare il sistema:

```bash
uname -m                          # architettura (x86_64, aarch64, armv6l…)
python3 --version                 # → Python 3.x (oppure "command not found": lo installa lo script)
systemctl --version | head -1     # systemd presente
```

---

## 3. Ottenere la chiave TMDB

TMDB (The Movie Database) è il database gratuito da cui CineGusto prende titoli, trame, locandine, consigli e la disponibilità sulle piattaforme (fornita da JustWatch).

1. Crea un account su <https://www.themoviedb.org/signup> e conferma l'email.
2. Vai su **Impostazioni → API** (<https://www.themoviedb.org/settings/api>) e richiedi una chiave di tipo **Developer / uso personale**. Compila il modulo: come URL dell'applicazione puoi mettere `http://localhost`.
3. Copia la **Chiave API** (una stringa di 32 caratteri). In alternativa va bene anche il **Token di accesso in lettura**, quello lunghissimo che inizia con `eyJ`: il server riconosce da solo quale dei due è.

Puoi inserire la chiave in due modi:
- **dall'app** (Impostazioni → Chiave TMDB): è il modo più comodo. Viene verificata subito e salvata sul server in `data/config.json`;
- **nel file `.env`** (`TMDB_KEY=...`): ha la precedenza e nell'app compare come "configurata nel file .env". Nel tuo pacchetto è già così.

In entrambi i casi la chiave **non lascia mai il server**: i dispositivi non la vedono (vedi §10).

### Chiave Gemini (necessaria per i consigli)

I consigli di **Per te** arrivano solo da Gemini: capisce **di cosa parlano davvero** i film che ami e propone film affini per temi e atmosfera, anche di generi del tutto diversi (§9). **Senza chiave Gemini, Per te non propone film**; il resto dell'app (Esplora, Visti, Da vedere, Gusti) funziona comunque.

1. Vai su <https://aistudio.google.com/apikey> con un account Google e premi **Create API key**. Non serve una carta di credito: il piano gratuito basta per l'uso personale.
2. Aggiungi la chiave al file `.env` (sul PC prima di copiarlo, oppure sul server in `/opt/cinegusto/.env`):
   ```
   GEMINI_KEY=la-tua-chiave
   ```
3. Riavvia: `sudo systemctl restart cinegusto`. Nel log compare `Gemini attivo` e, alla prima richiesta, il modello scelto (per esempio `scelto in automatico il modello gemini-3.8-flash`). In Impostazioni → Gemini lo stato è "attivo".

**Il modello si sceglie da solo.** Google ritira spesso i modelli: `gemini-2.5-flash`, per esempio, dal dicembre 2026 non è più disponibile per le chiavi nuove. Per questo, se `GEMINI_MODEL` è vuota, il server chiede a Google l'elenco dei modelli che la tua chiave può usare e prende il Flash stabile più recente (escluse le versioni di anteprima e quelle per audio o immagini). Rifà la scelta ogni 24 ore e subito se il modello in uso viene ritirato. Imposta `GEMINI_MODEL` solo se vuoi un modello preciso.

> **Privacy**: con il piano gratuito Google può usare i testi inviati per migliorare i suoi servizi. CineGusto invia solo titoli, anni, trame e parole chiave dei film, i tuoi voti e le note che scrivi nei film con 4 o 5 stelle: niente password, chiavi o altri dati personali.

---

## 4. Copiare il pacchetto sul server

Ti serve l'indirizzo IP del server. Lo trovi lanciando `hostname -I` sul server, oppure nella pagina dei dispositivi collegati del router.

**Da Linux o Mac** (terminale): copia la cartella con `scp`, sostituendo `tuo-utente` e `192.168.1.50`:

```bash
scp -r cinegusto tuo-utente@192.168.1.50:~/
```

**Da Windows con PowerShell** (scp è già incluso in Windows 10 e 11). Supponendo che la cartella sia in `Documenti\cinegusto\cinegusto`:

```powershell
cd $HOME\Documents\cinegusto
scp -r .\cinegusto tuo-utente@192.168.1.50:~/
```

Ti chiederà la password del tuo utente sul server (non quella di CineGusto).

**In alternativa**, con un programma grafico come WinSCP: collegati in SFTP con il tuo utente e trascina la cartella `cinegusto` nella home.

> **Attenzione al file `.env`**: Windows nasconde spesso i file il cui nome inizia con un punto. Controlla che `.env` e `.env.example` arrivino sul server con `ls -la ~/cinegusto`.

---

## 5. Installazione

### 5.1 Controlla la configurazione

Il file **`.env`** nel pacchetto contiene già la tua chiave TMDB. Prima di installare, **cambia la password**. Puoi modificare `.env` sul PC con un editor di testo prima di copiarlo, oppure sul server:

```bash
nano ~/cinegusto/.env          # cambia APP_PASSWORD=cambiami
```

Salva con `Ctrl+O`, `Invio`, poi esci con `Ctrl+X`. Puoi anche farlo dopo, modificando direttamente `/opt/cinegusto/.env` (§12).

### 5.2 Lancia l'installazione

```bash
cd ~/cinegusto
sudo bash install.sh tuo-utente    # il tuo nome utente sul server
```

Lo script, passo per passo:
1. si corregge da solo se è arrivato da Windows con fine riga CRLF;
2. controlla di girare con `sudo`, che l'utente indicato esista (senza argomenti usa `dietpi`, che su altre distribuzioni non esiste: indica sempre il tuo utente) e che il pacchetto sia completo;
3. mostra sistema e architettura;
4. installa `python3` con apt se manca e verifica che `/usr/bin/python3`, quello usato dal servizio, sia almeno la versione 3.7;
5. converte i fine riga di `.env`, `.env.example` e del file del servizio;
6. copia `server/`, `public/`, `README.md` e `.env.example` in **`/opt/cinegusto`** (prima in una cartella temporanea: se la copia si interrompe, resta la versione già installata);
7. imposta la configurazione:
   - se esiste già `/opt/cinegusto/.env` **la lascia com'è** (è il caso di un aggiornamento);
   - altrimenti copia il tuo `.env`;
   - in mancanza di quello, crea `.env` dal modello;
   - e avvisa se la password è ancora `cambiami`;
8. assegna `data/` al tuo utente e rende `.env` leggibile solo dal servizio;
9. installa `/etc/systemd/system/cinegusto.service`, lo abilita all'avvio e lo (ri)avvia;
10. aspetta fino a 30 secondi che il server risponda (sulla porta `PORT` e, se l'hai impostato, sull'indirizzo `HOST` di `.env`) e ti stampa l'indirizzo da aprire, per esempio `http://192.168.1.50:8080`.

Se va tutto bene, l'ultima riga è:

```
CineGusto è attivo. Aprilo da un dispositivo della tua rete:  http://192.168.1.50:8080
```

### 5.3 Comandi utili

```bash
systemctl status cinegusto          # stato del servizio
journalctl -u cinegusto -f          # log in tempo reale (Ctrl+C per uscire)
sudo systemctl restart cinegusto    # riavvio (dopo aver modificato .env)
sudo systemctl stop cinegusto       # ferma
```

> Il primo calcolo dei consigli richiede qualche secondo in più, perché il server interroga TMDB per molti film. Le volte successive le risposte arrivano dalla cache e tutto è più rapido.

---

## 6. Primo avvio

1. Da un dispositivo collegato alla rete di casa apri l'indirizzo stampato dallo script (`http://IP-DEL-SERVER:8080`).
2. Inserisci la **password** (`APP_PASSWORD`). Il dispositivo viene ricordato per un anno (`SESSION_DAYS`).
3. La chiave TMDB è già nel tuo `.env`, quindi si va direttamente all'app. Se non l'avessi messa, ti troveresti in **Impostazioni**: incolla la chiave e premi **Salva e verifica**.
4. In **Impostazioni → Le tue piattaforme** trovi già selezionate Prime Video, Disney+, NOW, Apple TV+, Paramount+, RaiPlay e Mediaset Infinity, quando sono presenti nell'elenco italiano. Aggiungi o togli quelle che vuoi con un tocco.
5. Vai su **Per te** e dai un voto ad almeno **3 film che ti sono piaciuti** (4 o 5 stelle). Puoi sceglierli dai film più famosi proposti o cercarli per titolo. Appena arrivi a 3, compaiono i consigli.

---

## 7. Aprire l'app dai tuoi dispositivi

### Indirizzo
`http://IP-DEL-SERVER:PORTA`, per esempio `http://192.168.1.50:8080`.

### Dare un IP fisso al server (consigliato)
Se il router assegna al server un IP diverso a ogni riavvio, l'indirizzo cambia. Hai due soluzioni:
- **dal router** (la migliore): cerca "DHCP statico", "prenotazione indirizzo" o "IP fisso" e associa un IP al server;
- **dal sistema**: con NetworkManager usa `nmtui` (o `nm-connection-editor`) → modifica la connessione → IPv4 → *Manual*; su DietPi `sudo dietpi-config` → *Network Options: Adapters* → indirizzo *Static*.

### Usare un nome invece dell'IP (facoltativo)
```bash
sudo apt install -y avahi-daemon
```
Dopo l'installazione l'app risponde anche su `http://NOME-HOST.local:8080`. Il nome host lo vedi con `hostname` e lo cambi con `sudo hostnamectl set-hostname nome`. Funziona subito su iPhone, Mac e Linux; su Windows 10/11 di solito sì; su Android dipende dalla versione.

L'app risponde solo agli indirizzi IP, al nome del server (hostname, anche con `.local`) e a `localhost`. Se le dai un nome diverso, per esempio dal router o da Pi-hole (`film.casa`), aggiungilo alla riga `ALLOWED_HOSTS` di `.env` (§12) e riavvia il servizio: altrimenti la pagina risponde "Nome non riconosciuto".

### Icona sulla schermata Home
- **iPhone/iPad (Safari)**: tasto Condividi → *Aggiungi alla schermata Home*.
- **Android (Chrome)**: menu ⋮ → *Aggiungi a schermata Home*.

L'app si apre a tutto schermo, con la sua icona, come un'app vera.

---

## 8. Le funzionalità, una per una

### ★ Per te
Il cuore dell'app: una griglia di locandine scelte **da Gemini** per te (§9). Senza `GEMINI_KEY` la sezione non propone film e spiega come attivarlo.
- **✦ Il motivo** di ogni consiglio, con il film amato da cui nasce, per esempio "✦ Come Solaris: il lutto che torna sotto forma di ricordo".
- **Percentuale di affinità** su ogni film: quanto somiglia ai tuoi gusti. Il badge è rosso sopra il 75%.
- **Etichetta "Sulle tue"** e **loghi delle piattaforme**: quelle che hai scelto sono a colori, le altre in grigio.
- **Solo sulle mie piattaforme**: se è attivo, vedi solo i consigli inclusi negli abbonamenti che hai selezionato (anche gratis o con pubblicità). Il filtro agisce subito, senza ricalcolare.
- **Filtri per genere** (chip in alto).
- **+ Da vedere** salva il film nella lista; **✕** lo scarta per sempre. In entrambi i casi il film esce dai consigli.
- **L'ho visto: valuta** mostra le stelle direttamente sulla scheda.
- **Stato in alto**: quando sono stati aggiornati i consigli e quando potranno arrivarne di nuovi. Se l'ultimo aggiornamento notturno non è riuscito, lo dice: restano i consigli precedenti.
- **Primo lotto**: appena arrivi a 3 film amati, la pagina mostra "Sto preparando i primi consigli…" e li fa comparire da sola quando sono pronti.
- **Avvio guidato**: finché non hai almeno 3 film con 4 o 5 stelle, la pagina mostra i film più votati di sempre da valutare velocemente, più una ricerca per titolo.

### 🔍 Esplora
Ricerca libera, sempre "pesata" sui tuoi gusti.
- **Titolo**: ricerca testuale. Se c'è un titolo, gli altri filtri vengono ignorati, tranne il filtro piattaforme.
- **Idee veloci**: scorciatoie già pronte (Colpi di scena, Thriller psicologico, Viaggi nel tempo, Distopia, Storie vere, Rapine e colpi, Supereroi, Feel good, Commedia romantica, Serata horror, Spazio, Grandi classici).
- **Generi**: puoi sceglierne più di uno; il film deve averli **tutti**.
- **Gusti e temi**: parole chiave di TMDB (in inglese) con suggerimenti mentre scrivi, per esempio "revenge", "road trip", "artificial intelligence". Se ne scegli più di una, basta che il film ne abbia **almeno una**.
- **Anni** da/a, **voto TMDB minimo**.
- **Ordina per**: *Affinità con i miei gusti* (predefinito), Popolarità, Voto più alto, Più recenti.
- **Solo sulle mie piattaforme** e **Nascondi film già visti**.
- **Mostra altri** carica la pagina successiva.

### 🎞 Scheda del film
Si apre toccando una locandina, da qualsiasi sezione.
- Sfondo, locandina, anno, durata, generi, voto TMDB, titolo originale, trama in italiano, regia e cast.
- **Il tuo voto** (stelle grandi) e una **nota personale** ("cosa mi è piaciuto"), che compare dopo aver votato.
- **Dove vederlo** nel paese scelto, diviso tra abbonamento, gratis, noleggio e acquisto. Le tue piattaforme hanno il bordo giallo, e c'è un link alla pagina completa delle offerte.
- **Trailer** su YouTube, quando c'è (preferisce quello in italiano).
- **Se ti piace questo**: una striscia di film collegati, che puoi toccare per passare da una scheda all'altra.
- **✦ Di cosa parla davvero** (con Gemini): il cuore del film, i suoi temi profondi, l'atmosfera e il ritmo. Per i film già analizzati compare subito; per gli altri c'è il pulsante **Chiedi a Gemini**, così non si consumano messaggi solo aprendo una scheda.
- **Rimuovi voto** o **Non mi interessa**.

### ✓ Visti
L'elenco dei film valutati, con ricerca, ordinamento (recenti, voto, titolo, anno) e filtro per voto (solo 5 stelle, 4 e più, 2 e meno). Le stelle si cambiano direttamente nell'elenco.

### 🔖 Da vedere
I film salvati, con affinità e piattaforme. Quando ne guardi uno, dagli un voto: esce dalla lista ed entra tra i Visti.

### 📊 Gusti
Il ritratto dei tuoi gusti:
- titolo che riassume chi sei ("Sei un tipo da thriller e fantascienza") e i generi che tendi a non amare;
- numeri chiave: film visti, voto medio, quanti ti sono piaciuti, ore di film, lista da vedere;
- **generi preferiti** (pesati dai voti), **come voti** (distribuzione delle stelle), **registi del cuore**, **attori ricorrenti**, **decenni** con voto medio, **temi che ricorrono**;
- con Gemini, in cima: **✦ di cosa parlano davvero i film che ami**, cioè i temi profondi, le atmosfere e il ritmo che ricorrono, pesati dai voti.

### ⚙ Impostazioni
- **Chiave TMDB**: inserimento, verifica e sostituzione, più il paese usato per la disponibilità (Italia predefinita).
- **Le tue piattaforme**: griglia con loghi e filtro di ricerca.
- **I tuoi dati**: esporta il backup (file JSON), importalo (unisce i dati), copia i dati negli appunti, cancella tutto (la chiave resta).
- **Gemini**: stato (attivo e con quale modello) oppure le istruzioni per attivarlo.
- **Esci da questo dispositivo**, se è attiva la password.

### Sincronizzazione tra dispositivi
Ogni modifica (un voto, un film in lista, una piattaforma) viene inviata subito al server. Quando torni su una scheda del browser aperta da tempo, l'app scarica gli ultimi dati. Se il server non risponde, in alto compare **"Non sincronizzato"**: le modifiche restano in coda sul dispositivo e vengono inviate appena torna raggiungibile, anche dopo aver chiuso il browser. Se il server rifiuta una modifica perché non valida, l'app la scarta e lo dice; tutte le altre vengono salvate.

---

## 9. Come funziona il motore dei consigli

I consigli di **Per te** arrivano **solo da Gemini**. Li prepara il server, di notte, e li salva. Il telefono li legge e basta: non calcola niente.

**1. Di cosa parlano davvero i film che ami.** Le parole chiave di TMDB descrivono soprattutto l'ambientazione: per *Solaris* dicono "spazio" e "stazione spaziale", mentre il film parla di lutto, memoria e senso di colpa. Per ogni film con 4 o 5 stelle il server manda a Gemini titolo, anno, regia, generi, parole chiave e trama, e ne ottiene:
- il **nucleo**, in una frase;
- da 3 a 6 **temi** profondi;
- l'**atmosfera** e il **ritmo**.

Le analisi si fanno a gruppi di 10 film per richiesta, vengono salvate in `data/ai.json` e non si ripetono più.

**2. Le proposte.** Il server manda a Gemini:
- i film amati (al massimo 30, prima i 5 stelle), ciascuno con la sua analisi e la tua nota;
- i titoli dei film che non ti sono piaciuti, come film da evitare;
- quelli già visti e quelli già proposti, da non riproporre.

Gemini propone **40 film** che condividono il nucleo di quelli amati, anche di generi diversi, ciascuno con il film amato da cui nasce e il motivo.

**3. Verifica su TMDB.** Ogni titolo viene cercato su TMDB e accettato solo se titolo e anno corrispondono (anno con tolleranza di uno). I film inventati o ambigui vengono scartati. Per quelli accettati il server salva anche le piattaforme del tuo paese su cui sono in abbonamento, gratis o con pubblicità.

**4. Salvataggio.** I film verificati vengono salvati in `data/recs.json` e **si aggiungono** a quelli dei lotti precedenti: niente va perso. Un consiglio sparisce solo quando lo voti, lo scarti (✕) o lo metti in "Da vedere". I più recenti compaiono per primi, ciascuno lotto nell'ordine scelto da Gemini.

**5. Quando si aggiornano.**
- **Primo lotto**: appena hai almeno 3 film con 4 o 5 stelle, il server lo prepara subito, una volta sola.
- **Poi solo di notte**, alle 3 (`RECS_HOUR`, ora locale), quando valgono **tutte e due** le condizioni:
  - dall'ultimo aggiornamento riuscito sono passati **almeno 2 giorni** (`RECS_DAYS`);
  - nel frattempo hai dato 4 o 5 stelle ad **almeno un film nuovo**. Se non ci sono film nuovi amati, i consigli non cambierebbero: non si chiama Gemini.
- **Se qualcosa va storto** (Gemini sovraccarico, quota esaurita, rete), il server riprova ogni 10 minuti, ma solo per un'ora. Se entro l'ora non riesce, o se la risposta arriva dopo, **restano i consigli precedenti** e si riprova la notte dopo. Un aggiornamento interrotto da un riavvio del server vale come fallito.
- Non c'è un pulsante per aggiornare a mano: i consigli cambiano solo di notte.

**Percentuale di affinità.** Sulle locandine di Per te ed Esplora la percentuale indica quanto un film somiglia ai tuoi gusti. Per calcolarla l'app traduce ogni voto in un **peso**:

| Stelle | Peso | Significato |
|---|---|---|
| ★★★★★ | +2,0 | lo adoro |
| ★★★★ | +1,2 | mi è piaciuto |
| ★★★ | +0,15 | neutro |
| ★★ | −0,9 | non mi è piaciuto |
| ★ | −1,7 | da evitare |

Con questi pesi costruisce un profilo di **generi**, **parole chiave/temi**, **registi** e **attori**. Poi assegna a ogni film un'**affinità**, sommando:
- **gusti**: somma dei pesi normalizzati dei generi, divisa per √(numero di generi), più il bonus per i temi (0,12 × peso) e per il regista (0,5 × peso) quando la scheda del film è in memoria — il tutto moltiplicato per 1,3;
- **qualità**: `(voto TMDB − 6,5) × 0,3` se il film ha più di 80 voti, altrimenti −0,2.

In Per te si aggiunge la posizione nella lista di Gemini, `2,4 × (1 − posizione/40)`.

La percentuale mostrata è `50 + 46 × tanh(punteggio / 2,6)`: una curva morbida tra circa il 4% e il 96%. Per avere generi, registi e temi dei film votati, aprendo Per te o Gusti l'app scarica da TMDB la scheda dei film che ancora non ce l'hanno, 5 alla volta.

---

## 10. Architettura e scelte tecniche

```
 Telefono / PC / Tablet (browser)                 Server Linux                         Internet
┌──────────────────────────────┐   HTTP LAN   ┌───────────────────────────┐   HTTPS   ┌──────────────┐
│ index.html (HTML+CSS+JS)     │ ───────────▶ │ server.py                 │ ────────▶ │ api.         │
│ • interfaccia e router #hash │  /api/tmdb/* │ • proxy TMDB + chiave     │           │ themoviedb   │
│ • motore dei consigli        │  /api/state  │ • cache in RAM (LRU)      │           │ .org         │
│ • coda modifiche offline     │  /api/ops    │ • stato su data/*.json    │           └──────────────┘
└──────────────┬───────────────┘  /api/login  │ • login con cookie firmato│
               │                              └───────────────────────────┘
               │ locandine e loghi (HTTPS, direttamente)                              ┌──────────────┐
               └───────────────────────────────────────────────────────────────────▶ │image.tmdb.org│
                                                                                      └──────────────┘
```

### Perché un server in Python con la sola libreria standard
- **Nessuna dipendenza**: niente `pip install`, niente `node_modules`, niente compilazioni. Basta il Python 3 già disponibile sulle distribuzioni Linux, e un aggiornamento di sistema non può rompere librerie che non ci sono.
- **Gira anche su macchine modeste**: niente Docker né Node.js, solo il Python di sistema — ci gira perfino un vecchio Raspberry con processore ARMv6, che Docker non supporta più.
- **Leggero**: circa 45 MB di RAM, più la cache (16 MB al massimo, regolabile con `CACHE_MB`). Anche sui 512 MB di un Raspberry vecchio resta molto margine.
- **`ThreadingHTTPServer`**: ogni richiesta ha un suo thread. Così più dispositivi, e i loghi che si caricano in parallelo, non si bloccano a vicenda. La maggior parte del tempo è attesa di rete verso TMDB, quindi anche un solo core basta.

### Perché il server fa da proxy verso TMDB
1. **La chiave resta segreta**: il browser chiama `/api/tmdb/...` sul server, ed è il server ad aggiungere la chiave (in query per la v3, in `Authorization: Bearer` per il token v4). La chiave non compare mai nel codice della pagina, nella cronologia, negli strumenti per sviluppatori o nei log del server.
2. **Cache condivisa**: le risposte restano in memoria (LRU con tetto in MB). Durata: 1 ora per le ricerche, 6 ore per le schede dei film e la disponibilità, 24 ore per l'elenco delle piattaforme. Se apri l'app da un secondo dispositivo, molte risposte sono già pronte. Le risposte arrivano da TMDB compresse (gzip) e restano compresse in cache e verso il browser: meno traffico e più risposte nei 16 MB.
3. **Lista bianca**: il proxy inoltra **solo** gli endpoint di cui l'app ha bisogno (`movie/{id}` e sottorisorse, `search/movie|keyword`, `discover/movie`, `watch/providers/movie`, `genre/movie/list`, `configuration`). Anche le sottorisorse chieste insieme alla scheda (`append_to_response`) devono essere in lista. Tutto il resto riceve 404, quindi il server non diventa un proxy aperto.
4. **Gestione errori**: se TMDB risponde 429 (troppe richieste) il server ritenta con attesa crescente, e se la rete cade ritenta una volta. Gli errori vengono tradotti in codici chiari (`tmdb_401`, `tmdb_unreachable`, `tmdb_config`, `nokey`) che l'app mostra in italiano.
5. **Le immagini** (locandine e loghi) invece arrivano direttamente da `image.tmdb.org`, la rete di distribuzione di TMDB: passarle dal server lo rallenterebbe senza alcun vantaggio.

### Come vengono salvati i dati
- **`data/state.json`** contiene tutto lo stato: `ratings` (voti, note e dati per i consigli), `watch` (da vedere), `dismissed` (scartati), `settings` (paese, piattaforme, filtro) e `rev` (numero di revisione).
- **Modifiche granulari**: i dispositivi non inviano mai tutto lo stato, ma solo operazioni del tipo "imposta `ratings/27205` = …" oppure "elimina `watch/603`" (endpoint `/api/ops`). Così due dispositivi che modificano cose diverse non si cancellano a vicenda le modifiche. Il server valida tutte le operazioni prima di applicarne una: un pacchetto con un errore viene rifiutato per intero (l'app allora lo divide e scarta solo le operazioni non valide).
- **Scrittura differita e atomica**: le modifiche vengono applicate subito in memoria e scritte su disco al massimo ogni 3 secondi (il file viene riscritto una volta sola anche se arrivano 50 modifiche), il che fa bene al disco. La scrittura avviene su un file temporaneo, con `fsync` e poi rinomina: se manca la corrente a metà, il file non resta mai danneggiato. Allo spegnimento (SIGTERM, cioè `systemctl stop` o lo spegnimento del server) i dati vengono salvati subito; le modifiche che arrivano mentre il server si sta fermando ricevono 503 e l'app le reinvia più tardi.
- **Backup automatici**: alla prima scrittura di ogni giorno il server copia lo stato in `data/backups/state-AAAA-MM-GG.json`, con la stessa scrittura atomica, e tiene gli ultimi 14 (`BACKUP_KEEP`). Se il backup non riesce (per esempio a disco pieno) lo segnala nel log, e il salvataggio dei dati non ne risente.
- **File danneggiato?** Se `state.json` non è un JSON valido, il server lo rinomina in `.corrupt-<timestamp>` (non lo cancella), riparte vuoto e lo segnala nel log: puoi ripristinare un backup (§13). Se solo alcune parti hanno un contenuto inatteso, tiene quelle valide e salva una copia del file com'era in `.corrupt-<timestamp>`. Un file salvato con il Blocco note di Windows (con BOM) viene letto normalmente.
- **File illeggibile?** Se `state.json`, `config.json` o `secret.key` esistono ma non si riescono a leggere (permessi, errore del disco), il server **non parte**, per non sostituirli con file vuoti: il motivo, e per i permessi il comando per correggerli, è nel log (§14). systemd ritenta ogni 5 secondi, quindi dopo la correzione riparte da solo.
- **Cosa resta sul dispositivo**: solo la coda delle modifiche non ancora inviate (localStorage). Nient'altro: niente consigli, nessuna chiave, nessun dato personale.

### Sincronizzazione lato app
- All'avvio l'app scarica lo stato (`/api/state`) e se ne fa una "fotografia".
- A ogni modifica confronta lo stato attuale con la fotografia, genera le operazioni necessarie e le mette in una **coda salvata in localStorage**, poi le invia. Se l'invio fallisce, ritenta ogni 8 secondi, quando torna la rete (`online`) e quando riapri la scheda. Prima dell'invio unisce le operazioni sulla stessa voce, tenendo solo l'ultima, e le spedisce in pacchetti di al massimo 500 operazioni (circa 1 MB), così anche un backup grande rientra nei limiti del server.
- Se il server rifiuta un pacchetto come non valido (400), l'app lo divide fino a isolare le operazioni colpevoli, le scarta con un avviso e salva le altre: un'operazione sbagliata non blocca più la coda.
- Quando la scheda torna visibile, l'app riscarica lo stato se la revisione è cambiata e riapplica sopra eventuali modifiche ancora in coda. Una risposta arrivata mentre altre modifiche erano in viaggio viene scartata e richiesta di nuovo, così una modifica appena fatta non sparisce.
- Se la memoria del browser (localStorage) è piena, l'app rinuncia alla copia in locale della coda e avvisa che le modifiche partiranno solo tenendo aperta l'app.

### Accesso con password
- Se `APP_PASSWORD` è impostata, tutte le API (tranne `/api/me`, `/api/login` e `/api/health`) richiedono un **cookie di sessione**.
- Il cookie è `timestamp.firma`, dove la firma è HMAC-SHA256 di timestamp e impronta della password, calcolata con un segreto casuale generato al primo avvio (`data/secret.key`). Il server non tiene un elenco di sessioni (è "stateless") e la firma non si può falsificare senza il segreto. **Cambiando password, tutti i dispositivi devono rifare l'accesso.**
- Il cookie è `HttpOnly` (non leggibile da JavaScript) e `SameSite=Strict`, e dura `SESSION_DAYS`.
- **Protezione dai tentativi ripetuti**: le prime 4 password errate dallo stesso IP ricevono la risposta dopo 0,8 secondi; alla quinta l'accesso si blocca per 30 secondi, poi 60, 120… fino a 15 minuti. Durante il blocco ogni tentativo riceve subito 429, senza che la password venga controllata. Il confronto della password avviene in tempo costante (`hmac.compare_digest`).
- **Protezione dal "DNS rebinding"**: un sito esterno potrebbe far puntare un suo nome all'IP del server e, per il browser, diventare la stessa origine dell'app. Il server accetta quindi solo richieste rivolte a un indirizzo IP, a `localhost`, al nome del server (hostname, anche `.local`) o ai nomi elencati in `ALLOWED_HOSTS`; le altre ricevono 400 (`host_not_allowed`) e il nome viene scritto una volta nel log.
- **Protezione CSRF**: ogni richiesta POST deve avere l'intestazione `X-CineGusto: 1`, che un sito esterno non può aggiungere senza un permesso esplicito (CORS), e il cookie `SameSite=Strict` non viene inviato da siti terzi.

### Intestazioni di sicurezza
La pagina viene servita con una **Content-Security-Policy** restrittiva: script solo dal server e, dentro la pagina, solo il blocco di codice originale, riconosciuto dalla sua impronta SHA-256 che il server calcola all'avvio (così un codice finito nella pagina, anche come attributo `onclick`, non viene eseguito), chiamate di rete solo verso il server, immagini solo da `image.tmdb.org`, font solo da Google Fonts, niente iframe. Si aggiungono `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` e `Referrer-Policy: same-origin`. Nell'interfaccia ogni testo che arriva da TMDB, dal server o da un backup importato viene inserito "escapato", cioè trattato come testo e mai come codice; gli indirizzi di immagini e link vengono controllati prima dell'uso.

### Gemini
- **Stesso schema di TMDB**: il browser chiama solo il server (`/api/ai/…`), ed è il server a parlare con Gemini. La chiave sta nell'intestazione `x-goog-api-key` della richiesta, mai nell'indirizzo, quindi non finisce nei log, e non arriva mai ai dispositivi.
- **Nessuna libreria**: una chiamata HTTPS a `generateContent` con `urllib`, come per TMDB. Il server non esegue nessun modello: aspetta solo la risposta.
- **Risposte strutturate**: Gemini deve rispondere con un JSON che rispetta uno schema (`responseSchema`). Il server controlla comunque ogni campo e scarta quelli non validi.
- **Scelta del modello**: con `GEMINI_MODEL` vuota il server legge l'elenco dei modelli (`GET /models`) e usa il più recente con nome `gemini-<versione>-flash`, preferendolo al `-flash-lite`; scarta anteprime, audio e immagini. Se Google risponde 404 (modello ritirato) sceglie di nuovo e ripete la richiesta una volta. `ai_model` significa: modello indicato non disponibile, oppure nessun Flash disponibile per la chiave.
- **Una richiesta alla volta**: il piano gratuito ha limiti al minuto e al giorno. Gli errori vengono tradotti in codici chiari: `ai_quota` (429, limite raggiunto), `ai_key` (chiave non valida), `ai_model` (modello non disponibile), `ai_overloaded` (503, Gemini sovraccarico anche dopo 3 tentativi), `ai_unreachable`, `ai_bad_response`, `ai_off` (chiave non configurata).
- **Sovraccarico (503)**: col piano gratuito Gemini risponde spesso "sovraccarico" nelle ore di punta. Il server riprova dopo 3 e poi 6 secondi. Con il modello automatico, al terzo errore prova un altro modello Flash disponibile. Se non va ancora, l'aggiornamento dei consigli fallisce e si riprova tra 10 minuti, entro l'ora concessa (§9).
- **Cache su disco** delle analisi (`data/ai.json`, al massimo 3000 film, scrittura atomica).
- **Consigli salvati** in `data/recs.json` (al massimo 300 film, scrittura atomica), con lo stato dell'ultimo aggiornamento. Un thread del server controlla ogni `RECS_CHECK_SECONDS` secondi se è il momento di aggiornarli (§9): la regola sta in `recs_due()`, che si può provare senza aspettare la notte. Il nuovo lotto si prepara tutto in memoria e si salva solo se completo ed entro l'ora concessa, quindi un errore non tocca i consigli già salvati.

### Frontend
- **Un solo file**, `index.html`, in **JavaScript puro** (nessun framework, nessuna compilazione). È facile da leggere e da modificare, e il server lo tiene in memoria anche compresso (gzip): circa 27 KB trasferiti.
- **Router basato su `#hash`** (`#per-te`, `#esplora`, `#visti`, `#da-vedere`, `#gusti`, `#impostazioni`): ogni sezione ha un suo indirizzo e il tasto Indietro funziona.
- **Responsivo**: barra in alto su schermi larghi, barra in basso su telefono (sotto gli 820 px), griglia di locandine fluida. Rispetta il tema chiaro o scuro del sistema (`prefers-color-scheme`), anche sui browser meno recenti che non conoscono `light-dark()`, e la preferenza per le animazioni ridotte.
- **Accessibile**: si usa da tastiera e con i lettori di schermo; la scheda del film tiene il focus al suo interno, si chiude con Esc e restituisce il focus alla locandina da cui è stata aperta; stelle, filtri e messaggi annunciano il loro stato. Le stelle piene e vuote hanno un contrasto di almeno 3:1 con lo sfondo in entrambi i temi.
- **Prestazioni**: locandine con `loading="lazy"`, loghi delle piattaforme caricati 6 alla volta, cache in memoria delle schede (solo i campi usati) e della disponibilità, `ETag` e `Cache-Control` per i file statici.
- **Manifest web** e icone: puoi installarla sulla schermata Home.

### Servizio di sistema (systemd)
- `install.sh` copia l'app in **`/opt/cinegusto`** e installa il servizio **`cinegusto.service`**, che parte all'accensione (`WantedBy=multi-user.target`) dopo la rete, e riparte da solo dopo 5 secondi se si ferma per un errore (`Restart=on-failure`).
- Gira come utente normale (l'utente che indichi a `install.sh`), **mai come root**.
- È **isolato**: `ProtectSystem=strict` rende il sistema in sola lettura per il servizio, che può scrivere solo in `/opt/cinegusto/data` (`ReadWritePaths`). Ha anche `ProtectHome`, `PrivateTmp` e `NoNewPrivileges`.
- **Protezioni aggiuntive facoltative** in `deploy/cinegusto-protezioni.conf` (file privati per i dati, tetto di memoria, isolamento dal kernel e dai dispositivi): `install.sh` non le attiva, perché vanno provate sul tuo sistema; come aggiungerle è spiegato al §13.
- `Nice=5`: sulle macchine modeste lascia la precedenza agli altri servizi del sistema.
- La configurazione arriva da `/opt/cinegusto/.env` (`EnvironmentFile`). Il file appartiene a root, è leggibile dal gruppo del tuo utente e da nessun altro (permessi 640), perché contiene password e chiave.
- I log vanno nel journal di sistema (`journalctl -u cinegusto`), che molte distribuzioni tengono in RAM per risparmiare il disco.
- **File da Windows**: i file copiati da un PC Windows possono avere fine riga in stile Windows (CRLF), che di solito rompono gli script e le configurazioni su Linux. `install.sh` e `uninstall.sh` si correggono da soli al primo avvio, `install.sh` converte anche `.env`, e il server ignora comunque un eventuale `\r` finale nelle variabili.

---

## 11. API del server

Tutte le risposte sono in JSON. Le chiamate POST richiedono `Content-Type: application/json` e `X-CineGusto: 1`.

| Metodo | Percorso | Accesso | Descrizione |
|---|---|---|---|
| GET | `/api/health` | libero | `{"ok":true,"version":"1.0.0"}`, usato dall'healthcheck |
| GET | `/api/me` | libero | se serve la password, se sei collegato, se la chiave è configurata (`key_source`: `env`/`file`), se Gemini è attivo (`ai`) e con quale modello (`ai_model`, `auto` finché non è stato scelto) |
| POST | `/api/login` | libero | `{"password":"…"}` → imposta il cookie. Errori: 401 password errata, 429 troppi tentativi |
| POST | `/api/logout` | libero | cancella il cookie |
| GET | `/api/state` | sessione | tutto lo stato: `rev`, `ratings`, `watch`, `dismissed`, `settings` (compresso con gzip se il browser lo accetta) |
| POST | `/api/ops` | sessione | `{"ops":[{"c":"ratings","k":"27205","v":{…}},{"c":"watch","k":"603","v":null}]}`; `v:null` elimina. Collezioni ammesse: `ratings`, `watch`, `dismissed`, `settings`. Restituisce `{"ok":true,"rev":N}`. Errori: 400 `bad_request` (con `detail`) se anche una sola operazione non è valida o se le operazioni sono più di 5000 o il corpo supera 4 MB: nulla viene applicato; 503 `shutting_down` mentre il server si arresta (`Retry-After`) |
| POST | `/api/config` | sessione | `{"tmdb_key":"…"}`: la verifica con TMDB e la salva (stringa vuota = rimuovi). 409 se è impostata in `.env` |
| GET | `/api/tmdb/<percorso>?…` | sessione | proxy verso `https://api.themoviedb.org/3/<percorso>` (solo i percorsi in lista bianca, altrimenti 404 `path_not_allowed`) |
| POST | `/api/ai/analyze` | sessione | `{"ids":[…], "cached_only":false}` (al massimo 40 film) → `{"analyses":{"id":{"nucleo","temi","atmosfera","ritmo","title","year"}}}`. Con `cached_only:true` restituisce solo le analisi già fatte, senza chiamare Gemini |
| GET | `/api/recs` | sessione | i consigli di Per te salvati (`items`, già senza i film votati, scartati o in lista), più `last_ok` (ultimo aggiornamento riuscito), `state` (`ok`, `running`, `error`), `error`, `liked`, `new_liked` (film amati dopo l'ultimo aggiornamento), `hour`, `days`. Senza chiave Gemini: `enabled:false` e nessun film |
| GET | `/`, `/index.html`, icone, manifest | libero | file statici |

Qualsiasi richiesta rivolta a un nome non ammesso (§10, "DNS rebinding") riceve 400: `{"error":"host_not_allowed","detail":"…"}` per le API, un breve testo per le pagine.

---

## 12. Configurazione (.env)

Il file in uso è **`/opt/cinegusto/.env`**. Per modificarlo:

```bash
sudo nano /opt/cinegusto/.env
sudo systemctl restart cinegusto
```

| Variabile | Predefinito | Descrizione |
|---|---|---|
| `APP_PASSWORD` | *(vuota)* | Password d'accesso. Vuota = nessuna password (sconsigliato). Evita `#`, `$` e gli spazi |
| `TMDB_KEY` | *(vuota)* | Chiave API v3 o token v4. Se impostata, ha la precedenza su quella inserita dall'app |
| `PORT` | `8080` | Porta su cui risponde l'app |
| `TZ` | `Europe/Rome` | Fuso orario per i log e i nomi dei backup |
| `SESSION_DAYS` | `365` | Durata dell'accesso su un dispositivo |
| `BACKUP_KEEP` | `14` | Backup giornalieri da conservare (0 = nessuna pulizia) |
| `CACHE_MB` | `16` | Memoria massima per la cache TMDB. Scendi a 8 se il server fa anche altro |
| `LOG_REQUESTS` | `0` | `1` = registra ogni richiesta HTTP nel log |
| `SECURE_COOKIE` | `0` | `1` solo se metti CineGusto dietro HTTPS (vedi §15) |
| `HOST` | `0.0.0.0` | Interfaccia di ascolto (avanzato: `127.0.0.1` = solo dal server stesso) |
| `ALLOWED_HOSTS` | *(vuota)* | Nomi in più con cui apri l'app, separati da virgola (per esempio `film.casa,cinegusto.lan`). Indirizzi IP, `localhost` e il nome del server (hostname, anche `.local`) vanno sempre bene. `*` disattiva il controllo (sconsigliato) |
| `DATA_DIR`, `PUBLIC_DIR` | impostati dal servizio | Cartella dati e cartella dei file dell'app |
| `TMDB_API_BASE` | `https://api.themoviedb.org/3` | Indirizzo dell'API (serve solo per i test) |
| `GEMINI_KEY` | *(vuota)* | Chiave di Google AI Studio. Vuota = Gemini spento: Per te non propone film (§3) |
| `RECS_HOUR` | `3` | Ora della notte (0-23, ora locale secondo `TZ`) in cui il server può aggiornare i consigli |
| `RECS_DAYS` | `2` | Giorni minimi tra due aggiornamenti dei consigli |
| `RECS_CHECK_SECONDS` | `60` | Ogni quanti secondi il server controlla se è il momento di aggiornare (serve ai test) |
| `GEMINI_MODEL` | *(vuota: automatico)* | Modello Gemini da usare. Vuota = il Flash stabile più recente disponibile per la chiave, scelto dal server |
| `GEMINI_API_BASE` | `https://generativelanguage.googleapis.com/v1beta` | Indirizzo dell'API Gemini (serve solo per i test) |

Cambiando password, tutti i dispositivi dovranno rifare l'accesso.

---

## 13. Gestione quotidiana: aggiornare, backup, log

### Aggiornare a una nuova versione
Copia il nuovo pacchetto sul server (§4) e rilancia lo script:
```bash
cd ~/cinegusto && sudo bash install.sh tuo-utente
```
Sostituisce l'app ma **mantiene** `/opt/cinegusto/.env` e `/opt/cinegusto/data`. Se la copia si interrompe (disco pieno, connessione persa) resta la versione installata prima.

### Backup
- **Automatici** in `/opt/cinegusto/data/backups/`, uno al giorno, gli ultimi 14.
- **Manuale completo** (dati, chiave e segreto), da fare ogni tanto e da tenere fuori dal server:
  ```bash
  sudo tar czf ~/cinegusto-backup-$(date +%F).tar.gz -C /opt/cinegusto data .env
  ```
  Poi copialo sul PC, da PowerShell: `scp tuo-utente@192.168.1.50:~/cinegusto-backup-*.tar.gz .`
- **Dall'app**: Impostazioni → Esporta backup (JSON con voti, liste e preferenze, senza chiave).

I dischi, alla lunga, si possono rovinare: un backup ogni tanto sul PC evita brutte sorprese.

### Ripristinare un backup giornaliero
```bash
sudo systemctl stop cinegusto
sudo cp /opt/cinegusto/data/backups/state-2026-11-28.json /opt/cinegusto/data/state.json
sudo chown tuo-utente:tuo-utente /opt/cinegusto/data/state.json
sudo systemctl start cinegusto
```

### Ripristinare un backup completo (anche su un disco nuovo)
Installa prima CineGusto (§5), poi:
```bash
sudo systemctl stop cinegusto
sudo tar xzf ~/cinegusto-backup-AAAA-MM-GG.tar.gz -C /opt/cinegusto
sudo chown -R tuo-utente:tuo-utente /opt/cinegusto/data
sudo systemctl start cinegusto
```

### Protezioni aggiuntive del servizio (facoltative)
`deploy/cinegusto-protezioni.conf` rende privati i file dei dati (`UMask=0077`), mette un tetto di 200 MB alla memoria e isola ancora di più il servizio dal sistema. Si aggiunge al servizio senza modificarlo e resta attivo anche dopo gli aggiornamenti:
```bash
cd ~/cinegusto
sudo mkdir -p /etc/systemd/system/cinegusto.service.d
sudo cp deploy/cinegusto-protezioni.conf /etc/systemd/system/cinegusto.service.d/protezioni.conf
sudo systemctl daemon-reload && sudo systemctl restart cinegusto
systemctl status cinegusto            # deve essere "active (running)"; poi apri l'app e dai un voto
```
Se il servizio non parte, toglile e tutto torna come prima:
```bash
sudo rm /etc/systemd/system/cinegusto.service.d/protezioni.conf
sudo systemctl daemon-reload && sudo systemctl restart cinegusto
```
Il tetto di memoria funziona solo se `cat /sys/fs/cgroup/cgroup.controllers` mostra `memory`; altrimenti viene ignorato senza danni.

### Log
```bash
journalctl -u cinegusto -f            # in tempo reale
journalctl -u cinegusto -n 100        # ultime 100 righe
```

### Disinstallare
```bash
cd ~/cinegusto
sudo bash uninstall.sh            # rimuove il servizio e l'app, tiene data/ e .env
sudo bash uninstall.sh --tutto    # rimuove TUTTO, dati compresi
```

Prima di cancellare, `--tutto` salva dati e `.env` in `~/cinegusto-dati-AAAA-MM-GG-hhmmss.tar.gz` (leggibile solo da te, perché contiene la password); se la copia non riesce non cancella nulla. Si ripristina come un backup completo (sopra). Quando non ti serve più, cancellala.

---

## 14. Risoluzione dei problemi

| Sintomo | Causa probabile e soluzione |
|---|---|
| Il browser non apre la pagina | Controlla che il servizio sia attivo (`systemctl status cinegusto`), che IP e porta siano giusti (`hostname -I`) e che il dispositivo sia sulla stessa rete (non sulla rete ospiti del router). Se hai un firewall attivo (`ufw`): `sudo ufw allow 8080/tcp` |
| `install.sh` termina con "Il servizio non risponde ancora" | Guarda il motivo con `journalctl -u cinegusto -n 50`. Spesso è la porta già usata da un altro programma: cambia `PORT` in `.env` e riavvia |
| Nei log: "La cartella dati … non è scrivibile" | `sudo chown -R tuo-utente:tuo-utente /opt/cinegusto/data` |
| Nei log: "Non riesco a leggere … CineGusto non parte" | Un file dei dati esiste ma non si legge, spesso dopo una copia fatta con `sudo` (il proprietario diventa root). Lancia il comando indicato nel log, di solito `sudo chown -R tuo-utente:tuo-utente /opt/cinegusto/data`: il servizio riparte da solo entro pochi secondi. Se il log parla di errore di input/output, il disco potrebbe essere rovinato: ripristina un backup su un disco nuovo (§13) |
| Nei log: "Backup giornaliero non riuscito" | Di solito il disco è pieno (`df -h`): libera spazio. I dati principali vengono salvati comunque |
| Nei log: "Richiesta a TMDB non valida" | La chiave o l'indirizzo di TMDB in `.env` contengono caratteri non validi: ricopia `TMDB_KEY` senza spazi né virgolette (e, se l'hai aggiunta, controlla `TMDB_API_BASE`), poi `sudo systemctl restart cinegusto` |
| In `data/` compare un file `….corrupt-…` | Il file aveva un contenuto non valido ed è stato messo da parte, non cancellato. Se nell'app mancano dei dati, ripristina un backup (§13) |
| La pagina mostra "Nome non riconosciuto" | Hai aperto l'app con un nome che il server non conosce (per esempio impostato su Pi-hole o sul router). Aggiungilo alla riga `ALLOWED_HOSTS` di `/opt/cinegusto/.env` e riavvia con `sudo systemctl restart cinegusto`; il nome rifiutato è scritto nel log. Con l'indirizzo IP funziona sempre |
| `$'\r': command not found` o simili | Fine riga di Windows in uno script copiato a mano: `sed -i 's/\r$//' nomefile.sh` e rilancia. `install.sh` e `uninstall.sh` si correggono da soli |
| La password giusta non funziona | Controlla il file in uso con `sudo cat /opt/cinegusto/.env`: niente virgolette, niente spazi, niente `#` o `$`. Dopo una modifica serve `sudo systemctl restart cinegusto` |
| "Chiave TMDB non valida" | Ricopia la chiave senza spazi in `/opt/cinegusto/.env` (oppure inseriscila dall'app) e verifica su themoviedb.org che sia attiva |
| "Il Raspberry non riesce a raggiungere TMDB" | Il server non ha accesso a internet o il DNS non risponde: prova `curl -I https://api.themoviedb.org` sul server |
| "Troppi tentativi" | Aspetta il tempo indicato: il blocco riguarda solo l'IP che ha sbagliato |
| "Gemini ha esaurito per ora i messaggi gratuiti" | Hai raggiunto il limite del piano gratuito (al minuto o al giorno): restano i consigli già salvati e il server riprova da solo (§9). Le tue quote sono su Google AI Studio |
| "La chiave Gemini non è valida" | Controlla `GEMINI_KEY` in `/opt/cinegusto/.env` (niente spazi né virgolette) e riavvia |
| "Il modello Gemini non è disponibile per la tua chiave" | Il modello scritto in `GEMINI_MODEL` è stato ritirato o non è incluso nel tuo piano. Togli la riga `GEMINI_MODEL` da `/opt/cinegusto/.env` e riavvia: il server sceglie da solo un modello disponibile. Nel log c'è il nome del modello rifiutato |
| "Gemini è sovraccarico in questo momento" | Succede col piano gratuito, nelle ore di punta. Il server riprova ogni 10 minuti per un'ora; poi restano i consigli precedenti e si riprova la notte dopo |
| Per te: "Per avere consigli nuovi valuta altri film che ti piacciono" | È normale: i consigli si aggiornano solo di notte, al massimo ogni 2 giorni e solo se nel frattempo hai dato 4 o 5 stelle a film nuovi (§9) |
| Per te: "I consigli arrivano da Gemini" e nessun film | Manca `GEMINI_KEY` nel file `.env` (§3) |
| "Gemini non è disponibile in questo momento (codice: …)" | Il codice dice cosa è successo; il dettaglio è nel log: `journalctl -u cinegusto -n 100 \| grep -i gemini` |
| I primi consigli ci mettono un po' | La prima volta Gemini analizza i film amati e poi propone: può volerci qualche minuto. La pagina li fa comparire da sola quando sono pronti |
| Locandine che non compaiono | Le carica il dispositivo direttamente da `image.tmdb.org`: controlla che il dispositivo navighi e che un ad-blocker (anche Pi-hole) non blocchi quel dominio |
| Pochi consigli o nessuno | Con "Solo sulle mie piattaforme" e poche piattaforme selezionate i risultati si riducono: aggiungine o disattiva il filtro. Più film voti, più i consigli diventano precisi |
| "Non sincronizzato" in alto | Il server non risponde: le modifiche restano in coda e partono da sole appena torna raggiungibile |
| "Memoria del browser piena" | Il browser non ha più spazio per la coda delle modifiche: tieni aperta l'app finché "Non sincronizzato" non sparisce, poi libera spazio dalle impostazioni del browser (dati dei siti) |
| "Una modifica non valida è stata scartata" | Il server ha rifiutato una voce non valida (per esempio rimasta in coda da un backup importato prima di questo aggiornamento): le altre modifiche sono salvate |
| L'app è lenta al primo uso | Normale all'inizio: la cache si riempie e le visite successive sono più rapide. Evita di tenere `LOG_REQUESTS=1` |
| Ho dimenticato la password | Leggila o cambiala con `sudo nano /opt/cinegusto/.env`, poi `sudo systemctl restart cinegusto` |

---

## 15. Sicurezza e limiti noti

- **Pensata per la rete di casa.** Il collegamento tra i dispositivi e il server è HTTP, quindi non cifrato: chi controlla la tua rete Wi-Fi potrebbe in teoria intercettare la password al momento dell'accesso. In una rete domestica protetta va bene così. **Non aprire la porta sul router verso internet.** Per accedere da fuori casa, la soluzione sicura è una VPN (per esempio WireGuard o Tailscale, disponibili per tutte le distribuzioni Linux). Se un giorno metti CineGusto dietro un reverse proxy con HTTPS (Caddy, Nginx), imposta `SECURE_COOKIE=1` e aggiungi il nome usato dal proxy ad `ALLOWED_HOSTS`.
- **La tua chiave TMDB è nel file `.env`**: non condividere la cartella del pacchetto così com'è. Se la chiave finisce per sbaglio in mani altrui, puoi rigenerarla da themoviedb.org.
- **Profilo unico**: chiunque conosca la password vede e modifica gli stessi dati.
- **Dati di TMDB**: alcune trame potrebbero non essere tradotte in italiano, e la disponibilità sulle piattaforme (fornita da JustWatch) può avere qualche giorno di ritardo rispetto ai cataloghi reali. Per la cache, una variazione può comparire nell'app fino a 6 ore dopo.
- **Temi in inglese**: le parole chiave di TMDB esistono solo in inglese.
- **Limiti di TMDB**: l'uso personale è gratuito. Il server rispetta i limiti di richieste (in caso di 429 rallenta e ritenta).
- **Gemini, piano gratuito**: Google può usare i testi inviati per migliorare i suoi servizi (vedi §3 per cosa viene inviato). I limiti gratuiti possono cambiare: se si esauriscono, restano i consigli già salvati. Un modello linguistico può sbagliare un'analisi o un motivo; i titoli invece sono sempre verificati su TMDB.
- **Solo film**: le serie TV non sono incluse.

---

## 16. Crediti

- Dati sui film, immagini e consigli: **[TMDB](https://www.themoviedb.org)**. *Questa app usa l'API di TMDB ma non è approvata né certificata da TMDB.*
- Disponibilità sulle piattaforme: **[JustWatch](https://www.justwatch.com)**, tramite TMDB.
- Analisi dei temi e consigli: **Gemini** di Google.
- Font: Big Shoulders Display e Instrument Sans (Google Fonts).
