"use strict";
let filamentProfiles=[], selectedFilament=null, selectedCalibration=null, filamentLoadRevision=0;
const calibrationNames={temperature:"Temperatura",flow:"Rapporto di flusso",pressure_advance:"Pressure advance",volumetric:"Portata volumetrica"};
function labFeedback(message,error=false){$("filament-feedback").textContent=message;$("filament-feedback").classList.toggle("error",error);}
async function labRequest(method,path,data){
  const source=sourceRevision;
  const response=await fetch(path,{method,headers:{"Content-Type":"application/json"},body:data===undefined?undefined:JSON.stringify(data)});
  const result=await response.json();
  if(source!==sourceRevision)throw new Error("La sorgente è cambiata. Ricarica il profilo.");
  if(!response.ok){const detail=Array.isArray(result.detail)?result.detail.map(e=>e.msg.replace(/^Value error, /,"")).join(". "):result.detail;throw new Error(detail||"Operazione non riuscita.");}
  return result;
}
const inputNumber=id=>$(id).value===""?null:Number($(id).value);
const profileInputs={name:"name",brand:"brand",material:"material",color:"color",nozzle_diameter:"nozzle",filament_diameter:"diameter",temperature_min:"temp-min",temperature_max:"temp-max",nozzle_temperature:"temp",bed_temperature:"bed",flow_ratio:"flow",pressure_advance:"pa",max_volumetric_speed:"volume",plate:"plate",notes:"notes"};
const numericProfile=new Set(["nozzle_diameter","filament_diameter","temperature_min","temperature_max","nozzle_temperature","bed_temperature","flow_ratio","pressure_advance","max_volumetric_speed"]);
function populateFilament(profile){
  selectedFilament=profile;selectedCalibration=null;
  $("filament-form").reset();
  if(profile)for(const [field,id]of Object.entries(profileInputs))$("filament-"+id).value=profile[field]??"";
  $("filament-heading").textContent=profile?`${profile.name} · revisione ${profile.revision}`:"Registra il filamento";
  $("filament-export").hidden=!profile;if(profile)$("filament-export").href=`/api/filaments/${profile.id}/export`;
  $("calibration-workspace").hidden=!profile;$("calibration-empty").hidden=!!profile;$("calibration-detail").hidden=true;
  updateCalibrationRange();
}
function updateCalibrationRange(){
  const kind=$("calibration-kind").value,flow=kind==="flow";
  $("calibration-method").disabled=!flow;$("calibration-margin").disabled=kind!=="volumetric";
  const values={temperature:[selectedFilament?.temperature_min??200,selectedFilament?.temperature_max??230,5],pressure_advance:[0,0.08,0.005],volumetric:[5,20,1],flow:$("calibration-method").value==="yolo"?[-0.05,0.05,0.01]:$("calibration-method").value==="pass1"?[-20,20,5]:[-9,0,1]}[kind];
  ["start","end","step"].forEach((key,i)=>{$("calibration-"+key).value=values[i];$("calibration-"+key).disabled=flow;});
}
async function selectFilament(id){
  if(!id){populateFilament(null);return;}
  const revision=++filamentLoadRevision;
  const data=await labRequest("GET",`/api/filaments/${id}`);if(revision!==filamentLoadRevision)return;
  populateFilament(data.profile);renderCalibrationRuns(data.runs);
}
window.loadFilamentLab=async function(){
  const data=await labRequest("GET","/api/filaments");filamentProfiles=data.items;
  const selected=selectedFilament?.id;$("filament-select").replaceChildren(node("option","Nuovo profilo"));$("filament-select").firstChild.value="";
  for(const profile of filamentProfiles){const option=node("option",`${profile.name} · ${profile.material} · ${profile.nozzle_diameter} mm`);option.value=profile.id;$("filament-select").append(option);}
  if(selected&&filamentProfiles.some(p=>p.id===selected)){$("filament-select").value=selected;await selectFilament(selected);}
  if(window.populateOptimizerProfiles)window.populateOptimizerProfiles(filamentProfiles);
};
window.resetFilamentLab=function(){filamentLoadRevision++;filamentProfiles=[];populateFilament(null);labFeedback("");$("filament-select").replaceChildren(node("option","Nuovo profilo"));if(window.resetOptimizer)window.resetOptimizer();if(["filaments","optimizer"].includes(activeView))window.loadFilamentLab().then(()=>{if(activeView==="optimizer"&&window.loadOptimizerHistory)return window.loadOptimizerHistory();}).catch(error=>labFeedback(error.message,true));};
function renderCalibrationRuns(runs){
  const container=$("calibration-runs");container.replaceChildren();if(!runs.length){container.append(node("p","Nessuna prova registrata per questo profilo."));return;}
  for(const run of runs){const button=node("button",`${calibrationNames[run.kind]} · ${formatDate(run.created_at)} · ${run.applied_at?"Applicato":run.status==="planned"?"Da valutare":run.status==="passed"?"Valore individuato":"Non conclusiva"}`);button.type="button";button.addEventListener("click",()=>showCalibration(run));container.append(button);}
}
function showCalibration(run){
  selectedCalibration=run;$("calibration-detail").hidden=false;$("calibration-title").textContent=`${calibrationNames[run.kind]} · sessione #${run.id}`;
  badge("calibration-status",run.applied_at?"Applicato":run.status==="planned"?"Piano pronto":run.status==="passed"?"Da applicare":"Non conclusiva",run.status!=="passed"&&!run.applied_at);
  $("calibration-baseline").textContent=`Profilo ${run.baseline.name} · revisione ${run.baseline.revision} · ugello ${run.baseline.nozzle_diameter} mm · ${run.baseline.nozzle_temperature} °C · flusso iniziale ${run.baseline.flow_ratio}. ${run.plan.conditions||""}`;
  $("calibration-instructions").replaceChildren(...run.plan.instructions.map(text=>node("li",text)));
  $("calibration-source").href=run.plan.source;$("calibration-candidates").textContent=`Valori del piano (${run.plan.unit}): ${run.plan.candidates.join(" · ")}`;
  $("calibration-value").replaceChildren(...run.plan.candidates.map(value=>{const option=node("option",`${value} ${run.plan.unit}`);option.value=value;return option;}));
  $("calibration-result-form").reset();$("calibration-result-form").hidden=run.status!=="planned";
  $("calibration-value").disabled=false;
  $("calibration-apply").hidden=run.status!=="passed"||!!run.applied_at;
  const recommendation=run.result?.recommendation;$("calibration-recommendation").hidden=!run.result;
  $("calibration-recommendation").textContent=recommendation?`Valore proposto: ${recommendation.value} → ${recommendation.field}. Calcolo: ${recommendation.formula}. ${run.result.notes||""}`:`Prova non conclusiva. ${run.result?.notes||""}`;
}
$("filament-select").addEventListener("change",()=>selectFilament($("filament-select").value).catch(error=>labFeedback(error.message,true)));
$("new-filament").addEventListener("click",()=>{filamentLoadRevision++;$("filament-select").value="";populateFilament(null);labFeedback("Nuovo profilo: inserisci i dati del produttore.");});
$("filament-form").addEventListener("submit",async event=>{event.preventDefault();const data={};for(const [field,id]of Object.entries(profileInputs))data[field]=numericProfile.has(field)?inputNumber("filament-"+id):$("filament-"+id).value;
  $("filament-fields").disabled=true;
  try{const profile=await labRequest(selectedFilament?"PUT":"POST",selectedFilament?`/api/filaments/${selectedFilament.id}`:"/api/filaments",selectedFilament?{...data,revision:selectedFilament.revision}:data);selectedFilament=profile;await window.loadFilamentLab();labFeedback("Profilo salvato. Ora puoi preparare una prova.");}catch(error){labFeedback(error.message,true);}finally{$("filament-fields").disabled=false;}});
for(const id of ["calibration-kind","calibration-method"])$(id).addEventListener("change",updateCalibrationRange);
$("calibration-plan-form").addEventListener("submit",async event=>{event.preventDefault();if(!selectedFilament)return;const button=event.submitter;button.disabled=true;
  try{const run=await labRequest("POST",`/api/filaments/${selectedFilament.id}/calibrations`,{kind:$("calibration-kind").value,method:$("calibration-method").value,start:inputNumber("calibration-start"),end:inputNumber("calibration-end"),step:inputNumber("calibration-step"),margin_percent:inputNumber("calibration-margin"),conditions:$("calibration-conditions").value});const detail=await labRequest("GET",`/api/filaments/${selectedFilament.id}`);renderCalibrationRuns(detail.runs);showCalibration(run);$("calibration-detail").scrollIntoView({behavior:"smooth",block:"start"});labFeedback("Piano pronto: prepara il test nello slicer seguendo le istruzioni.");}catch(error){labFeedback(error.message,true);}finally{button.disabled=false;}});
$("calibration-outcome").addEventListener("change",()=>{$("calibration-value").disabled=$("calibration-outcome").value==="failed";});
$("calibration-result-form").addEventListener("submit",async event=>{event.preventDefault();if(!selectedCalibration)return;const button=event.submitter;button.disabled=true;
  try{const run=await labRequest("POST",`/api/calibrations/${selectedCalibration.id}/result`,{outcome:$("calibration-outcome").value,selected_value:$("calibration-outcome").value==="passed"?inputNumber("calibration-value"):null,job_id:inputNumber("calibration-job"),notes:$("calibration-result-notes").value});const detail=await labRequest("GET",`/api/filaments/${selectedFilament.id}`);renderCalibrationRuns(detail.runs);showCalibration(run);labFeedback("Risultato registrato. Controlla il valore proposto prima di applicarlo al profilo locale.");}catch(error){labFeedback(error.message,true);}finally{button.disabled=false;}});
$("calibration-apply").addEventListener("click",async()=>{if(!selectedCalibration)return;$("calibration-apply").disabled=true;try{selectedFilament=await labRequest("POST",`/api/calibrations/${selectedCalibration.id}/apply`);await window.loadFilamentLab();labFeedback("Valore applicato al profilo locale. Trasferiscilo nel tuo slicer per usarlo nelle stampe.");}catch(error){labFeedback(error.message,true);}finally{$("calibration-apply").disabled=false;}});
if(currentSource!==null&&["filaments","optimizer"].includes(activeView))window.loadFilamentLab().catch(error=>labFeedback(error.message,true));

let optimizerExample=false, optimizerRevision=0, optimizerArchiveReady=false;
let optimizerLimits={text_max_bytes:null,archive_max_bytes:null};
const optimizerExampleText="; ESEMPIO DIMOSTRATIVO - SOLO ANALISI, NON STAMPARE\nG21\nG90\nM83\nG92 X0 Y0 Z0 E0\nM104 S220\nM204 S5000\nG1 X100 F6000\nG1 Y50 F6000\nG1 X110 E5 F12000\nG1 Y60 E5\nG1 E-0.8\nM400\n";
function optimizerFeedback(message,error=false){$("optimizer-feedback").textContent=message;$("optimizer-feedback").classList.toggle("error",error);}
window.populateOptimizerProfiles=function(profiles){
  const previous=$("optimizer-profile").value;$("optimizer-profile").replaceChildren(node("option","Nessun profilo · solo analisi e spostamenti"));$("optimizer-profile").firstChild.value="";
  for(const p of profiles){const option=node("option",`${p.name} · ${p.nozzle_diameter} mm · ${p.max_volumetric_speed==null?"portata non registrata":`${p.max_volumetric_speed} mm³/s`}`);option.value=p.id;$("optimizer-profile").append(option);}
  if(profiles.some(p=>String(p.id)===previous))$("optimizer-profile").value=previous;
};
function resetPlateSelector(){optimizerArchiveReady=false;$("optimizer-plate-label").hidden=true;$("optimizer-plate").disabled=true;$("optimizer-plate").required=false;$("optimizer-plate").replaceChildren();}
window.resetOptimizer=function(){optimizerRevision++;optimizerExample=false;resetPlateSelector();$("optimizer-submit").disabled=false;$("optimizer-file").value="";$("optimizer-file-name").textContent="Nessun file selezionato";$("optimizer-report").hidden=true;$("optimizer-history").replaceChildren();window.populateOptimizerProfiles([]);};
window.loadOptimizerHistory=async function(){
  const [data,limits]=await Promise.all([labRequest("GET","/api/gcode"),labRequest("GET","/api/gcode/limits")]);optimizerLimits=limits;
  $("optimizer-upload-help").textContent=limits.text_max_bytes?`G-code e .3mf già affettati: limite configurato di ${limits.text_max_bytes/(1024*1024)} MiB.`:"G-code testuale o .3mf già affettato da Bambu Studio/OrcaSlicer, senza limite applicativo predefinito di dimensione.";
  const list=$("optimizer-history");list.replaceChildren();if(!data.items.length){list.append(node("p","Nessuna analisi ancora salvata."));return;}
  for(const item of data.items){const button=node("button",`${item.filename} · ${item.change_count} modifiche · ${formatDate(item.created_at)}`);button.type="button";button.addEventListener("click",async()=>{const revision=++optimizerRevision;try{const report=await labRequest("GET",`/api/gcode/${item.id}`);if(revision===optimizerRevision)renderOptimizerReport(report);}catch(error){optimizerFeedback(error.message,true);}});list.append(button);}
};
function renderOptimizerReport(report){
  $("optimizer-report").hidden=false;$("optimizer-report-title").textContent=report.filename;
  $("optimizer-download").hidden=!report.download_available;if(report.download_available)$("optimizer-download").href=`/api/gcode/${report.id}/download`;else $("optimizer-download").removeAttribute("href");
  const archive=report.archive;
  $("optimizer-download").textContent=archive?"Scarica 3MF modificato ↓":"Scarica G-code modificato ↓";
  $("optimizer-download-gcode").hidden=!archive||!report.download_available;if(archive&&report.download_available)$("optimizer-download-gcode").href=`/api/gcode/${report.id}/download?gcode_only=true`;else $("optimizer-download-gcode").removeAttribute("href");
  $("optimizer-archive-summary").hidden=!archive;
  if(archive)$("optimizer-archive-summary").textContent=`Piatto ${archive.plate_id} · ${archive.gcode_path} · ${archive.plate_count} piatti nel contenitore. MD5: ${archive.md5_updated?"aggiornato":archive.md5_present?"verificato, invariato":"non presente"}. Elementi modificati: ${archive.modified_entries.join(", ")||"nessuno"}.`;
  $("optimizer-report-summary").textContent=`${report.change_count} modifiche. ${report.metrics.analyzed_moves} movimenti analizzati su ${report.metrics.linear_moves}; ${report.metrics.skipped_moves} esclusi. ${report.profile?`Profilo ${report.profile.name}, revisione ${report.profile.revision}.`:"Nessun profilo filamento selezionato."}`;
  const m=report.metrics,seconds=value=>`${new Intl.NumberFormat("it-IT",{maximumFractionDigits:2}).format(value)} s`;
  const pairs=[[archive?"Dimensione archivio 3MF":"Dimensione file",`${formatNumber(report.input_bytes/1024)} → ${report.output_bytes==null?"—":formatNumber(report.output_bytes/1024)} KiB`],["Durata cinematica analizzata",m.analyzed_moves?`${seconds(m.motion_seconds_before)} → ${seconds(m.motion_seconds_after)}`:"Stima non disponibile"],["Picco volumetrico analizzato",`${formatNumber(m.peak_flow_before)} → ${formatNumber(m.peak_flow_after)} mm³/s`],["Feedrate duplicati rimossi",m.redundant_feedrates],["Spostamenti XY modificati",m.travel_changes],["Tratti limitati dalla portata",m.flow_caps]];
  $("optimizer-metrics").replaceChildren(...pairs.map(([label,value])=>{const card=node("article",null,"card stat");card.append(node("span",label),node("strong",value));return card;}));
  $("optimizer-warnings").replaceChildren(...report.warnings.map(text=>node("li",text)));
  $("optimizer-change-count").textContent=report.change_count>report.changes.length?`Anteprima delle prime ${report.changes.length} modifiche su ${report.change_count}.`:report.change_count?"Tutte le modifiche sono mostrate qui.":"Nessuna modifica applicabile alle opzioni selezionate.";
  $("optimizer-changes").replaceChildren(...report.changes.map(change=>{const row=node("tr");row.append(node("td",change.line));for(const value of [change.before,change.after]){const cell=node("td"),code=node("code",value||"(riga aggiunta)");cell.append(code);row.append(cell);}row.append(node("td",change.reason));return row;}));
  $("optimizer-hash").textContent=`SHA-256 originale: ${report.input_sha256}`;
}
$("optimizer-file").addEventListener("change",async()=>{
  const revision=++optimizerRevision,source=sourceRevision,file=$("optimizer-file").files[0];optimizerExample=false;resetPlateSelector();$("optimizer-report").hidden=true;$("optimizer-submit").disabled=false;$("optimizer-file-name").textContent=file?.name||"Nessun file selezionato";optimizerFeedback("");
  if(!file||!file.name.toLowerCase().endsWith(".3mf"))return;
  $("optimizer-submit").disabled=true;optimizerFeedback("Lettura dei piatti del contenitore 3MF…");
  try{
    if(optimizerLimits.archive_max_bytes&&file.size>optimizerLimits.archive_max_bytes)throw new Error(`L'archivio .3mf supera il limite configurato di ${optimizerLimits.archive_max_bytes/(1024*1024)} MiB.`);
    const response=await fetch(`/api/gcode/plates?${new URLSearchParams({filename:file.name})}`,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
    const data=await response.json();if(revision!==optimizerRevision||source!==sourceRevision)return;
    if(!response.ok)throw new Error(typeof data.detail==="string"?data.detail:"Impossibile leggere l’archivio .3mf.");
    $("optimizer-plate-label").hidden=false;$("optimizer-plate").disabled=false;$("optimizer-plate").required=true;
    if(data.plates.length>1){const empty=node("option","Seleziona il piatto…");empty.value="";$("optimizer-plate").append(empty);}
    for(const plate of data.plates){const option=node("option",`Piatto ${plate.id} · ${formatNumber(plate.gcode_bytes/1024)} KiB di G-code`);option.value=plate.id;$("optimizer-plate").append(option);}
    optimizerArchiveReady=true;optimizerFeedback(`${data.plates.length} ${data.plates.length===1?"piatto disponibile":"piatti disponibili: seleziona quello da ottimizzare"}. Gli altri piatti saranno conservati.`);
  }catch(error){if(revision===optimizerRevision)optimizerFeedback(error.message,true);}
  finally{if(revision===optimizerRevision)$("optimizer-submit").disabled=!optimizerArchiveReady;}
});
$("optimizer-example").addEventListener("click",()=>{optimizerRevision++;optimizerExample=true;resetPlateSelector();$("optimizer-submit").disabled=false;$("optimizer-file").value="";$("optimizer-file-name").textContent="esempio-analisi.gcode · download disabilitato";optimizerFeedback("Esempio caricato: puoi confrontare le opzioni, senza generare un file da stampare.");});
$("optimizer-form").addEventListener("submit",async event=>{
  event.preventDefault();const file=$("optimizer-file").files[0];if(!file&&!optimizerExample){optimizerFeedback("Seleziona un file G-code oppure l’esempio dimostrativo.",true);return;}
  const isArchive=!optimizerExample&&file.name.toLowerCase().endsWith(".3mf");
  const limit=isArchive?optimizerLimits.archive_max_bytes:optimizerLimits.text_max_bytes;
  if(file&&limit&&file.size>limit){optimizerFeedback(`Il file supera il limite configurato di ${limit/(1024*1024)} MiB.`,true);return;}
  if(isArchive&&(!optimizerArchiveReady||!$("optimizer-plate").value)){optimizerFeedback("Seleziona il piatto da ottimizzare dopo la lettura dell’archivio.",true);return;}
  const revision=++optimizerRevision,source=sourceRevision;$("optimizer-submit").disabled=true;optimizerFeedback("Analisi del file in corso…");
  try{
    const params=new URLSearchParams({filename:optimizerExample?"esempio-analisi.gcode":file.name,cleanup:$("optimizer-cleanup").checked,use_flow_limit:$("optimizer-flow-limit").checked,analysis_only:optimizerExample});
    if($("optimizer-profile").value)params.set("profile_id",$("optimizer-profile").value);if($("optimizer-travel").value)params.set("travel_speed",$("optimizer-travel").value);
    if(isArchive)params.set("plate_id",$("optimizer-plate").value);
    const response=await fetch(`/api/gcode/analyze?${params}`,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:optimizerExample?optimizerExampleText:file});
    const report=await response.json();if(source!==sourceRevision||revision!==optimizerRevision)return;
    if(!response.ok)throw new Error(typeof report.detail==="string"?report.detail:"Parametri o file non validi.");
    renderOptimizerReport(report);await window.loadOptimizerHistory();optimizerFeedback(report.download_available?"Confronto pronto. Rivedi le modifiche prima di scaricare il file.":"Analisi pronta. L’esportazione è disabilitata: consulta il rapporto.");$("optimizer-report").scrollIntoView({behavior:"smooth",block:"start"});
  }catch(error){optimizerFeedback(error.message,true);}finally{$("optimizer-submit").disabled=false;}
});
if(currentSource!==null&&activeView==="optimizer")window.loadOptimizerHistory().catch(error=>optimizerFeedback(error.message,true));
