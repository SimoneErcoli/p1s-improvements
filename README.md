# P1S Companion

Companion locale per **Bambu Lab P1S**: connessione MQTT su TLS, dashboard in italiano e storico persistente delle stampe. Backend FastAPI, archivio SQLite, interfaccia HTML/CSS/JavaScript senza build né dipendenze esterne nel browser.

Il Companion osserva la stampante; l'unico messaggio MQTT pubblicato è la richiesta iniziale di stato completo `pushing.pushall`, limitata a una ogni cinque minuti durante le riconnessioni automatiche. Non invia G-code, non avvia o interrompe stampe e non modifica il firmware. La telecamera usa una connessione TLS separata sulla porta 6000, aperta quando avvii l'anteprima.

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

## Statistiche, dettagli e CSV

Nella pagina **Storico stampe** puoi cercare per nome, selezionare un esito e filtrare per giorno iniziale/finale (incluso). I giorni vengono interpretati nel fuso orario del browser. Tutti i contatori e il CSV rispettano gli stessi filtri.

Le statistiche includono stampe osservate, completate e fallite, tempo osservato, durata media delle stampe completate e percentuale di successo **solo sugli esiti noti** (`FINISH` e `FAILED`). Esiti sconosciuti e sessioni attive non sono conteggiati nel denominatore della percentuale; senza esiti noti viene mostrato `—`.

Premi il nome di una stampa per aprire il dettaglio: stato, tempi osservati, avanzamento, eventuale codice errore, temperature minime/massime e grafico dei campioni ancora conservati. Lo storico delle stampe resta disponibile anche quando i relativi campioni sono scaduti. Per stampe lunghe il grafico viene ridotto a circa 720 punti distribuiti sull'intero intervallo; le statistiche delle temperature usano tutti i campioni conservati.

**Esporta CSV** scarica tutte le righe corrispondenti ai filtri, senza il limite di pagina. Il file usa UTF-8 con BOM, separatore `;` e date ISO in UTC. I nomi che potrebbero essere interpretati come formule da un foglio di calcolo vengono protetti con un apostrofo iniziale.

## Notifiche nella dashboard

La pagina **Notifiche** conserva gli ultimi eventi consultabili (fino a 50 per visualizzazione), con contatore dei non letti e filtro dedicato. **Segna tutte come lette** agisce sugli eventi fino all'ultimo ricevuto dalla dashboard, senza marcare come letti eventi successivi. Lo stato letto/non letto è condiviso fra le finestre del Companion e resta in SQLite dopo un riavvio.

Gli eventi includono completamento, fallimento e pausa di una stampa, nuovi errori/HMS, perdita e ripristino della connessione e telemetria ferma da più di 45 secondi. Messaggi MQTT ripetuti non generano notifiche ripetute della stessa transizione. Le nuove notifiche compaiono anche come messaggi temporanei mentre la dashboard è aperta; non vengono richiesti permessi del browser né inviate notifiche del sistema operativo, email o messaggi esterni. Gli eventi sono separati per stampante e demo e vengono raccolti solo quando il Companion è attivo.

## Telecamera della P1S

In **Panoramica**, premi **Avvia anteprima** nella scheda della telecamera. Il server si collega all'IP già configurato, sulla porta **TCP 6000**, con lo stesso codice LAN e verifica di CA/numero di serie usata per MQTT. Non serve inserire credenziali nel browser o installare FFmpeg.

La telecamera originale P1S è dichiarata a [1280 × 720, 0,5 fps](https://store.bblcdn.com/s5/default/78c105c0c92642a99e64b4b0b0f3ca6a.pdf), circa un'immagine ogni due secondi. La dashboard usa un **flusso MJPEG diretto**: ogni fotogramma disponibile viene inviato subito al browser, senza il precedente aggiornamento a intervalli di tre secondi. La scheda mostra gli FPS effettivamente ricevuti, misurati sugli ultimi 30 fotogrammi. Il Companion non aumenta la frequenza prodotta dalla telecamera e non genera fotogrammi interpolati.

Un solo collegamento alla stampante viene condiviso fra le finestre del Companion. Le immagini restano esclusivamente in memoria (un fotogramma), senza registrazioni o archivio su disco; un browser lento riceve il fotogramma più recente senza accumulare quelli precedenti. Il flusso al browser si chiude quando cambi pagina; dopo 20 secondi senza immagini vengono segnalate come non aggiornate. Le riconnessioni alla stampante sono automatiche. Se usi un reverse proxy, disabilita il buffering per `/api/camera/stream` (la risposta include già `X-Accel-Buffering: no`).

**Arresta** chiude il collegamento. L'anteprima si arresta anche quando cambi stampante/modalità o riavvii il Companion; dopo il riavvio va avviata nuovamente. Se non arrivano immagini, verifica la porta 6000 e le opzioni LAN del firmware. In demo viene mostrata un'illustrazione esplicitamente marcata come simulata, senza aprire collegamenti a una stampante.

Il protocollo è descritto in [OpenBambuAPI — Video, A1/P1](https://github.com/Doridian/OpenBambuAPI/blob/main/video.md#a1-and-p1). Questa integrazione riguarda la telecamera originale P1S; RTSPS dei modelli X1/P2/H2 non è incluso.

## Smart Filament Calibration

La pagina **Filamenti** conserva profili per marca, materiale/lotto, diametro filamento, ugello, piatto e condizioni di prova. Inserisci il range di temperatura dell'etichetta: il valore scelto deve rientrarvi e non può superare 300 °C; il piatto è limitato a 100 °C. Un profilo appena creato contiene valori iniziali, non una certificazione del materiale.

Il percorso prepara **piani di calibrazione** da generare e stampare in OrcaSlicer. Il Companion non genera modelli STL/3MF né avvia automaticamente test fisici. Le istruzioni e i valori del piano restano associati alla revisione del profilo usato:

- **Temperatura**: range del produttore, selezione del campione con il miglior compromesso osservato.
- **Rapporto di flusso**: YOLO usa `rapporto precedente + modificatore`; Pass 1 e Pass 2 usano `rapporto precedente × (100 + modificatore) / 100`. I metodi sono espliciti e non intercambiabili.
- **Pressure advance**: piano dei K da confrontare; registra il valore osservato sul test del tuo slicer.
- **Portata volumetrica**: individua la prima portata difettosa, poi il Companion propone un limite inferiore del margine scelto (default 10%). Esempio: primi difetti a 20 mm³/s → limite proposto 18 mm³/s. Se tutti i campioni riescono, estendi il piano e ripeti: il limite non è stato ancora individuato.

Inizia da una temperatura adatta e ripeti le prove dopo cambi importanti di ugello, temperatura, essiccazione o processo. La sequenza guidata è una traccia operativa: segui anche la [guida di calibrazione OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer/wiki/calibration_guide) e le indicazioni del produttore del filamento. Le istruzioni specifiche rimandano alle pagine ufficiali per [temperatura](https://github.com/OrcaSlicer/OrcaSlicer/wiki/temp_calib), [flow ratio](https://github.com/OrcaSlicer/OrcaSlicer/wiki/flow_ratio_calib), [pressure advance](https://github.com/OrcaSlicer/OrcaSlicer/wiki/pressure_advance_calib) e [portata](https://github.com/OrcaSlicer/OrcaSlicer/wiki/volumetric_speed_calib).

Per ogni sessione scegli **Valore individuato** oppure **Prova non conclusiva/fallita**, aggiungi note ed eventualmente l'ID di una stampa osservata. Il risultato è valutato dall'utente, non dalla telecamera o da un algoritmo di visione. La registrazione è immutabile: per correggere un risultato crea una nuova sessione, preservando la traccia delle prove.

Prima viene mostrato il valore calcolato; **Applica il valore al profilo locale** aggiorna il profilo in una transazione. Una revisione diversa da quella del test blocca l'applicazione, così un vecchio risultato non viene trasferito automaticamente a condizioni cambiate. L'azione non scrive nella P1S o nello slicer: trasferisci manualmente i valori al preset e il K nel controllo flow dynamics previsto dal tuo programma. **Esporta profilo JSON** salva profilo e sessioni per consultazione/backup; il file non è un preset direttamente importabile in OrcaSlicer o Bambu Studio.

## G-code Optimizer

La pagina **G-code Optimizer** accetta G-code testuale UTF-8/ASCII (`.gcode`, `.gco`, `.gc`) e file **`.3mf` / `.gcode.3mf` già affettati** da Bambu Studio o OrcaSlicer. I limiti predefiniti di **8 e 32 MB sono stati rimossi**, sia dall'interfaccia sia dal server. `GCODE_MAX_UPLOAD_MIB=0` (default) non impone un limite applicativo di dimensione; un valore positivo configura facoltativamente un unico limite, in MiB, per entrambi i formati. Il server restituisce la configurazione effettiva in `/api/gcode/limits` e la dashboard la rispetta. Non vengono supportati G-code binario o template non risolti.

Seleziona un profilo filamento se vuoi usare la sua portata massima registrata; la portata viene letta dal profilo, senza presumere che sia stata verificata con prove fisiche.

### Archivi 3MF

Alla selezione del file il Companion elenca i G-code `Metadata/plate_N.gcode` contenuti nell'archivio. Se c'è un solo piatto lo seleziona automaticamente; con più piatti richiede una scelta esplicita. Un `.3mf` contenente solo geometria/progetto non viene affettato: esegui lo slicing nel tuo programma ed esporta un `.gcode.3mf`.

Il download principale è un **`.gcode.3mf` aggiornato**; il pulsante **Solo G-code del piatto** permette anche di scaricare il file testuale estratto. Nell'archivio viene sostituito soltanto il G-code del piatto selezionato e il suo eventuale sidecar `.gcode.md5`: il checksum esistente viene prima verificato e poi aggiornato in formato esadecimale maiuscolo, secondo il [formato esportato da Bambu Studio](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/Format/bbs_3mf.cpp). Se non esiste un sidecar, non viene aggiunto.

Gli altri piatti, i modelli, le immagini e i file di configurazione restano invariati nel contenuto. Sono conservati ordine degli elementi, date, attributi, commenti e metadati ZIP; la ricompressione può cambiare i byte del contenitore. Se il G-code non cambia, l'archivio restituito è identico all'input. Le stime e le statistiche dello slicer restano quelle originali: un nuovo slicing sovrascrive le modifiche apportate al G-code.

Non viene eseguita estrazione sul filesystem o valutazione degli XML. Il server rifiuta archivi corrotti (CRC/MD5), cifrati, firmati, con percorsi non validi, collegamenti speciali, nomi duplicati/ambigui, compressioni diverse da ZIP stored/deflate o più di 2000 elementi. Gli altri elementi vengono copiati a blocchi; l'analizzatore mantiene in memoria il G-code selezionato e i dati necessari al rapporto, quindi i file grandi richiedono risorse proporzionate. La compatibilità di stampa va verificata sullo slicer/firmware in uso: il Companion non invia l'archivio alla stampante e non avvia stampe.

Le opzioni sono:

1. **Pulizia dei feedrate duplicati** (predefinita): rimuove parametri `F` che ripetono lo stato modale noto. Può ridurre la dimensione del file; non implica una riduzione dei tempi.
2. **Velocità spostamenti XY** (vuota per impostazione predefinita): imposta la velocità richiesta sui soli movimenti lineari XY senza estrusione/retrazione né variazione Z, con coordinate e modalità note. È limitata a 500 mm/s e agli eventuali limiti X/Y `M203` del file; considera il moltiplicatore `M220` semplice. Può accelerare o rallentare i tratti rispetto al file di partenza.
3. **Limite volumetrico dal profilo**: abbassa il feedrate degli spostamenti XY in estrusione che superano la portata registrata. Usa diametro filamento, delta E e moltiplicatori `M220`/`M221` semplici. Non modifica la quantità estrusa e può aumentare la durata in favore della regolarità di estrusione.

Il motore mantiene coordinate, valori E, ordine dei movimenti, temperature, ventole, accelerazioni e sequenze macchina. Dopo una variazione F ripristina il feedrate originale prima dei movimenti che non devono ereditarla o delle barriere non interpretabili. Riconosce `G90/G91`, `M82/M83` e `G92`; assume millimetri in assenza di `G20`, coerentemente con l'uso P1S. Lo stato iniziale di coordinate e modalità non viene inventato: i tratti non ricostruibili sono esclusi.

I blocchi condizionali Bambu `M622/M623` sono conservati senza modifiche e invalidano lo stato; i comandi opachi vengono preservati e segnalati. Archi, unità in pollici, estrusione volumetrica `M200` e altre modalità non supportate disabilitano le modifiche di velocità. Le stime non vengono prodotte con unità/E non interpretabili. File numerati/con checksum, template non risolti e blocchi condizionali non chiusi bloccano l'esportazione. Questo è un post-processore conservativo di feedrate, non uno slicer o una simulazione completa del firmware Bambu.

Il rapporto confronta dimensioni, movimenti analizzati/esclusi, picchi volumetrici, durata cinematica prima/dopo e modifiche alle righe (prime 200 se sono di più). Le durate sono `distanza / velocità` sui tratti noti: **non** comprendono accelerazioni, jerk, attese, limiti firmware, AMS o l'intero tempo di stampa. Tempi e avanzamenti precompilati nei commenti/M73 rimangono originali. Una riduzione teorica non è una promessa di risparmio reale.

**Usa esempio dimostrativo** permette di provare il confronto senza file: l'esempio è solo per analisi e non è scaricabile come programma di stampa. Con un file reale, rivedi il rapporto prima di scaricare il risultato e verifica il comportamento con una prova sulla macchina. Il Companion non carica file sulla P1S, non stampa e non altera il firmware. Le convenzioni lineari/modali sono documentate nelle fonti [G0/G1](https://marlinfw.org/docs/gcode/G000-G001.html), [M220](https://marlinfw.org/docs/gcode/M220.html) e [M221](https://marlinfw.org/docs/gcode/M221.html); i comandi proprietari non vengono equiparati automaticamente a quelli Marlin.

Profili, sessioni e analisi sono separati per sorgente (demo/numero di serie). Il database conserva profili e risultati, report con hash SHA-256 dell'input, estratti delle modifiche e file di output (testo o archivio binario), senza conservare una seconda copia completa dell'originale separata. Per i `.3mf`, il rapporto contiene anche piatto, percorso, hash del G-code ed elenco degli elementi modificati. Non c'è cancellazione automatica di questi dati; le ultime 100 sessioni per profilo e le ultime 20 analisi sono visibili nell'interfaccia. I backup SQLite comprendono anche questi dati. Le analisi testuali precedenti restano consultabili e scaricabili.

## API e sviluppo

| Endpoint | Contenuto |
| --- | --- |
| `GET /api/health` | Stato del servizio e della telemetria; HTTP 200 indica il servizio attivo anche se la stampante è offline |
| `GET /api/status` | Ultima telemetria, modalità, connessione e contatori |
| `GET /api/jobs?limit=20&offset=0&state=FINISH` | Storico paginato; filtro stato opzionale |
| `GET /api/jobs.csv` | Esportazione di tutte le stampe filtrate, in CSV |
| `GET /api/stats` | Statistiche sugli stessi filtri dello storico |
| `GET /api/jobs/{id}` | Dettaglio stampa, statistiche temperature e campioni conservati |
| `GET /api/telemetry?minutes=60` | Campioni recenti, massimo 720, finestra da 1 a 120 minuti |
| `GET /api/connection` | IP, numero di serie e presenza del codice salvato, senza codice |
| `POST /api/connection` | Salva `host`, `serial`, `access_code` e avvia il collegamento; codice vuoto riutilizza quello salvato per lo stesso seriale |
| `POST /api/connection/demo` | Interrompe il collegamento reale e attiva la demo |
| `GET /api/events?unread_only=true` | Eventi della sorgente attiva e totale non letti |
| `POST /api/events/read` | Marca letti gli eventi fino a `through_id` incluso |
| `GET /api/camera/status` | Stato e data dell'ultima immagine ricevuta |
| `POST /api/camera/start`, `POST /api/camera/stop` | Avvio/arresto dell'anteprima locale |
| `GET /api/camera/frame` | Ultima immagine recente; 503 se non disponibile |
| `GET /api/camera/stream` | Flusso MJPEG dei nuovi fotogrammi della camera reale, senza intervalli di polling |
| `GET/POST /api/filaments` | Elenco/creazione profili della sorgente attiva |
| `GET/PUT /api/filaments/{id}` | Profilo con sessioni / modifica con `revision` obbligatoria |
| `GET /api/filaments/{id}/export` | Archivio JSON di profilo e sessioni |
| `POST /api/filaments/{id}/calibrations` | Prepara il piano di prova (`kind`, range, passo, metodo, condizioni) |
| `POST /api/calibrations/{id}/result` | Registra esito, valore osservato, note e ID stampa opzionale |
| `POST /api/calibrations/{id}/apply` | Applica un risultato valido alla revisione locale di partenza |
| `GET /api/gcode/limits` | Limiti configurati; `null` indica assenza di limite applicativo in byte |
| `POST /api/gcode/plates?filename=file.3mf` | Upload raw del 3MF per elencare i piatti già affettati e verificare i checksum |
| `POST /api/gcode/analyze?filename=file.gcode` | Upload raw G-code/3MF, analisi e memorizzazione rapporto/output |
| `GET /api/gcode`, `GET /api/gcode/{id}` | Elenco delle ultime 20 analisi / rapporto completo |
| `GET /api/gcode/{id}/download` | Output nello stesso formato dell'input; `gcode_only=true` estrae il G-code dal 3MF |
| `GET /openapi.json` | Schema OpenAPI delle API (nessun servizio esterno per la documentazione) |

Storico, CSV e statistiche accettano `state`, `q` (nome), `from_ts` (timestamp Unix incluso) e `to_ts` (escluso). Il dettaglio di una risorsa di un'altra sorgente restituisce 404. Il database viene aggiornato automaticamente alla versione 3 per aggiungere profili, sessioni e analisi G-code, conservando tabelle e dati esistenti. L'upload G-code/3MF accetta `profile_id`, `plate_id`, `travel_speed` (mm/s), `cleanup`, `use_flow_limit` e `analysis_only`; il contenuto è il file raw, non multipart. `plate_id` è obbligatorio nei contenitori multipiatto.

```sh
source .venv/bin/activate
python -m pip install '.[dev]'
python -m pytest -q
node --check companion/static/app.js
```

I test verificano delta MQTT, riconnessioni, deduplicazione, ripresa dopo riavvio, esiti sconosciuti, isolamento dei dati, conservazione, API e identità TLS, oltre alla configurazione da interfaccia, protezione del codice, cambio modalità e ripristino in caso di errore. Includono filtri, CSV e protezione dalle formule, statistiche, dettagli e riduzione dei campioni, eventi letti/non letti, pacchetti telecamera frammentati, limiti dei fotogrammi ed errori TLS. Per il laboratorio verificano formule YOLO/Pass 1/Pass 2, margini, limiti, revisioni e applicazioni atomiche; per il G-code, modalità assolute/relative, G92, ripristini F, moltiplicatori, limiti volumetrici, barriere, file non supportati e upload/download. I test non richiedono la stampante né una connessione cloud e non certificano la qualità delle stampe: servono prove fisiche sui materiali e sul firmware in uso.

Struttura: `companion/mqtt.py` gestisce il trasporto, `telemetry.py` ricompone lo stato e segue le stampe, `store.py` persiste i dati, `app.py` espone API e interfaccia, `static/` contiene la dashboard. `requirements.lock` fissa le dipendenze runtime risolte per questa versione.

## Riferimenti e prossimi passi

Il trasporto si basa sulla documentazione community [OpenBambuAPI — MQTT](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md), sulle [indicazioni TLS](https://github.com/Doridian/OpenBambuAPI/blob/main/tls.md) e sul client [Eclipse Paho MQTT](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html). Non viene importato codice da ha-bambulab.

Possibili estensioni successive: generazione diretta dei modelli di test, importazione di preset slicer e rilevamento anomalie. FTPS, registrazione video, valutazione AI dei campioni, riscrittura dei percorsi G-code e comandi di controllo della macchina non fanno parte di questa versione. Progetto indipendente, non affiliato a Bambu Lab.
