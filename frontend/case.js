(() => {
"use strict";
const $=id=>document.getElementById(id);
function esc(value){return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function label(value){return String(value||"unknown").replaceAll("_"," ").toUpperCase();}
function personCard(title,person){
 if(!person)return '<section class="case-person"><small>'+esc(title)+'</small><b>Not assigned</b></section>';
 const deceased=person.life_status==="deceased"?' <em>DECEASED</em>':"";
 return '<section class="case-person"><small>'+esc(title)+'</small><b>'+esc(person.name)+deceased+'</b><span>'+esc(person.job||"Resident")+(person.age!==null&&person.age!==undefined?' · '+esc(person.age)+' years old':"")+'</span><span>'+esc(person.district||"")+'</span></section>';
}
function renderCase(data){
 const c=data.case||{},d=data.details||{},p=data.people||{},timeline=data.timeline||[];
 const evidence=Math.max(0,Math.min(100,Number(c.evidence)||0));
 const witnessHtml=(p.witnesses||[]).length?(p.witnesses||[]).map(w=>'<span class="case-witness">'+esc(w.name)+' · '+esc(w.job||"Resident")+'</span>').join(""):'<span class="case-muted">No witnesses were recorded.</span>';
 const fatal=p.victim&&p.victim.life_status==="deceased"
  ?'<div class="case-death-note">FATAL OUTCOME · Victim died on world day '+esc(p.victim.death_day??"—")+'. Living population decreased; this resident remains in the archive.</div>':"";
 const timelineHtml=timeline.length?timeline.map(item=>'<article class="case-timeline-item"><span class="case-timeline-dot"></span><div><small>DAY '+esc(item.world_day)+' · '+esc(item.world_time)+' · '+esc(label(item.kind))+'</small><b>'+esc(item.headline)+'</b><p>'+esc(item.detail)+'</p></div></article>').join(""):'<p class="case-muted">No detailed timeline was captured for this older case.</p>';
 $("caseNumber").textContent="CASE #"+esc(c.id);
 $("caseFootStatus").textContent=label(c.status);
 $("caseContent").innerHTML=
 '<div class="case-report-head"><div><span class="case-kicker">OFFICIAL INVESTIGATION RECORD</span><h2>'+esc(String(c.offense||"INCIDENT").toUpperCase())+' · '+esc(c.district||"Orbit City")+'</h2><p>'+esc(d.incident_summary||"Incident reported to city authorities.")+'</p></div><span class="case-status '+esc(String(c.status||"").toLowerCase())+'">'+esc(label(c.status))+'</span></div>'+
 '<div class="case-meta"><span>OPENED · WORLD DAY '+esc(c.created_day)+'</span><span>CASE ID · #'+esc(c.id)+'</span><span>INVESTIGATION STEPS · '+esc(c.investigation_steps)+'</span></div>'+fatal+
 '<div class="case-section-title">PEOPLE INVOLVED</div><div class="case-people-grid">'+personCard("VICTIM",p.victim)+personCard("SUSPECT · NOT A FINDING OF GUILT",p.suspect)+personCard("INVESTIGATING OFFICER",p.officer)+personCard("DEFENCE LAWYER",p.lawyer)+personCard("PRESIDING JUDGE",p.judge)+'</div>'+
 '<div class="case-story-grid"><section class="case-story"><small>INCIDENT SUMMARY</small><p>'+esc(d.incident_summary)+'</p><small>POSSIBLE MOTIVE</small><p>'+esc(d.motive)+'</p><small>WHY THIS PERSON IS A SUSPECT</small><p>'+esc(d.suspect_context)+'</p></section><section class="case-story"><small>VICTIM IMPACT</small><p>'+esc(d.victim_impact)+'</p><small>EVIDENCE STATUS</small><div class="case-evidence"><div><b>'+evidence+'%</b><span>'+esc(c.evidence)+' points recorded</span></div><i><span style="width:'+evidence+'%"></span></i></div><small>CASE OUTCOME</small><p>'+esc(c.outcome||"Investigation in progress; no court finding yet.")+'</p></section></div>'+
 '<div class="case-section-title">WITNESSES</div><div class="case-witnesses">'+witnessHtml+'</div>'+
 '<div class="case-section-title">CASE TIMELINE</div><div class="case-timeline">'+timelineHtml+'</div>';
}
async function load(){
 const match=location.pathname.match(/\/cases\/(\d+)\/?$/);
 if(!match){$("caseContent").innerHTML='<div class="case-loading case-error">No case number was provided.</div>';return;}
 const id=Number(match[1]);$("caseNumber").textContent="CASE #"+id;
 try{
  const response=await fetch("/api/cases/"+id,{cache:"no-store"});
  const data=await response.json().catch(()=>({detail:"The backend returned an unreadable response."}));
  if(!response.ok)throw new Error(data.detail||"Case not found (HTTP "+response.status+")");
  if(!data.case||Number(data.case.id)!==id)throw new Error("The backend returned a different case record.");
  renderCase(data);
 }catch(error){
  $("caseFootStatus").textContent="LOAD FAILED";
  $("caseContent").innerHTML='<div class="case-loading case-error">Unable to open case #'+esc(id)+'.<p>'+esc(error.message)+'</p><a class="logs-link" href="/logs">Return to live logs</a></div>';
 }
}
load();
})();