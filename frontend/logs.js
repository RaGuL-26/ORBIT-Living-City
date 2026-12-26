(() => {
"use strict";
const $=(id)=>document.getElementById(id);
const state={live:true,timer:null,items:[],summary:{},caseCache:{}};
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function timeLabel(v){const d=new Date(v);return Number.isNaN(d.getTime())?"—":d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",second:"2-digit"});}
function statusLabel(v){return String(v||"unknown").replaceAll("_"," ").toUpperCase();}
async function refresh(){try{
 const r=await fetch("/api/logs?limit=250",{cache:"no-store"}),data=await r.json();if(!r.ok)throw new Error(data.detail||"Unable to load logs");
 state.items=data.items||[];state.summary=data.summary||{};
 $("modelPanel").classList.toggle("online",!!data.enabled);
 $("modelStatus").textContent=data.enabled?"Local Ollama model is online":"Local Ollama model is offline";
 const open=Number(state.summary.unresolved_model_requests||0),active=Number(state.summary.active_model_requests||0),error=data.last_model_error;
 $("modelDetail").textContent=data.enabled?(active+" request(s) running now · "+open+" request(s) without a recorded result"+(error?" · latest error: "+String(error.message||"").slice(0,150):"")):(data.detail||"Start Ollama and check the configured model.");
 $("modelName").textContent="OLLAMA · "+(data.model||"—");
 $("totalLogs").textContent=(state.summary.total||0).toLocaleString();
 $("modelRequests").textContent=(state.summary.requests||0).toLocaleString();
 $("residentDecisions").textContent=(state.summary.decisions||0).toLocaleString();
 $("observerChats").textContent=(state.summary.chats||0).toLocaleString();
 $("logErrors").textContent=(state.summary.errors||0).toLocaleString();
 $("openRequests").textContent=open.toLocaleString();
 $("activeRequests").textContent=active.toLocaleString();
 $("logsClock").textContent="WORLD TICKS · "+(data.tick_count||0).toLocaleString();
 $("feedStatus").textContent=(state.live?"LIVE · UPDATED ":"PAUSED · LAST UPDATED ")+new Date().toLocaleTimeString();
 render();
 }catch(e){$("feedStatus").textContent="SERVER ERROR · "+e.message;$("modelStatus").textContent="ORBIT backend not reachable";$("modelDetail").textContent="Start the FastAPI server, then refresh this page.";}}
function render(){const q=$("logSearch").value.trim().toLowerCase(),c=$("logFilter").value;
 const visible=state.items.filter(x=>{
  if(c==="ERRORS"&&x.status!=="ERROR")return false;
  if(c==="CASES"&&!x.case_id)return false;
  if(!["ALL","ERRORS","CASES"].includes(c)&&x.category!==c)return false;
  return !q||[x.message,x.detail,x.resident_name,x.category].join(" ").toLowerCase().includes(q);
 });
 $("logFeed").innerHTML=visible.length?visible.map(x=>{
  const who=x.resident_name?'<div class="log-resident">RESIDENT #'+String(x.resident_id||"").padStart(4,"0")+' · '+esc(x.resident_name)+'</div>':"";
  const detail=x.detail?'<div class="log-detail">'+esc(x.detail)+'</div>':"";
  const caseId=Number(x.case_id)||0;
  const linkAttrs=caseId?' role="button" tabindex="0" data-case-id="'+caseId+'" aria-label="Open case file '+caseId+'"':"";
  const hint=caseId?'<span class="case-open-hint">OPEN CASE FILE ↗</span>':"";
  return '<article class="log-entry'+(caseId?' log-case-link':'')+'"'+linkAttrs+'><time class="log-time">'+esc(timeLabel(x.created_at))+'</time><div class="log-label"><span class="log-category">'+esc(x.category)+'</span><span class="log-status '+esc(String(x.status||"").toLowerCase())+'">'+esc(x.status)+'</span></div><div class="log-main">'+who+'<div class="log-message">'+esc(x.message)+'</div>'+detail+hint+'</div></article>';
 }).join(""):'<div class="logs-empty">No records match this filter yet. Keep the live feed running while the simulation works.</div>';
}
async function openCase(caseId){
 $("caseModal").hidden=false;$("caseNumber").textContent="CASE #"+caseId;
 $("caseContent").innerHTML='<div class="case-loading">Opening the investigation record…</div>';
 if(state.caseCache[caseId]){renderCase(state.caseCache[caseId]);return;}
 try{
  const r=await fetch("/api/cases/"+caseId,{cache:"no-store"}),data=await r.json();
  if(!r.ok)throw new Error(data.detail||"Unable to load case");
  state.caseCache[caseId]=data;renderCase(data);
 }catch(error){$("caseContent").innerHTML='<div class="case-loading case-error">Could not load this case file: '+esc(error.message)+'</div>';}
}
function personCard(label,p){
 if(!p)return '<section class="case-person"><small>'+esc(label)+'</small><b>Not assigned</b></section>';
 const dead=p.life_status==="deceased"?' <em>DECEASED</em>':"";
 return '<section class="case-person"><small>'+esc(label)+'</small><b>'+esc(p.name)+dead+'</b><span>'+esc(p.job||"Resident")+(p.age!==null&&p.age!==undefined?' · '+esc(p.age)+' years old':"")+'</span><span>'+esc(p.district||"")+'</span></section>';
}
function renderCase(data){
 const c=data.case||{},d=data.details||{},p=data.people||{},timeline=data.timeline||[];
 const offense=String(c.offense||"Incident").toUpperCase(),status=statusLabel(c.status);
 const witnessHtml=(p.witnesses||[]).length?(p.witnesses||[]).map(w=>'<span class="case-witness">'+esc(w.name)+' · '+esc(w.job||"Resident")+'</span>').join(""):'<span class="case-muted">No witnesses were recorded.</span>';
 const victimDeath=p.victim&&p.victim.life_status==="deceased"?'<div class="case-death-note">FATAL OUTCOME · Victim died on world day '+esc(p.victim.death_day??"—")+'. Living population count has been reduced; the resident remains in the archive.</div>':"";
 const timelineHtml=timeline.length?timeline.map(item=>'<article class="case-timeline-item"><span class="case-timeline-dot"></span><div><small>DAY '+esc(item.world_day)+' · '+esc(item.world_time)+' · '+esc(statusLabel(item.kind))+'</small><b>'+esc(item.headline)+'</b><p>'+esc(item.detail)+'</p></div></article>').join(""):'<p class="case-muted">No detailed timeline was captured for this older case.</p>';
 const evidence=Math.max(0,Math.min(100,Number(c.evidence)||0));
 $("caseNumber").textContent="CASE #"+esc(c.id);$("caseFootStatus").textContent=status;
 $("caseContent").innerHTML=
 '<div class="case-report-head"><div><span class="case-kicker">OFFICIAL INVESTIGATION RECORD</span><h2 id="caseTitle">'+esc(offense)+' · '+esc(c.district||"Orbit City")+'</h2><p>'+esc(d.incident_summary||"Incident reported to city authorities.")+'</p></div><span class="case-status '+esc(String(c.status||"").toLowerCase())+'">'+esc(status)+'</span></div>'+
 '<div class="case-meta"><span>OPENED · WORLD DAY '+esc(c.created_day)+'</span><span>CASE ID · #'+esc(c.id)+'</span><span>INVESTIGATION STEPS · '+esc(c.investigation_steps)+'</span></div>'+victimDeath+
 '<div class="case-section-title">PEOPLE INVOLVED</div><div class="case-people-grid">'+personCard("VICTIM",p.victim)+personCard("SUSPECT · NOT A FINDING OF GUILT",p.suspect)+personCard("INVESTIGATING OFFICER",p.officer)+personCard("DEFENCE LAWYER",p.lawyer)+personCard("PRESIDING JUDGE",p.judge)+'</div>'+
 '<div class="case-story-grid"><section class="case-story"><small>WHY THIS INCIDENT IS BEING INVESTIGATED</small><p>'+esc(d.incident_summary)+'</p><small>POSSIBLE MOTIVE</small><p>'+esc(d.motive)+'</p><small>WHY THIS PERSON IS A SUSPECT</small><p>'+esc(d.suspect_context)+'</p></section><section class="case-story"><small>VICTIM IMPACT</small><p>'+esc(d.victim_impact)+'</p><small>EVIDENCE STATUS</small><div class="case-evidence"><div><b>'+evidence+'%</b><span>'+esc(c.evidence)+' points recorded</span></div><i><span style="width:'+evidence+'%"></span></i></div><small>CASE OUTCOME</small><p>'+esc(c.outcome||"Investigation in progress; no court finding yet.")+'</p></section></div>'+
 '<div class="case-section-title">WITNESSES</div><div class="case-witnesses">'+witnessHtml+'</div>'+
 '<div class="case-section-title">CASE TIMELINE</div><div class="case-timeline">'+timelineHtml+'</div>';
}
function closeCase(){$("caseModal").hidden=true;}
$("liveToggle").addEventListener("click",()=>{state.live=!state.live;$("liveToggle").classList.toggle("active",state.live);$("liveToggle").textContent=state.live?"● Live updates ON":"Ⅱ Live updates PAUSED";if(state.timer){clearInterval(state.timer);state.timer=null;}if(state.live){refresh();state.timer=setInterval(refresh,1800);}});
$("logSearch").addEventListener("input",render);$("logFilter").addEventListener("change",render);
$("logFeed").addEventListener("click",event=>{const row=event.target.closest("[data-case-id]");if(row)openCase(Number(row.dataset.caseId));});
$("logFeed").addEventListener("keydown",event=>{const row=event.target.closest("[data-case-id]");if(row&&(event.key==="Enter"||event.key===" ")){event.preventDefault();openCase(Number(row.dataset.caseId));}});
$("closeCase").addEventListener("click",closeCase);
$("caseModal").addEventListener("click",event=>{if(event.target.matches("[data-close-case]"))closeCase();});
document.addEventListener("keydown",event=>{if(event.key==="Escape"&&!$("caseModal").hidden)closeCase();});
refresh();state.timer=setInterval(()=>{if(state.live)refresh();},1800);
})();