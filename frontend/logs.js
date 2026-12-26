(() => {
"use strict";
const $=id=>document.getElementById(id);
const state={live:true,timer:null,items:[],summary:{},requestPipeline:[]};
function esc(value){return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function timeLabel(value){const date=new Date(value);return Number.isNaN(date.getTime())?"—":date.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",second:"2-digit"});}
async function refresh(){
 try{
  const response=await fetch("/api/logs?limit=250",{cache:"no-store"});
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail||"Unable to load activity feed");
  state.items=data.items||[];state.summary=data.summary||{};state.requestPipeline=data.request_pipeline||[];
  const connected=!!data.connected,ready=!!data.enabled;
  $("modelPanel").classList.toggle("online",ready);
  $("modelStatus").textContent=ready
   ?"Ollama passed its real inference test"
   :connected?"Ollama found · inference preflight has not passed":"Ollama is offline";
  const queued=Number(state.summary.queued||0),running=Number(state.summary.running||0);
  const failure=data.preflight_error||data.last_model_error?.message||"";
  $("modelDetail").textContent=ready
   ?running+" request(s) sent to /api/chat · "+queued+" waiting · "+Number(state.summary.completed||0)+" completed · "+Number(state.summary.failed||0)+" failed"
   :failure||"Resident AI is locked until the local /api/chat test succeeds.";
  $("modelName").textContent="OLLAMA · "+(data.model||"—");
  $("totalLogs").textContent=(state.summary.total||0).toLocaleString();
  $("modelRequests").textContent=(state.summary.requests||0).toLocaleString();
  $("residentDecisions").textContent=(state.summary.decisions||0).toLocaleString();
  $("observerChats").textContent=(state.summary.chats||0).toLocaleString();
  $("logErrors").textContent=(state.summary.errors||0).toLocaleString();
  $("openRequests").textContent=queued.toLocaleString();
  $("activeRequests").textContent=running.toLocaleString();
  $("logsClock").textContent="WORLD TICKS · "+(data.tick_count||0).toLocaleString();
  $("feedStatus").textContent=(state.live?"LIVE · UPDATED ":"PAUSED · LAST UPDATED ")+new Date().toLocaleTimeString();
  render();
 }catch(error){
  $("feedStatus").textContent="SERVER ERROR · "+error.message;
  $("modelStatus").textContent="ORBIT backend not reachable";
  $("modelDetail").textContent="Start the FastAPI server, then refresh this page.";
 }
}
function render(){
 const query=$("logSearch").value.trim().toLowerCase(),filter=$("logFilter").value;
 const visible=state.items.filter(item=>{
  if(filter==="ERRORS"&&item.status!=="ERROR")return false;
  if(filter==="CASES"&&!item.case_id)return false;
  if(!["ALL","ERRORS","CASES"].includes(filter)&&item.category!==filter)return false;
  return !query||[item.message,item.detail,item.resident_name,item.category].join(" ").toLowerCase().includes(query);
 });
 $("logFeed").innerHTML=visible.length?visible.map(item=>{
  const who=item.resident_name?'<div class="log-resident">RESIDENT #'+String(item.resident_id||"").padStart(4,"0")+' · '+esc(item.resident_name)+'</div>':"";
  const detail=item.detail?'<div class="log-detail">'+esc(item.detail)+'</div>':"";
  const caseId=Number(item.case_id)||0;
  // Native navigation to a dedicated HTML page: no popup state or dynamically wired click handler.
  const action=caseId?'<a class="case-open-button" href="/cases/'+caseId+'">OPEN FULL CASE FILE ↗</a>':"";
  return '<article class="log-entry'+(caseId?' log-case-link':'')+'"><time class="log-time">'+esc(timeLabel(item.created_at))+'</time><div class="log-label"><span class="log-category">'+esc(item.category)+'</span><span class="log-status '+esc(String(item.status||"").toLowerCase())+'">'+esc(item.status)+'</span></div><div class="log-main">'+who+'<div class="log-message">'+esc(item.message)+'</div>'+detail+action+'</div></article>';
 }).join(""):'<div class="logs-empty">No records match this filter yet.</div>';
 renderRequestPipeline();
}
function renderRequestPipeline(){
 const root=$("requestPipeline");if(!root)return;
 const rows=state.requestPipeline||[];
 root.innerHTML=rows.length?rows.map(item=>{
  const elapsed=item.inference_ms!==null&&item.inference_ms!==undefined
   ?item.inference_ms+" ms"
   :item.status==="running"&&item.sent_at
    ?Math.max(0,Date.now()-Date.parse(item.sent_at))+" ms"
    :item.status==="queued"?"WAITING":"—";
  const who=item.resident_name?esc(item.resident_name)+" · #"+esc(item.resident_id):esc(item.request_kind||"request");
  const error=item.error?'<p class="request-error">'+esc(item.error)+'</p>':"";
  return '<article class="request-row"><div class="request-row-main"><b>#'+esc(item.id)+' · '+who+'</b><small>'+esc(item.model)+' · '+esc(String(item.request_kind||"request").replaceAll("_"," "))+'</small>'+error+'</div><span class="request-state '+esc(item.status)+'">'+esc(String(item.status).toUpperCase())+'</span><span class="request-duration">'+esc(elapsed)+'</span></article>';
 }).join(""):'<div class="logs-empty">No Ollama requests have been recorded yet.</div>';
}
async function testOllama(){
 const button=$("testOllama"),output=$("probeResult");
 button.disabled=true;button.textContent="RUNNING INFERENCE TEST…";
 output.textContent="Checking /api/tags, then sending one small /api/chat request. Resident AI stays paused until it succeeds.";
 try{
  const response=await fetch("/api/ollama-test",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  const data=await response.json().catch(()=>({detail:"Unreadable response from ORBIT backend."}));
  if(!response.ok)throw new Error(data.detail||"Ollama preflight failed (HTTP "+response.status+")");
  output.textContent="PASSED · "+data.model+" returned "+data.reply+" in "+data.elapsed_ms+" ms. Resident AI is now enabled.";
  await refresh();
 }catch(error){
  output.textContent="FAILED · "+error.message+" · Resident AI remains paused; retry after fixing Ollama.";
  await refresh();
 }finally{
  button.disabled=false;button.textContent="RETRY OLLAMA PREFLIGHT";
 }
}
$("liveToggle").addEventListener("click",()=>{
 state.live=!state.live;
 $("liveToggle").classList.toggle("active",state.live);
 $("liveToggle").textContent=state.live?"● Live updates ON":"Ⅱ Live updates PAUSED";
 if(state.timer){clearInterval(state.timer);state.timer=null;}
 if(state.live){refresh();state.timer=setInterval(refresh,1800);}
});
$("logSearch").addEventListener("input",render);
$("logFilter").addEventListener("change",render);
$("testOllama").addEventListener("click",testOllama);
refresh();state.timer=setInterval(()=>{if(state.live)refresh();},1800);
})();