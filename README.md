# P1S Companion

Companion locale per **Bambu Lab P1S**: connessione MQTT su TLS, dashboard in italiano e storico persistente delle stampe. Backend FastAPI, archivio SQLite, interfaccia HTML/CSS/JavaScript senza build né dipendenze esterne nel browser.

Questa prima versione osserva la stampante; l'unico messaggio pubblicato è la richiesta iniziale di stato completo `pushing.pushall`, limitata a una ogni cinque minuti anche durante le riconnessioni. Non invia G-code, non avvia o interrompe stampe e non modifica il firmware.

## Avvio rapido — demo

Richiede Python 3.11 o successivo. Dalla cartella del progetto:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp .env.example .env
uvicorn companion.app:create_app --factory --host 127.0.0.1 --port 8000
```

Apri [http://127.0.0.1:8000](http://127.0.0.1:8000). La demo genera temperature e cicli di stampa di sei minuti, con preparazione, stampa, pausa e completamento. Lo storico si popola con le sessioni osservate; non vengono aggiunte stampe fittizie retrodatate.

## Collegare la P1S dall'interfaccia

1. Collega computer e stampante alla stessa rete, con accesso alla porta TCP 8883 della P1S. È consigliabile riservare un IP alla stampante nel router.
2. Recupera **IP**, **numero di serie** e **codice di accesso LAN** nelle impostazioni della stampante/Bambu Studio. Abilita la modalità di accesso LAN appropriata per il firmware installato. LAN Only esclude i servizi cloud; su firmware che lo prevedono può essere necessaria anche Developer Mode. I menu e le restrizioni dipendono dalla versione: verifica la [documentazione di configurazione ha-bambulab](https://docs.page/greghesp/ha-bambulab/setup).
3. Apri **Connessione**, inserisci IP, numero di serie e codice LAN e premi **Salva e collega**. Non serve riavviare il server. La CA pubblica Bambu è già inclusa nel progetto.
4. Attendi lo stato **Connessa** e l'arrivo della telemetria. Il salvataggio della configurazione avvia un tentativo asincrono: non indica che la stampante abbia già accettato il codice. La pagina mostra eventuali errori di collegamento o autenticazione. Con un numero di serie errato la sottoscrizione può essere accettata ma restare priva di dati.

La configurazione viene salvata in `data/connection.json` (accanto al database se `COMPANION_DB` è personalizzato), con permessi `0600` e scrittura atomica. Il codice non viene mai restituito dalle API. Lascia il campo codice vuoto per riutilizzare quello già salvato **con lo stesso numero di serie**. Il pulsante **Usa demo** interrompe il collegamento reale mantenendo i dati per il prossimo utilizzo. Le impostazioni salvate dall'interfaccia hanno precedenza sui campi di connessione di `.env` dopo un riavvio. I dati della demo e quelli della P1S restano separati.

L'applicazione accetta accesso HTTP solo da `localhost` e `127.0.0.1`; le modifiche della connessione sono protette da richieste browser provenienti da altri siti. Usa la pagina solo sul computer del Companion o attraverso il tunnel SSH descritto sotto.

### Configurazione avanzata tramite ambiente

In alternativa al modulo, puoi impostare `.env` (se non esiste già una configurazione salvata dall'interfaccia):

   ```dotenv
   COMPANION_MODE=live
   P1S_HOST=192.168.1.100
   P1S_SERIAL=NUMERODISERIE
   P1S_ACCESS_CODE=CODICELAN
   P1S_CA_FILE=
   ```

Riavvia il server dopo modifiche manuali a `.env`. Per una CA personalizzata indica il suo percorso in `P1S_CA_FILE`; il modulo usa la CA inclusa se il percorso non esiste.

Il codice LAN resta sul server nei file locali esclusi da Git. Se lo inserisci anche in `.env`, proteggi quel file con `chmod 600 .env`. La connessione usa autenticazione `bblp`, verifica della catena CA e **numero di serie come identità TLS/SNI**, anche quando la connessione TCP usa un IP. Non serve disabilitare la verifica TLS. Per la vecchia CA Bambu viene disattivata solo la verifica X.509 strict introdotta nelle versioni recenti di Python, mantenendo verifica di catena e identità.

L'integrazione con la stampante reale va verificata sul firmware specifico: i protocolli LAN descritti dalla community possono cambiare. Questa versione è verificabile senza hardware in modalità demo e con test automatici; non equivale a una certificazione su P1S fisica.

## Docker / Raspberry Pi

Con Docker Engine e Compose, crea `.env` come sopra e avvia:

```sh
mkdir -p certs
cp .env.example .env
docker compose up --build -d
docker compose logs -f companion
```

Il Dockerfile usa Python 3.12 slim ed è compatibile con le immagini base Linux amd64 e arm64 (Raspberry Pi con OS a 64 bit). Puoi collegare la stampante dalla pagina **Connessione**: configurazione e database restano nel volume persistente. Per una CA personalizzata imposta nel `.env` `P1S_CA_FILE=/app/certs/bambu-ca.pem`; il certificato sul computer va in `certs/bambu-ca.pem`, montato in sola lettura. Non sovrascrivere un `.env` già configurato quando aggiorni.

La porta web è pubblicata su **127.0.0.1:8000**. Il volume `companion-data` conserva SQLite anche quando il container viene ricreato. Non usare più worker o più istanze sullo stesso archivio: un solo processo deve raccogliere i dati di una stampante.

La dashboard non ha autenticazione HTTP ed è pensata per l'accesso locale. Per consultarla da un altro computer puoi usare un tunnel SSH verso l'host del Companion:

```sh
ssh -L 8000:127.0.0.1:8000 utente@host-companion
```

Poi apri `http://127.0.0.1:8000` sul tuo computer. Non esporre la porta direttamente su Internet.

## Cosa viene conservato

- **Telemetria**: ugello, target ugello, piatto, target piatto, camera se disponibile, avanzamento, layer, tempo residuo, ventola pezzo, Wi-Fi, codice errore e segnalazioni HMS. I valori assenti restano `—`.
- **Campioni**: un campione al massimo ogni `SAMPLE_SECONDS` (default 10); conservazione `RETENTION_DAYS` (default 30). Pulizia oraria all'arrivo di nuovi dati. La cancellazione rende spazio riutilizzabile nel database senza ridurre automaticamente il file SQLite.
- **Stampe**: nome, identità disponibile, stato, prima/ultima osservazione, fine osservata, avanzamento ed errore. Nessuna scadenza automatica per lo storico.
- **Separazione**: demo e singoli numeri di serie hanno archivi logici separati nello stesso database.

Gli aggiornamenti P1S sono parziali: vengono ricomposti fino alla disconnessione. Dopo 45 secondi senza dati la dashboard segnala telemetria non aggiornata. La riconnessione MQTT ha un ritardo progressivo da 2 a 60 secondi.

Una stampa già in corso all'avvio viene registrata dal primo dato osservato; una sessione aperta viene ripresa dopo il riavvio se l'identità corrisponde. I tempi indicati sono l'intervallo osservato e possono includere disconnessioni durante la stessa sessione. Se la stampante torna inattiva o passa a una stampa diversa senza evento finale, la precedente assume **esito sconosciuto**, non "fallita". Un evento `FINISH` ricevuto all'avvio senza una sessione aperta non crea una stampa retroattiva. Stampe locali ripetute con stesso nome e senza ID non sono sempre distinguibili se l'intero cambio stampa avviene durante una disconnessione.

SQLite usa WAL. Per un backup coerente usa la funzione backup di SQLite o ferma il Companion prima di copiare il database (considerando anche gli eventuali file `-wal` e `-shm`).

## API e sviluppo

| Endpoint | Contenuto |
| --- | --- |
| `GET /api/health` | Stato del servizio e della telemetria; HTTP 200 indica il servizio attivo anche se la stampante è offline |
| `GET /api/status` | Ultima telemetria, modalità, connessione e contatori |
| `GET /api/jobs?limit=20&offset=0&state=FINISH` | Storico paginato; filtro stato opzionale |
| `GET /api/telemetry?minutes=60` | Campioni recenti, massimo 720, finestra da 1 a 120 minuti |
| `GET /api/connection` | IP, numero di serie e presenza del codice salvato, senza codice |
| `POST /api/connection` | Salva `host`, `serial`, `access_code` e avvia il collegamento; codice vuoto riutilizza quello salvato per lo stesso seriale |
| `POST /api/connection/demo` | Interrompe il collegamento reale e attiva la demo |
| `GET /openapi.json` | Schema OpenAPI delle API (nessun servizio esterno per la documentazione) |

```sh
source .venv/bin/activate
python -m pip install '.[dev]'
python -m pytest -q
node --check companion/static/app.js
```

I test verificano delta MQTT, riconnessioni, deduplicazione, ripresa dopo riavvio, esiti sconosciuti, isolamento dei dati, conservazione, API e identità TLS, oltre alla configurazione da interfaccia, protezione del codice, cambio modalità e ripristino in caso di errore. I test non richiedono la stampante né una connessione cloud.

Struttura: `companion/mqtt.py` gestisce il trasporto, `telemetry.py` ricompone lo stato e segue le stampe, `store.py` persiste i dati, `app.py` espone API e interfaccia, `static/` contiene la dashboard. `requirements.lock` fissa le dipendenze runtime risolte per questa versione.

## Riferimenti e prossimi passi

Il trasporto si basa sulla documentazione community [OpenBambuAPI — MQTT](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md), sulle [indicazioni TLS](https://github.com/Doridian/OpenBambuAPI/blob/main/tls.md) e sul client [Eclipse Paho MQTT](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html). Non viene importato codice da ha-bambulab.

Possibili estensioni successive: profili filamento, esportazione dello storico, integrazione camera e rilevamento anomalie. FTPS, video, ottimizzazione G-code e comandi di controllo non fanno parte di questa prima versione. Progetto indipendente, non affiliato a Bambu Lab.
