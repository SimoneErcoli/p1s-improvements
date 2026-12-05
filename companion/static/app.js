"use strict";
const $ = id => document.getElementById(id);
const states = {PREPARE:"Preparazione",RUNNING:"In stampa",PAUSE:"In pausa",SLICING:"Elaborazione",FINISH:"Completata",FAILED:"Fallita",IDLE:"Pronta",UNKNOWN:"Esito sconosciuto"};
let page = 0, filter = "", activeView = "overview", historyRevision = 0;
let connectionBusy = false, configLoaded = false;
let currentSource = null, sourceRevision = 0, lastEventId = null, latestEventId = 0, lastCameraFrame = null, cameraBusy = false, cameraEnabled = false, detailRevision = 0;
const formatNumber = v => v == null ? "—" : new Intl.NumberFormat("it-IT", {maximumFractionDigits:1}).format(v);
const formatDate = ts => ts == null ? "—" : new Date(ts * 1000).toLocaleString("it-IT", {day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
const duration = seconds => {if(seconds == null) return "—"; const m = Math.max(0, Math.round(seconds/60)); return m < 60 ? `${m} min` : `${Math.floor(m/60)} h ${m%60} min`;};
function node(tag, text, className) { const el = document.createElement(tag); if(text != null) el.textContent = text; if(className) el.className = className; return el; }
function pill(text, warn = false, error = false) { return node("span", text, "pill" + (error ? " error" : warn ? " warn" : "")); }
function badge(id, text, warn=false, error=false){ const el=$(id); el.textContent=text; el.className="pill"+(error?" error":warn?" warn":""); }
async function get(path){const res=await fetch(path,{cache:"no-store"});if(!res.ok) throw new Error(`HTTP ${res.status}`);return res.json();}
function route(){
  const view=location.hash.slice(1)||"overview";
  activeView=["overview","history","connection","notifications","filaments","optimizer"].includes(view)?view:"overview";
  document.querySelectorAll(".view").forEach(el=>{el.hidden=el.id!==activeView;});
  document.querySelectorAll(".nav-link").forEach(el=>{el.classList.toggle("active",el.dataset.view===activeView); if(el.dataset.view===activeView) el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");});
  $("page-name").textContent={overview:"Panoramica",history:"Storico stampe",connection:"Connessione",notifications:"Notifiche",filaments:"Filamenti",optimizer:"G-code Optimizer"}[activeView];
  if(["filaments","optimizer"].includes(activeView)&&window.loadFilamentLab)window.loadFilamentLab().catch(()=>{});
  if(activeView==="optimizer"&&window.loadOptimizerHistory)window.loadOptimizerHistory().catch(()=>{});
  if(activeView==="history") loadHistory().catch(()=>{$("api-error").hidden=false;});
  if(activeView==="connection"&&!configLoaded) loadConnection().catch(()=>connectionFeedback("Impossibile leggere la configurazione. Riprova tra pochi secondi.",true));
  if(activeView==="notifications")loadEvents().catch(()=>{});
  if(activeView==="overview")loadCamera().catch(()=>{});
  else {$("camera-image").removeAttribute("src");lastCameraFrame=null;}
}
function connectionFeedback(message,error=false){$("connection-feedback").textContent=message;$("connection-feedback").classList.toggle("error",error);}
function populateConnection(data){
  $("printer-host").value=data.host||"";$("printer-serial").value=data.serial||"";$("printer-code").value="";
  $("printer-code").required=!data.has_access_code;
  $("printer-code").placeholder=data.has_access_code?"Lascia vuoto per mantenere il codice salvato":"Codice LAN della stampante";
  $("code-help").textContent=data.has_access_code?"Codice già salvato sul server. Lascialo vuoto per riutilizzarlo con lo stesso numero di serie.":"Il codice viene salvato solo sul server locale.";
  configLoaded=true;
}
async function loadConnection(){populateConnection(await get("/api/connection"));}
async function changeConnection(path,payload){
  if(connectionBusy)return;
  connectionBusy=true;$("connect-button").disabled=true;$("demo-button").disabled=true;
  connectionFeedback(path.endsWith("/demo")?"Attivazione demo…":"Salvataggio e avvio della connessione…");
  try{
    const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload||{})});
    const data=await response.json();
    if(!response.ok){const detail=Array.isArray(data.detail)?data.detail.map(e=>e.msg).join(". "):data.detail;throw new Error(detail||"Collegamento non riuscito.");}
    populateConnection(data);connectionFeedback(data.message);
    $("printer-code").type="password";$("toggle-code").textContent="Mostra";$("toggle-code").setAttribute("aria-pressed","false");$("toggle-code").setAttribute("aria-label","Mostra codice LAN");
    page=0;tick=0;historyRevision++;
    renderJobs("recent-jobs",{items:[]});renderChart([]);
    renderStatus(await get("/api/status"));
  }catch(error){connectionFeedback(error.message||"Il Companion non risponde. Riprova.",true);}
  finally{connectionBusy=false;$("connect-button").disabled=false;$("demo-button").disabled=false;}
}
function renderStatus(data){
  const source=`${data.mode}:${data.printer.host||"demo"}`;
  if(source!==currentSource){
    currentSource=source;sourceRevision++;lastEventId=null;latestEventId=0;lastCameraFrame=null;cameraEnabled=false;
    $("camera-image").hidden=true;$("camera-image").removeAttribute("src");$("camera-placeholder").hidden=false;
    $("events-list").replaceChildren();$("toast-region").replaceChildren();detailRevision++;
    if($("job-dialog").open)$("job-dialog").close();
    tick=0;
    if(window.resetFilamentLab)window.resetFilamentLab();
  }
  const t=data.telemetry, fresh=data.connected&&!data.stale;
  $("demo-notice").hidden=data.mode!=="demo";
  badge("mode-badge",data.mode==="demo"?"MODALITÀ DEMO":"CONNESSIONE LOCALE",data.mode==="demo");
  const label=!data.connected?"Disconnessa":data.stale?"In attesa di telemetria":"Connessa";
  badge("connection-badge",label,!fresh); badge("setup-status",label,!fresh);
  $("live-dot").classList.toggle("off",!fresh);
  $("live-label").textContent=fresh?"Aggiornamento automatico":"In attesa di dati aggiornati";
  badge("state-badge",states[t.state]||t.state,t.state==="PAUSE"||!fresh,t.state==="FAILED");
  $("job-name").textContent=t.name||"Nessuna stampa in corso";
  $("job-description").textContent=!fresh?"I valori non sono in tempo reale.":t.state==="FINISH"?"Stampa terminata. Pronta per la prossima idea.":"Stato ricevuto direttamente dalla stampante";
  $("progress").replaceChildren(document.createTextNode(formatNumber(t.progress)),node("small","%"));
  $("progress-bar").value=Math.max(0,Math.min(100,t.progress||0));
  $("remaining").textContent=duration(t.remaining_minutes==null?null:t.remaining_minutes*60);
  $("layers").textContent=`${formatNumber(t.layer)} / ${formatNumber(t.total_layers)}`;
  $("fan").textContent=t.fan_percent==null?"—":`${t.fan_percent}%`;
  $("wifi").textContent=t.wifi||"—";
  for(const field of ["nozzle","bed","chamber"]) $(field).replaceChildren(document.createTextNode(formatNumber(t[field])),node("small"," °C"));
  for(const field of ["nozzle","bed"]) $(`${field}-target`).textContent=`Target ${formatNumber(t[`${field}_target`])} °C`;
  $("job-note").textContent=t.print_error?`Errore stampante: ${t.print_error}. Controlla il display della P1S.`:t.hms.length?`${t.hms.length} segnalazioni HMS: controlla il display della stampante.`:"ⓘ Telemetria locale. Nessun comando di movimento inviato.";
  $("printer-address").textContent=data.printer.host||"Sorgente dati simulata";
  $("setup-mode").textContent=data.mode==="demo"?"Demo · nessuna stampante connessa":"Live · stampante reale";
  $("setup-host").textContent=data.printer.host||"Non configurato (demo)";
  $("setup-seen").textContent=formatDate(data.last_seen);
  $("setup-error").textContent=data.error||(!fresh?"In attesa di telemetria. Verifica le impostazioni e la connessione LAN.":"Telemetria ricevuta correttamente. Le riconnessioni sono automatiche.");
}
function renderJobs(id, data){
  const container=$(id);
  if(!data.items.length){const empty=node("div",null,"empty-state");empty.append(node("strong","Una nuova storia inizia con una stampa."),node("p",filter&&id==="history-jobs"?"Nessuna stampa corrisponde al filtro selezionato.":"Le stampe osservate dal Companion compariranno qui, anche dopo un riavvio."));container.replaceChildren(empty);return;}
  const table=node("table"), head=node("thead"), header=node("tr");
  for(const title of ["Nome stampa","Prima osservazione","Durata osservata","Avanzamento","Stato"]) header.append(node("th",title));
  head.append(header);table.append(head);const body=node("tbody");
  for(const job of data.items){const tr=node("tr");const name=node("td");const link=node("button",job.name,"job-detail-link");link.type="button";link.title=`Apri dettaglio: ${job.name}`;link.addEventListener("click",()=>showJob(job.id));name.append(link);tr.append(name,node("td",formatDate(job.started_at)),node("td",duration((job.ended_at??job.updated_at)-job.started_at)),node("td",`${formatNumber(job.progress)}%`));const status=node("td");status.append(pill(states[job.state]||job.state,["UNKNOWN","PAUSE"].includes(job.state),job.state==="FAILED"));tr.append(status);body.append(tr);}
  table.append(body);container.replaceChildren(table);
}
function filterQuery(){
  const params=new URLSearchParams();if(filter)params.set("state",filter);
  const from=$("history-from").value,to=$("history-to").value;
  if(from&&to&&from>to)throw new Error("Il giorno finale deve essere uguale o successivo a quello iniziale.");
  if(from)params.set("from_ts",new Date(`${from}T00:00:00`).getTime()/1000);
  if(to){const nextDay=new Date(`${to}T00:00:00`);nextDay.setDate(nextDay.getDate()+1);params.set("to_ts",nextDay.getTime()/1000);}
  const search=$("history-search").value.trim();if(search)params.set("q",search);
  return params.toString();
}
function renderStats(stats){
  $("stat-total").textContent=stats.total;$("stat-completed").textContent=stats.completed;$("stat-failed").textContent=stats.failed;$("stat-time").textContent=duration(stats.observed_seconds);
  $("stat-success").textContent=stats.success_rate==null?"—":`${formatNumber(stats.success_rate)}%`;
  $("stat-average").textContent=duration(stats.average_seconds);
}
async function loadHistory(){
  const revision=++historyRevision;
  const source=sourceRevision;
  let query;
  try{query=filterQuery();$("history-error").hidden=true;$("export-csv").href=`/api/jobs.csv?${query}`;$("export-csv").removeAttribute("aria-disabled");}
  catch(error){$("history-error").hidden=false;$("history-error").textContent=error.message;$("export-csv").removeAttribute("href");$("export-csv").setAttribute("aria-disabled","true");return;}
  const [data,stats]=await Promise.all([get(`/api/jobs?limit=20&offset=${page*20}&${query}`),get(`/api/stats?${query}`)]);
  if(revision!==historyRevision||source!==sourceRevision)return;
  renderStats(stats);
  renderJobs("history-jobs",data);
  $("history-count").textContent=data.total?`${page*20+1}–${Math.min((page+1)*20,data.total)} di ${data.total} stampe`:"0 stampe";
  $("previous").disabled=page===0;$("next").disabled=(page+1)*20>=data.total;
}
const svgNode=(tag,attrs)=>{const el=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);return el;};
function renderChart(items,target="temperature-chart",fromTs=null,toTs=null){
  const svg=$(target);svg.replaceChildren();
  const now=Date.now()/1000,start=fromTs??now-3600,end=toTs??now,x=t=>40+(t-start)/Math.max(1,end-start)*950,y=v=>170-v/300*160;
  for(const temp of [0,100,200,300]){svg.append(svgNode("line",{x1:40,y1:y(temp),x2:990,y2:y(temp),stroke:"#303b2b","stroke-width":1,"stroke-dasharray":"3 6"}));const label=svgNode("text",{x:0,y:y(temp)+3,fill:"#839278","font-size":10});label.textContent=`${temp}°`;svg.append(label);}
  $(target==="temperature-chart"?"chart-empty":"detail-chart-empty").hidden=items.some(s=>s.nozzle!=null||s.bed!=null);
  for(const [field,color]of [["nozzle","#c8f589"],["bed","#d6b17c"]]){
    let path="",previous=null;
    for(const s of items){if(s[field]==null||s.timestamp<start){previous=null;continue;}const move=previous==null||s.timestamp-previous>45;path+=`${move?"M":"L"}${x(s.timestamp).toFixed(2)},${y(Math.min(300,Math.max(0,s[field]))).toFixed(2)} `;previous=s.timestamp;svg.append(svgNode("circle",{cx:x(s.timestamp),cy:y(Math.min(300,Math.max(0,s[field]))),r:1.6,fill:color}));}
    if(path)svg.append(svgNode("path",{d:path,fill:"none",stroke:color,"stroke-width":2,"stroke-linejoin":"round"}));
  }
}
async function showJob(id){
  const revision=++detailRevision,source=sourceRevision,dialog=$("job-dialog");
  $("detail-title").textContent="Caricamento…";$("detail-content").replaceChildren();renderChart([],"detail-chart");
  if(!dialog.open)dialog.showModal();
  try{
    const data=await get(`/api/jobs/${id}`);if(revision!==detailRevision||source!==sourceRevision)return;
    const {job,summary,samples}=data;$("detail-title").textContent=job.name;
    const meta=node("p",`Prima osservazione: ${formatDate(job.started_at)} · Ultima: ${formatDate(job.updated_at)} · Fine: ${formatDate(job.ended_at)}`,"detail-meta");
    const grid=node("div",null,"stats-grid");
    for(const [label,value]of [["Stato",states[job.state]||job.state],["Durata osservata",duration((job.ended_at??job.updated_at)-job.started_at)],["Avanzamento",`${formatNumber(job.progress)}%`],["Campioni conservati",summary.sample_count],["Ugello · minimo / massimo",`${formatNumber(summary.nozzle_min)} / ${formatNumber(summary.nozzle_max)} °C`],["Piatto · minimo / massimo",`${formatNumber(summary.bed_min)} / ${formatNumber(summary.bed_max)} °C`]]){const card=node("article",null,"card stat");card.append(node("span",label),node("strong",value));grid.append(card);}
    $("detail-content").replaceChildren(meta,grid);
    if(job.error)$("detail-content").append(node("p",`Codice errore: ${job.error}. Controlla il display della P1S.`,"detail-error"));
    renderChart(samples,"detail-chart",job.started_at,Math.max(job.started_at+1,job.ended_at??job.updated_at));
  }catch{if(revision===detailRevision){$("detail-title").textContent="Dettaglio non disponibile";$("detail-content").append(node("p","Impossibile caricare questa stampa. Riprova.","detail-error"));}}
}
function renderEvents(data){
  $("top-unread").textContent=data.unread;$("nav-unread").textContent=data.unread;$("nav-unread").hidden=!data.unread;
  $("notification-link").setAttribute("aria-label",`Apri notifiche: ${data.unread} non lette`);$("mark-read").disabled=!data.unread;
  if(data.items.length)latestEventId=Math.max(latestEventId,...data.items.map(e=>e.id));
  if(lastEventId!==null){for(const event of data.items.filter(e=>e.id>lastEventId&&e.read_at==null).reverse().slice(-3)){const toast=node("div",event.message,"card toast");$("toast-region").append(toast);setTimeout(()=>toast.remove(),8000);}}
  lastEventId=Math.max(lastEventId||0,latestEventId);
  const list=$("events-list");list.replaceChildren();
  if(!data.items.length){list.append(node("div",$("unread-only").checked?"Nessuna notifica da leggere.":"Gli eventi della stampante compariranno qui.","card empty-state"));return;}
  for(const event of data.items){const card=node("article",null,`card event-item ${event.level}${event.read_at==null?" unread":""}`),body=node("div");body.append(node("p",event.message),node("small",`${formatDate(event.timestamp)}${event.read_at==null?" · Non letta":" · Letta"}`));if(event.job_id){const button=node("button","Dettagli stampa ↗");button.type="button";button.addEventListener("click",()=>showJob(event.job_id));body.append(button);}card.append(body);list.append(card);}
}
async function loadEvents(){const source=sourceRevision;const data=await get(`/api/events?unread_only=${$("unread-only").checked}`);if(source===sourceRevision)renderEvents(data);}
function renderCamera(data){
  cameraEnabled=data.enabled;$("camera-start").disabled=cameraBusy||data.enabled;$("camera-stop").disabled=cameraBusy||!data.enabled;
  const fresh=data.enabled&&data.connected&&!data.stale;
  badge("camera-badge",!data.enabled?"Anteprima spenta":data.mode==="demo"?"Immagine DEMO":fresh?"Immagini in arrivo":"In attesa",!fresh);
  $("camera-message").textContent=data.error||(!data.enabled?"Le immagini non vengono salvate su disco.":data.mode==="demo"?"Anteprima simulata: nessuna immagine della stampante reale.":fresh?`Flusso diretto · ${data.received_fps==null?"misurazione FPS in corso":`${formatNumber(data.received_fps)} fps ricevuti`}. Ogni nuovo fotogramma viene mostrato appena arriva.`:"Connessione alla telecamera in corso. L’arrivo della prima immagine può richiedere alcuni secondi.");
  if(!fresh){$("camera-image").hidden=true;$("camera-placeholder").hidden=false;}
  if(!data.enabled){$("camera-image").removeAttribute("src");lastCameraFrame=null;}
  else if(activeView==="overview"){
    const url=data.mode==="live"?`/api/camera/stream?session=${data.session}`:`/api/camera/frame?session=${data.session}`;
    if($("camera-image").getAttribute("src")!==url){lastCameraFrame=data.last_frame;$("camera-image").src=url;}
    if(fresh){$("camera-image").hidden=false;$("camera-placeholder").hidden=true;}
  }
}
async function loadCamera(){const source=sourceRevision;const data=await get("/api/camera/status");if(source===sourceRevision)renderCamera(data);}
async function changeCamera(action){
  if(cameraBusy)return;cameraBusy=true;$("camera-start").disabled=true;$("camera-stop").disabled=true;
  try{const response=await fetch(`/api/camera/${action}`,{method:"POST"});if(!response.ok)throw new Error();renderCamera(await response.json());}
  catch{$("camera-message").textContent="Impossibile aggiornare la telecamera. Riprova tra pochi secondi.";}
  finally{cameraBusy=false;$("camera-start").disabled=cameraEnabled;$("camera-stop").disabled=!cameraEnabled;}
}
let tick=0;
async function refresh(){
  try{
    const data=await get("/api/status");renderStatus(data);
    await Promise.all([loadEvents().catch(()=>{}),loadCamera().catch(()=>{})]);
    if(tick%5===0){const [recent,telemetry]=await Promise.all([get("/api/jobs?limit=5"),get("/api/telemetry")]);renderJobs("recent-jobs",recent);renderChart(telemetry.items);if(activeView==="history")await loadHistory();}
    $("api-error").hidden=true;tick++;
  }catch{ $("api-error").hidden=false;$("live-label").textContent="Companion non raggiungibile";$("live-dot").classList.add("off");badge("connection-badge","Dati non aggiornati",true); }
  setTimeout(refresh,3000);
}
window.addEventListener("hashchange",route);
$("close-detail").addEventListener("click",()=>{detailRevision++;$("job-dialog").close();});
$("job-dialog").addEventListener("cancel",()=>{detailRevision++;});
$("history-filters").addEventListener("submit",event=>event.preventDefault());
for(const id of ["history-from","history-to","history-search"])$(id).addEventListener("change",()=>{page=0;loadHistory().catch(()=>{$("api-error").hidden=false;});});
$("history-filters").addEventListener("reset",()=>{filter="";$("history-filter").value="";page=0;setTimeout(()=>loadHistory().catch(()=>{$("api-error").hidden=false;}),0);});
$("unread-only").addEventListener("change",()=>loadEvents().catch(()=>{}));
$("mark-read").addEventListener("click",async()=>{try{const response=await fetch("/api/events/read",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({through_id:latestEventId})});if(!response.ok)throw new Error();await loadEvents();}catch{$("events-list").prepend(node("p","Impossibile aggiornare le notifiche. Riprova.","detail-error"));}});
$("camera-start").addEventListener("click",()=>changeCamera("start"));$("camera-stop").addEventListener("click",()=>changeCamera("stop"));
$("camera-image").addEventListener("load",()=>{if(cameraEnabled){$("camera-image").hidden=false;$("camera-placeholder").hidden=true;}});
$("camera-image").addEventListener("error",()=>{$("camera-image").hidden=true;$("camera-placeholder").hidden=false;$("camera-image").removeAttribute("src");lastCameraFrame=null;});
$("history-filter").addEventListener("change",event=>{filter=event.target.value;page=0;loadHistory().catch(()=>{$("api-error").hidden=false;});});
$("connection-form").addEventListener("submit",event=>{event.preventDefault();changeConnection("/api/connection",{host:$("printer-host").value.trim(),serial:$("printer-serial").value.trim(),access_code:$("printer-code").value});});
$("demo-button").addEventListener("click",()=>changeConnection("/api/connection/demo"));
$("toggle-code").addEventListener("click",()=>{const show=$("printer-code").type==="password";$("printer-code").type=show?"text":"password";$("toggle-code").textContent=show?"Nascondi":"Mostra";$("toggle-code").setAttribute("aria-label",show?"Nascondi codice LAN":"Mostra codice LAN");$("toggle-code").setAttribute("aria-pressed",String(show));});
for(const [id,delta]of [["previous",-1],["next",1]])$(id).addEventListener("click",()=>{page=Math.max(0,page+delta);loadHistory().catch(()=>{$("api-error").hidden=false;});});
function clock(){ $("clock").textContent=new Date().toLocaleTimeString("it-IT",{hour:"2-digit",minute:"2-digit"}); }
route();clock();setInterval(clock,10000);refresh();
