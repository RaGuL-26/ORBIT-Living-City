(() => {
"use strict";
const $=(id)=>document.getElementById(id);
const state={live:true,timer:null,items:[],summary:{}};
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function timeLabel(v){const d=new Date(v);return Number.isNaN(d.getTime())?"—":d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",second:"2-digit"});}
async function refresh(){try{
 const r=await fetch("/api/logs?limit=250",{cache:"no-store"}),data=await r.json();if(!r.ok)throw new Error(data.detail||"Unable to load logs");
 state.items=data.items||[];state.summary=data.summary||{};
 $("modelPanel").classList.toggle("online",!!data.enabled);
 $("modelStatus").textContent=data.enabled?"Local Ollama model is online":"Local Ollama model is offline";
 $("modelDetail").textContent=data.enabled?"Resident decision requests are being sent to the local model.":(data.detail||"Start Ollama and check the configured model.");
 $("modelName").textContent="OLLAMA · "+(data.model||"—");
 $("totalLogs").textContent=(state.summary.total||0).toLocaleString();$("modelRequests").textContent=(state.summary.requests||0).toLocaleString();
 $("residentDecisions").textContent=(state.summary.decisions||0).toLocaleString();$("observerChats").textContent=(state.summary.chats||0).toLocaleString();$("logErrors").textContent=(state.summary.errors||0).toLocaleString();
 $("logsClock").textContent="WORLD TICKS · "+(data.tick_count||0).toLocaleString();
 $("feedStatus").textContent=(state.live?"LIVE · UPDATED ":"PAUSED · LAST UPDATED ")+new Date().toLocaleTimeString();render();
 }catch(e){$("feedStatus").textContent="SERVER ERROR · "+e.message;$("modelStatus").textContent="ORBIT backend not reachable";$("modelDetail").textContent="Start the FastAPI server, then refresh this page.";}}
function render(){const q=$("logSearch").value.trim().toLowerCase(),c=$("logFilter").value;
 const visible=state.items.filter(x=>(c==="ALL"||x.category===c)&&(!q||[x.message,x.detail,x.resident_name,x.category].join(" ").toLowerCase().includes(q)));
 $("logFeed").innerHTML=visible.length?visible.map(x=>{
  const who=x.resident_name?'<div class="log-resident">RESIDENT #'+String(x.resident_id||"").padStart(4,"0")+' · '+esc(x.resident_name)+'</div>':"";
  const detail=x.detail?'<div class="log-detail">'+esc(x.detail)+'</div>':"";
  return '<article class="log-entry"><time class="log-time">'+esc(timeLabel(x.created_at))+'</time><div class="log-label"><span class="log-category">'+esc(x.category)+'</span><span class="log-status '+esc(String(x.status||"").toLowerCase())+'">'+esc(x.status)+'</span></div><div class="log-main">'+who+'<div class="log-message">'+esc(x.message)+'</div>'+detail+'</div></article>';
 }).join(""):'<div class="logs-empty">No records match this filter yet. Keep the live feed running while the simulation works.</div>';}
$("liveToggle").addEventListener("click",()=>{state.live=!state.live;$("liveToggle").classList.toggle("active",state.live);$("liveToggle").textContent=state.live?"● Live updates ON":"Ⅱ Live updates PAUSED";if(state.timer){clearInterval(state.timer);state.timer=null;}if(state.live){refresh();state.timer=setInterval(refresh,1800);}});
$("logSearch").addEventListener("input",render);$("logFilter").addEventListener("change",render);refresh();state.timer=setInterval(refresh,1800);
})();