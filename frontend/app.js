(() => {
"use strict";
const $ = (id) => document.getElementById(id);
const state = { world:null, selected:1, paused:false, speed:1, zoom:1, showMood:false, chatResident:null, district:"All districts", poll:null };
const palette = { home:"#81ddc7", work:"#e9bd75", social:"#ed8e93", sleep:"#81ddc7", detained:"#b7a4f3" };
const canvas=$("cityMap"), ctx=canvas.getContext("2d");
const mapLayout={buildings:[
 {name:"OLD QUARTER",x:80,y:90,w:230,h:142,c:"#2c5557",type:"homes"},
 {name:"MARKET SQUARE",x:390,y:55,w:250,h:150,c:"#635239",type:"market"},
 {name:"TECH PARK",x:790,y:85,w:250,h:165,c:"#354f68",type:"work"},
 {name:"UNIVERSITY",x:90,y:425,w:245,h:150,c:"#4d4965",type:"school"},
 {name:"CITY HOSPITAL",x:420,y:445,w:215,h:130,c:"#65464e",type:"hospital"},
 {name:"BOTANIC GARDEN",x:790,y:420,w:245,h:160,c:"#315b4a",type:"park"}
]};
function esc(value){return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function toast(message){$("toast").textContent=message;$("toast").style.display="block";clearTimeout(toast.timer);toast.timer=setTimeout(()=>$("toast").style.display="none",2100);}
async function api(path,options={}){const response=await fetch(path,{headers:{"Content-Type":"application/json"},...options});const data=await response.json().catch(()=>({detail:"Unexpected server response"}));if(!response.ok)throw new Error(data.detail||"Request failed");return data;}
function initials(name){return String(name||"?").split(" ").map(x=>x[0]).slice(0,2).join("").toUpperCase();}
function stateName(c){return c.state||"home";}
function renderWorld(world){
 state.world=world;
 const m=world.metrics||{};
 $("clock").textContent="DAY "+String(world.day||1).padStart(2,"0")+" · "+world.clock;
 $("population").textContent=m.population??world.residents.length;
 $("happiness").innerHTML=Math.round(m.happiness??0)+'<em>%</em>';
 $("working").textContent=m.working??0;
 $("cases").textContent=m.open_cases??0;
 $("aiTurns").textContent=(m.ai_decisions??0).toLocaleString();
 $("aiTurnFoot").textContent="model-driven resident turns completed";
 const ai=world.ai||{},connected=!!ai.enabled;
 $("aiStatus").classList.toggle("connected",connected);
 $("aiStatusTitle").textContent=connected?"AI minds online":"AI brain disconnected";
 $("aiStatusSub").textContent=connected?(ai.model+" · "+(ai.decisions_per_tick||1)+" minds per cycle"):"Add OPENAI_API_KEY on the server";
 $("railDot").style.background=connected?"#81ddc7":"#d79a69";
 $("railAi").textContent=connected?"AI ONLINE":"AI OFF";
 $("modelName").textContent="MODEL · "+(connected?ai.model:"NOT CONNECTED");
 $("brainHeadline").textContent=connected?"Resident minds are thinking":"Waiting for a model";
 $("brainCopy").textContent=connected?"Each resident receives an individual turn. Their memories, current needs and relationships shape the next decision.":"Connect an API key on the server. Each resident will then receive individual model-driven turns with their own memory and relationships.";
 const memory=world.metrics?.residents_with_memories||0;
 $("memoryProgress").textContent=memory+" / "+world.residents.length;
 $("memoryBar").style.width=(memory/Math.max(1,world.residents.length)*100)+"%";
 $("pauseBtn").textContent=world.running?"Ⅱ Pause":"▶ Resume";
 $("mapLiveText").textContent=world.running?"WORLD SIMULATION ACTIVE":"WORLD SIMULATION PAUSED";
 $("connectionStatus").textContent="SERVER CONNECTED · "+(connected?"AI READY":"AI NOT CONFIGURED");
 $("directoryCount").textContent=world.residents.length;
 renderMap();renderDistricts();renderDirectory();renderTimeline();renderResident();
}
function projectPoint(x,y){
 const cx=600,cy=380;return [cx+(x-cx)*state.zoom,cy+(y-cy)*state.zoom];
}
function roundedRect(x,y,w,h,r){ctx.beginPath();ctx.roundRect(x,y,w,h,r);}
function drawBuilding(b){
 const [x,y]=projectPoint(b.x,b.y),w=b.w*state.zoom,h=b.h*state.zoom;
 ctx.save();ctx.shadowColor="#0009";ctx.shadowBlur=19;ctx.shadowOffsetY=10;
 ctx.fillStyle="#071319";roundedRect(x+8,y+10,w,h,13);ctx.fill();ctx.restore();
 ctx.fillStyle=b.c;ctx.strokeStyle="#8ca9a777";ctx.lineWidth=1.5;roundedRect(x,y,w,h,12);ctx.fill();ctx.stroke();
 ctx.fillStyle="#c6d8d6";ctx.font="700 12px 'DM Mono',monospace";ctx.fillText(b.name,x+14,y+23);
 ctx.fillStyle="#b4c8c4";ctx.globalAlpha=.28;
 for(let wx=x+16;wx<x+w-12;wx+=25)for(let wy=y+39;wy<y+h-9;wy+=23){ctx.fillRect(wx,wy,8,7);}
 ctx.globalAlpha=1;
}
function renderMap(){
 if(!state.world)return;
 const w=1200,h=760;ctx.clearRect(0,0,w,h);
 const bg=ctx.createLinearGradient(0,0,w,h);bg.addColorStop(0,"#1d4144");bg.addColorStop(.55,"#17363b");bg.addColorStop(1,"#102b33");ctx.fillStyle=bg;ctx.fillRect(0,0,w,h);
 ctx.save();ctx.globalAlpha=.22;ctx.strokeStyle="#b1d2c6";ctx.lineWidth=1;
 for(let x=0;x<w;x+=45){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke();}
 for(let y=0;y<h;y+=45){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke();}ctx.restore();
 // Harbour canal and bridge lines.
 ctx.fillStyle="#255568";ctx.beginPath();ctx.moveTo(0,315);ctx.bezierCurveTo(250,255,355,370,575,330);ctx.bezierCurveTo(830,280,955,380,1200,300);ctx.lineTo(1200,370);ctx.bezierCurveTo(930,445,810,345,575,395);ctx.bezierCurveTo(330,445,235,320,0,390);ctx.closePath();ctx.fill();
 ctx.strokeStyle="#6d9ca4";ctx.globalAlpha=.35;ctx.lineWidth=3;ctx.beginPath();ctx.moveTo(0,352);ctx.bezierCurveTo(280,290,355,400,575,362);ctx.bezierCurveTo(825,325,975,405,1200,335);ctx.stroke();ctx.globalAlpha=1;
 // Roads
 ctx.strokeStyle="#81918a";ctx.globalAlpha=.35;ctx.lineWidth=31;
 [[0,390,1200,390],[600,0,600,760],[0,265,1200,265],[0,670,1200,670]].forEach(a=>{ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(a[2],a[3]);ctx.stroke();});ctx.globalAlpha=1;
 ctx.fillStyle="#d0dfd4";ctx.font="10px 'DM Mono',monospace";ctx.fillText("RIVER WALK",20,28);ctx.fillText("ORBIT AVENUE",1000,735);
 mapLayout.buildings.forEach(drawBuilding);
 // Plazas, trees and street details
 for(let i=0;i<42;i++){const x=(i*197+93)%1160+15,y=(i*131+47)%710+20;if(mapLayout.buildings.some(b=>x>b.x-8&&x<b.x+b.w+8&&y>b.y-8&&y<b.y+b.h+8))continue;ctx.fillStyle=i%2?"#5e9a78":"#7eaa81";ctx.globalAlpha=.55;ctx.beginPath();ctx.arc(x,y,4+(i%3),0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;}
 const residents=state.world.residents||[];
 residents.forEach(p=>{
  const pos=p.position||p.pos||[100,100],point=projectPoint(Number(pos[0]),Number(pos[1]));const selected=p.id===state.selected;
  const color=palette[stateName(p)]||palette.home;
  if(state.showMood){const happy=Number(p.happiness??55);ctx.fillStyle=happy>70?"#79d8b5":happy>45?"#e5c67c":"#e88e92";}else{ctx.fillStyle=color;}
  ctx.globalAlpha=.28;ctx.beginPath();ctx.arc(point[0],point[1],selected?18:7,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;
  ctx.beginPath();ctx.fillStyle=state.showMood?(Number(p.happiness??50)>65?"#79d8b5":Number(p.happiness??50)>42?"#e5c67c":"#e88e92"):color;ctx.arc(point[0],point[1],selected?5.8:2.8,0,Math.PI*2);ctx.fill();
  if(selected){ctx.strokeStyle="#f1fffb";ctx.lineWidth=1.5;ctx.beginPath();ctx.arc(point[0],point[1],11,0,Math.PI*2);ctx.stroke();ctx.fillStyle="#fff";ctx.font="bold 11px Manrope";ctx.fillText(p.name,point[0]+13,point[1]-10);}
 });
 ctx.fillStyle="#dce9de";ctx.globalAlpha=.8;ctx.font="10px 'DM Mono',monospace";ctx.fillText("NORTH",1130,27);ctx.fillText("▲",1142,43);ctx.globalAlpha=1;
}
function renderDistricts(){
 const labels=["All districts","Old Quarter","Market Square","Riverside","Tech Park","Garden Ward","Harbour","University Hill","Central Ward"];
 $("districts").innerHTML=labels.map(x=>'<button class="district-chip '+(state.district===x?"active":"")+'" data-district="'+esc(x)+'">'+esc(x)+'</button>').join("");
 document.querySelectorAll("[data-district]").forEach(btn=>btn.onclick=()=>{state.district=btn.dataset.district;renderDistricts();renderDirectory();});
}
function renderResident(){
 if(!state.world)return;
 const p=state.world.residents.find(x=>x.id===state.selected)||state.world.residents[0];if(!p)return;
 $("recordId").textContent="#"+String(p.id).padStart(4,"0");
 const relationships=p.relationships||{},relations=Array.isArray(relationships)?relationships.length:Object.keys(relationships).length;
 const memories=p.memory_count??(p.memories||[]).length,partner=p.partner_name||"Not partnered";
 const needs=[["HAPPINESS",p.happiness],["ENERGY",p.energy],["STRESS",100-Number(p.stress??0)],["TRUST",p.trust]];
 $("residentDetail").innerHTML='<div class="resident-top"><div class="resident-avatar">'+esc(initials(p.name))+'</div><div><div class="resident-name">'+esc(p.name)+'</div><div class="resident-meta">'+esc(p.age)+' YEARS · '+esc(p.job)+' · '+esc(p.district)+'</div><div class="resident-tags"><span class="tag state">'+esc(stateName(p).toUpperCase())+'</span><span class="tag">HOUSEHOLD '+esc(p.family_id??"—")+'</span></div></div></div><div class="resident-quote"><label>WHAT IS ON THEIR MIND</label>'+esc(p.goal||"Going about their day")+'</div><div class="needs">'+needs.map(([n,v])=>'<div class="need-row"><span>'+n+'</span><div class="need-track"><i style="width:'+Math.max(0,Math.min(100,Number(v)||0))+'%"></i></div><span class="need-val">'+Math.round(Number(v)||0)+'</span></div>').join("")+'</div><div class="resident-facts"><span>WALLET <b>₹'+Number(p.money||0).toLocaleString("en-IN")+'</b></span><span>RELATIONSHIPS <b>'+relations+'</b></span><span>MEMORIES <b>'+memories+'</b></span></div><div class="resident-facts"><span>PARTNER <b>'+esc(partner)+'</b></span><span>OPEN CASE <b>'+(p.case_open?"YES":"NO")+'</b></span></div><div class="resident-actions"><button class="primary" id="followResident">◎ Follow</button><button id="talkResident">✧ Talk to them</button></div>';
 $("followResident").onclick=()=>{renderMap();toast("Following "+p.name);};
 $("talkResident").onclick=()=>openChat(p);
}
function renderDirectory(){
 if(!state.world)return;
 const q=$("citizenSearch").value.trim().toLowerCase(),filter=$("citizenFilter").value;
 const list=state.world.residents.filter(p=>(!q||p.name.toLowerCase().includes(q)||p.job.toLowerCase().includes(q)||p.district.toLowerCase().includes(q))&&(filter==="all"||p.state===filter)&&(state.district==="All districts"||p.district===state.district)).slice(0,90);
 $("citizenList").innerHTML=list.map(p=>'<div class="citizen-row '+(p.id===state.selected?"selected":"")+'" data-id="'+p.id+'"><div class="citizen-left"><i class="citizen-dot '+esc(p.state)+'"></i><div><div class="citizen-name">'+esc(p.name)+'</div><div class="citizen-job">'+esc(p.job)+' · '+esc(p.district)+'</div></div></div><span class="citizen-state">'+esc(String(p.state||"home").toUpperCase())+'</span></div>').join("")||'<div class="empty-state">No residents match those filters.</div>';
 document.querySelectorAll(".citizen-row").forEach(row=>row.onclick=()=>{state.selected=Number(row.dataset.id);renderResident();renderDirectory();renderMap();});
}
function renderTimeline(){
 if(!state.world)return;
 const list=state.world.events||[];
 $("timelineList").innerHTML=list.slice(0,9).map(e=>'<article class="timeline-item"><div class="timeline-meta"><span class="timeline-type">'+esc(String(e.kind||"CITY").toUpperCase())+'</span> · '+esc(e.time||"NOW")+'</div><div class="timeline-text">'+esc(e.message)+'</div></article>').join("")||'<div class="empty-state">The city is quiet for now.</div>';
}
async function refresh(){try{const world=await api("/api/state");renderWorld(world);$("connectionStatus").textContent="SERVER CONNECTED · SYNCED";}catch(e){$("connectionStatus").textContent="SERVER NOT REACHABLE";$("aiStatusTitle").textContent="World server unavailable";$("aiStatusSub").textContent="Start the backend to load the city";}}
async function control(payload){try{await api("/api/control",{method:"POST",body:JSON.stringify(payload)});await refresh();}catch(e){toast(e.message);}}
function openChat(p){state.chatResident=p.id;$("chatTitle").textContent="Conversation with "+p.name;$("chatLog").innerHTML='<div class="chat-system">This is a one-to-one conversation with '+esc(p.name)+'. Their AI response is shaped by their profile, memories and relationships.</div>';$("chatInput").value="";$("chatModal").hidden=false;$("chatInput").focus();}
async function sendChat(event){event.preventDefault();const input=$("chatInput"),message=input.value.trim();if(!message||!state.chatResident)return;const send=$("sendChat");send.disabled=true;const log=$("chatLog");log.insertAdjacentHTML("beforeend",'<div class="chat-message user">'+esc(message)+'</div>');input.value="";log.scrollTop=log.scrollHeight;const wait=document.createElement("div");wait.className="chat-message resident";wait.textContent="Thinking…";log.appendChild(wait);try{const result=await api("/api/residents/"+state.chatResident+"/interact",{method:"POST",body:JSON.stringify({message})});wait.textContent=result.reply||"I am not sure what to say.";log.scrollTop=log.scrollHeight;await refresh();}catch(e){wait.textContent=e.message;toast(e.message);}finally{send.disabled=false;input.focus();}}
$("pauseBtn").onclick=()=>control({running:state.world?!state.world.running:true});
document.querySelectorAll("[data-speed]").forEach(b=>b.onclick=()=>{state.speed=Number(b.dataset.speed);document.querySelectorAll("[data-speed]").forEach(x=>x.classList.toggle("active",x===b));control({speed:state.speed});});
$("citizenSearch").addEventListener("input",renderDirectory);$("citizenFilter").addEventListener("change",renderDirectory);
$("mapPeople").onclick=()=>{state.showMood=false;$("mapPeople").classList.add("active");$("mapHeat").classList.remove("active");renderMap();};
$("mapHeat").onclick=()=>{state.showMood=true;$("mapHeat").classList.add("active");$("mapPeople").classList.remove("active");renderMap();};
$("mapReset").onclick=()=>{state.zoom=1;renderMap();};
$("zoomIn").onclick=()=>{state.zoom=Math.min(1.45,state.zoom+.1);renderMap();};
$("zoomOut").onclick=()=>{state.zoom=Math.max(.75,state.zoom-.1);renderMap();};
$("closeChat").onclick=()=>{$("chatModal").hidden=true;};
$("chatModal").addEventListener("click",e=>{if(e.target===$("chatModal"))$("chatModal").hidden=true;});
$("chatForm").addEventListener("submit",sendChat);
$("peopleNav").onclick=()=>{$("directory").scrollIntoView({behavior:"smooth",block:"center"});};
$("eventsNav").onclick=()=>{$("timeline").scrollIntoView({behavior:"smooth",block:"center"});};
$("settingsBtn").onclick=()=>toast("Server settings: configure OPENAI_API_KEY in your backend environment, never in this browser.");
canvas.addEventListener("click",e=>{
 if(!state.world)return;const rect=canvas.getBoundingClientRect();const px=(e.clientX-rect.left)*1200/rect.width,py=(e.clientY-rect.top)*760/rect.height;
 let nearest=18,match=null;
 for(const p of state.world.residents){const pos=p.position||[0,0],projected=projectPoint(pos[0],pos[1]),d=Math.hypot(projected[0]-px,projected[1]-py);if(d<nearest){nearest=d;match=p;}}
 if(match){state.selected=match.id;renderResident();renderDirectory();renderMap();}
});
$("chatModal").hidden=true;
refresh();
state.poll=setInterval(refresh,3500);
})();