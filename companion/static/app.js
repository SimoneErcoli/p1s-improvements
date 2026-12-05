"use strict";
const $ = id => document.getElementById(id);
const states = {PREPARE:"Preparazione",RUNNING:"In stampa",PAUSE:"In pausa",SLICING:"Elaborazione",FINISH:"Completata",FAILED:"Fallita",IDLE:"Pronta",UNKNOWN:"Esito sconosciuto"};
let page = 0, filter = "", activeView = "overview", historyRevision = 0;
let connectionBusy = false, configLoaded = false;
const formatNumber = v => v == null ? "—" : new Intl.NumberFormat("it-IT", {maximumFractionDigits:1}).format(v);
const formatDate = ts => ts == null ? "—" : new Date(ts * 1000).toLocaleString("it-IT", {day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
const duration = seconds => {if(seconds == null) return "—"; const m = Math.max(0, Math.round(seconds/60)); return m < 60 ? `${m} min` : `${Math.floor(m/60)} h ${m%60} min`;};
function node(tag, text, className) { const el = document.createElement(tag); if(text != null) el.textContent = text; if(className) el.className = className; return el; }
function pill(text, warn = false, error = false) { return node("span", text, "pill" + (error ? " error" : warn ? " warn" : "")); }
function badge(id, text, warn=false, error=false){ const el=$(id); el.textContent=text; el.className="pill"+(error?" error":warn?" warn":""); }
async function get(path){const res=await fetch(path,{cache:"no-store"});if(!res.ok) throw new Error(`HTTP ${res.status}`);return res.json();}
function route(){
  const view=location.hash.slice(1)||"overview";
  activeView=["overview","history","connection"].includes(view)?view:"overview";
  document.querySelectorAll(".view").forEach(el=>{el.hidden=el.id!==activeView;});
  document.querySelectorAll(".nav-link").forEach(el=>{el.classList.toggle("active",el.dataset.view===activeView); if(el.dataset.view===activeView) el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");});
  $("page-name").textContent={overview:"Panoramica",history:"Storico stampe",connection:"Connessione"}[activeView];
  if(activeView==="history") loadHistory().catch(()=>{$("api-error").hidden=false;});
  if(activeView==="connection"&&!configLoaded) loadConnection().catch(()=>connectionFeedback("Impossibile leggere la configurazione. Riprova tra pochi secondi.",true));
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
  $("stat-total").textContent=data.stats.total;$("stat-completed").textContent=data.stats.completed;$("stat-failed").textContent=data.stats.failed;$("stat-time").textContent=duration(data.stats.observed_seconds);
}
function renderJobs(id, data){
  const container=$(id);
  if(!data.items.length){const empty=node("div",null,"empty-state");empty.append(node("strong","Una nuova storia inizia con una stampa."),node("p",filter&&id==="history-jobs"?"Nessuna stampa corrisponde al filtro selezionato.":"Le stampe osservate dal Companion compariranno qui, anche dopo un riavvio."));container.replaceChildren(empty);return;}
  const table=node("table"), head=node("thead"), header=node("tr");
  for(const title of ["Nome stampa","Prima osservazione","Durata osservata","Avanzamento","Stato"]) header.append(node("th",title));
  head.append(header);table.append(head);const body=node("tbody");
  for(const job of data.items){const tr=node("tr");const name=node("td",job.name);name.title=job.name;tr.append(name,node("td",formatDate(job.started_at)),node("td",duration((job.ended_at??job.updated_at)-job.started_at)),node("td",`${formatNumber(job.progress)}%`));const status=node("td");status.append(pill(states[job.state]||job.state,["UNKNOWN","PAUSE"].includes(job.state),job.state==="FAILED"));tr.append(status);body.append(tr);}
  table.append(body);container.replaceChildren(table);
}
async function loadHistory(){
  const revision=++historyRevision;
  const data=await get(`/api/jobs?limit=20&offset=${page*20}${filter?`&state=${encodeURIComponent(filter)}`:""}`);
  if(revision!==historyRevision)return;
  renderJobs("history-jobs",data);
  $("history-count").textContent=data.total?`${page*20+1}–${Math.min((page+1)*20,data.total)} di ${data.total} stampe`:"0 stampe";
  $("previous").disabled=page===0;$("next").disabled=(page+1)*20>=data.total;
}
const svgNode=(tag,attrs)=>{const el=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);return el;};
function renderChart(items){
  const svg=$("temperature-chart");svg.replaceChildren();
  const now=Date.now()/1000,start=now-3600,x=t=>40+(t-start)/3600*950,y=v=>170-v/300*160;
  for(const temp of [0,100,200,300]){svg.append(svgNode("line",{x1:40,y1:y(temp),x2:990,y2:y(temp),stroke:"#303b2b","stroke-width":1,"stroke-dasharray":"3 6"}));const label=svgNode("text",{x:0,y:y(temp)+3,fill:"#839278","font-size":10});label.textContent=`${temp}°`;svg.append(label);}
  $("chart-empty").hidden=items.some(s=>s.nozzle!=null||s.bed!=null);
  for(const [field,color]of [["nozzle","#c8f589"],["bed","#d6b17c"]]){
    let path="",previous=null;
    for(const s of items){if(s[field]==null||s.timestamp<start){previous=null;continue;}const move=previous==null||s.timestamp-previous>45;path+=`${move?"M":"L"}${x(s.timestamp).toFixed(2)},${y(Math.min(300,Math.max(0,s[field]))).toFixed(2)} `;previous=s.timestamp;svg.append(svgNode("circle",{cx:x(s.timestamp),cy:y(Math.min(300,Math.max(0,s[field]))),r:1.6,fill:color}));}
    if(path)svg.append(svgNode("path",{d:path,fill:"none",stroke:color,"stroke-width":2,"stroke-linejoin":"round"}));
  }
}
let tick=0;
async function refresh(){
  try{
    const data=await get("/api/status");renderStatus(data);
    if(tick%5===0){const [recent,telemetry]=await Promise.all([get("/api/jobs?limit=5"),get("/api/telemetry")]);renderJobs("recent-jobs",recent);renderChart(telemetry.items);if(activeView==="history")await loadHistory();}
    $("api-error").hidden=true;tick++;
  }catch{ $("api-error").hidden=false;$("live-label").textContent="Companion non raggiungibile";$("live-dot").classList.add("off");badge("connection-badge","Dati non aggiornati",true); }
  setTimeout(refresh,3000);
}
window.addEventListener("hashchange",route);
$("history-filter").addEventListener("change",event=>{filter=event.target.value;page=0;loadHistory().catch(()=>{$("api-error").hidden=false;});});
$("connection-form").addEventListener("submit",event=>{event.preventDefault();changeConnection("/api/connection",{host:$("printer-host").value.trim(),serial:$("printer-serial").value.trim(),access_code:$("printer-code").value});});
$("demo-button").addEventListener("click",()=>changeConnection("/api/connection/demo"));
$("toggle-code").addEventListener("click",()=>{const show=$("printer-code").type==="password";$("printer-code").type=show?"text":"password";$("toggle-code").textContent=show?"Nascondi":"Mostra";$("toggle-code").setAttribute("aria-label",show?"Nascondi codice LAN":"Mostra codice LAN");$("toggle-code").setAttribute("aria-pressed",String(show));});
for(const [id,delta]of [["previous",-1],["next",1]])$(id).addEventListener("click",()=>{page=Math.max(0,page+delta);loadHistory().catch(()=>{$("api-error").hidden=false;});});
function clock(){ $("clock").textContent=new Date().toLocaleTimeString("it-IT",{hour:"2-digit",minute:"2-digit"}); }
route();clock();setInterval(clock,10000);refresh();
