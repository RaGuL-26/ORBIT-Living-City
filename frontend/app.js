(() => {
"use strict";
const $ = (id) => document.getElementById(id);
const state = { world:null, selected:1, paused:false, speed:1, zoom:1, showMood:false, chatResident:null, district:"All districts", poll:null, visualPositions:{}, animationFrame:0, followId:null, profileCache:{}, profileLoading:{} };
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
 $("aiStatusSub").textContent=connected?("OLLAMA LOCAL · "+ai.model+" · "+(ai.decisions_per_tick||1)+" minds per cycle"):(ai.detail||"Start Ollama and install the local model");
 $("railDot").style.background=connected?"#81ddc7":"#d79a69";
 $("railAi").textContent=connected?"AI ONLINE":"AI OFF";
 $("modelName").textContent="MODEL · "+(connected?ai.model:"NOT CONNECTED");
 $("brainHeadline").textContent=connected?"Resident minds are thinking":"Waiting for a model";
 $("brainCopy").textContent=connected?"Each resident receives an individual turn. Their memories, current needs and relationships shape the next decision.":"Start the Ollama app and install the configured local model to enable resident minds.";
 const memory=world.metrics?.residents_with_memories||0;
 $("memoryProgress").textContent=memory+" / "+world.residents.length;
 $("memoryBar").style.width=(memory/Math.max(1,world.residents.length)*100)+"%";
 $("pauseBtn").textContent=world.running?"Ⅱ Pause":"▶ Resume";
 const walkingNow=world.residents.filter(p=>p.is_moving).length;
 $("mapLiveText").textContent=world.running?("WORLD LIVE · "+walkingNow+" RESIDENTS MOVING"):"WORLD SIMULATION PAUSED";
 $("connectionStatus").textContent="SERVER CONNECTED · "+(connected?"OLLAMA READY":"OLLAMA NOT READY");
 $("directoryCount").textContent=world.residents.length;
 renderMap();renderDistricts();renderDirectory();renderTimeline();renderResident();
}
function projectPoint(x,y){
 let centerX=600,centerY=380;
 if(state.followId&&state.world){const resident=state.world.residents.find(p=>p.id===state.followId);if(resident){const v=state.visualPositions[String(resident.id)]||{x:Number((resident.position||[600,380])[0]),y:Number((resident.position||[600,380])[1])};centerX=v.x;centerY=v.y;}}
 return [600+(x-centerX)*state.zoom,380+(y-centerY)*state.zoom];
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
const SKIN_TONES=["#f2c6a5","#d9a47f","#bd8060","#986447","#e7b58f","#80523f","#eac9b0","#c58d6a"];
const HAIR_TONES=["#201b1b","#34251f","#5a392b","#1c2630","#765039","#332b46","#a4774b"];
const SHIRT_TONES=["#6eb7a8","#d59c67","#8e9ed0","#c77d8e","#79a5c8","#9e8db9","#c2a66d","#65937b"];
function lookFor(p){
 const n=Number(p.id)||1;
 return {skin:SKIN_TONES[(n*7+3)%SKIN_TONES.length],hair:HAIR_TONES[(n*5+1)%HAIR_TONES.length],shirt:SHIRT_TONES[(n*11+2)%SHIRT_TONES.length],style:n%4,accessory:n%13===0};
}
function drawAvatar(p,x,y,now,selected){
 const n=Number(p.id)||1,look=lookFor(p),phase=n*1.713;
 const status=stateName(p),walking=!!p.is_moving;
 const pace=now*.0065+phase,bob=Math.sin(pace)*(walking?2.1:.8);
 const step=Math.sin(pace*1.8)*(walking?3.2:.45);
 const headY=y-12+bob,bodyY=y+3+bob;
 // Soft ground shadow and selected halo.
 ctx.save();
 ctx.fillStyle="#061117";ctx.globalAlpha=.38;ctx.beginPath();ctx.ellipse(x,y+10,9,3.3,0,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;
 if(selected){ctx.strokeStyle="#eafff9";ctx.lineWidth=1.5;ctx.shadowColor="#8ce5d0";ctx.shadowBlur=12;ctx.beginPath();ctx.arc(x,y-3,17,0,Math.PI*2);ctx.stroke();ctx.shadowBlur=0;}
 // Legs and little shoes animate while travelling / socialising.
 ctx.strokeStyle="#28333a";ctx.lineWidth=3.2;ctx.lineCap="round";
 ctx.beginPath();ctx.moveTo(x-2,bodyY+6);ctx.lineTo(x-3+step*.48,y+9);ctx.moveTo(x+2,bodyY+6);ctx.lineTo(x+3-step*.48,y+9);ctx.stroke();
 ctx.fillStyle="#d8e3df";ctx.beginPath();ctx.ellipse(x-3+step*.48,y+9,2.5,1.6,0,0,Math.PI*2);ctx.ellipse(x+3-step*.48,y+9,2.5,1.6,0,0,Math.PI*2);ctx.fill();
 // Torso, sleeves, neck.
 const shirt=ctx.createLinearGradient(x-7,bodyY,x+7,bodyY+13);shirt.addColorStop(0,look.shirt);shirt.addColorStop(1,"#273b4b");
 ctx.fillStyle=shirt;ctx.beginPath();ctx.moveTo(x-5,bodyY);ctx.quadraticCurveTo(x,bodyY-3,x+5,bodyY);ctx.lineTo(x+8,bodyY+10);ctx.quadraticCurveTo(x,bodyY+14,x-8,bodyY+10);ctx.closePath();ctx.fill();
 ctx.fillStyle=look.skin;ctx.fillRect(x-2,headY+6,4,4);
 // Round shaded face.
 const face=ctx.createRadialGradient(x-3,headY-3,1,x+1,headY+1,10);face.addColorStop(0,"#fff0df");face.addColorStop(.3,look.skin);face.addColorStop(1,"#724d42");
 ctx.fillStyle=face;ctx.beginPath();ctx.ellipse(x,headY,7.1,8.2,0,0,Math.PI*2);ctx.fill();
 // Hair shape varies per resident.
 ctx.fillStyle=look.hair;
 if(look.style===0){ctx.beginPath();ctx.ellipse(x,headY-4.1,7.5,5.2,0,Math.PI,Math.PI*2);ctx.fill();ctx.fillRect(x-7,headY-4,2,4);}
 else if(look.style===1){ctx.beginPath();ctx.ellipse(x-1,headY-5,7.5,4.8,-.1,Math.PI,Math.PI*2);ctx.fill();ctx.beginPath();ctx.ellipse(x+5,headY-1,2.4,5,0,0,Math.PI*2);ctx.fill();}
 else if(look.style===2){ctx.beginPath();ctx.ellipse(x,headY-4,7.4,4.2,0,Math.PI,Math.PI*2);ctx.fill();ctx.beginPath();ctx.moveTo(x-7,headY-4);ctx.quadraticCurveTo(x-5,headY-10,x,headY-9);ctx.quadraticCurveTo(x+7,headY-9,x+7,headY-3);ctx.closePath();ctx.fill();}
 else{ctx.beginPath();ctx.ellipse(x,headY-3,8,5.5,0,Math.PI,Math.PI*2);ctx.fill();ctx.beginPath();ctx.ellipse(x-6,headY+2,2,7,0,0,Math.PI*2);ctx.ellipse(x+6,headY+2,2,7,0,0,Math.PI*2);ctx.fill();}
 // Eyes blink occasionally; facial details remain visible at normal map scale.
 const blink=(Math.sin(now*.0016+n*8.1)>.997);
 ctx.strokeStyle="#392c2b";ctx.fillStyle="#2b2727";ctx.lineWidth=1;
 if(blink){ctx.beginPath();ctx.moveTo(x-3.6,headY-.5);ctx.lineTo(x-1.8,headY-.5);ctx.moveTo(x+1.8,headY-.5);ctx.lineTo(x+3.6,headY-.5);ctx.stroke();}
 else{ctx.beginPath();ctx.arc(x-2.7,headY-.5,.75,0,Math.PI*2);ctx.arc(x+2.7,headY-.5,.75,0,Math.PI*2);ctx.fill();}
 ctx.strokeStyle="#75483f";ctx.lineWidth=.8;ctx.beginPath();ctx.arc(x,headY+2.3,1.7,.15,Math.PI-.15);ctx.stroke();
 if(look.accessory){ctx.strokeStyle="#d7c28d";ctx.lineWidth=1.2;ctx.beginPath();ctx.arc(x,headY-1,8.5,Math.PI*1.05,Math.PI*1.95);ctx.stroke();}
 // Tiny state marker floats over the resident.
 if(selected){ctx.fillStyle="#f5fffc";ctx.font="700 11px Manrope";ctx.fillText(p.name,x+13,headY-8);}
 ctx.restore();
}
function renderMap(){
 if(!state.world)return;
 const w=1200,h=760,now=performance.now();ctx.clearRect(0,0,w,h);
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
 const selectedResident=residents.find(p=>p.id===state.selected);
 if(selectedResident){
  const origin=state.visualPositions[String(selectedResident.id)]||{x:Number((selectedResident.position||[600,380])[0]),y:Number((selectedResident.position||[600,380])[1])};
  const originPoint=projectPoint(origin.x,origin.y);
  (selectedResident.friend_ids||[]).slice(0,8).forEach(friendId=>{
   const friend=residents.find(p=>p.id===friendId);if(!friend)return;
   const pos=state.visualPositions[String(friend.id)]||{x:Number((friend.position||[0,0])[0]),y:Number((friend.position||[0,0])[1])};
   const end=projectPoint(pos.x,pos.y);
   ctx.save();ctx.strokeStyle="#94cfc0";ctx.globalAlpha=.24;ctx.setLineDash([5,6]);ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(originPoint[0],originPoint[1]);ctx.lineTo(end[0],end[1]);ctx.stroke();ctx.restore();
  });
 }
 residents.forEach(p=>{
  const target=p.position||p.pos||[100,100],key=String(p.id);
  if(!state.visualPositions[key])state.visualPositions[key]={x:Number(target[0]),y:Number(target[1])};
  const visual=state.visualPositions[key],dx=Number(target[0])-visual.x,dy=Number(target[1])-visual.y;
  visual.x+=dx*.065;visual.y+=dy*.065;
  const wander=stateName(p)==="social"?3.4:stateName(p)==="work"?1.2:.45;
  const phase=(Number(p.id)||1)*1.713;
  const px=visual.x+Math.sin(now*.0008+phase)*wander,py=visual.y+Math.cos(now*.0007+phase)*wander*.55;
  const point=projectPoint(px,py);
  if(state.showMood){const happiness=Math.max(0,Math.min(100,Number(p.happiness)||50));const stress=Math.max(0,Math.min(100,Number(p.stress)||0));const moodColor=happiness<40||stress>70?"#ed8e93":happiness>72&&stress<35?"#81ddc7":"#e9bd75";ctx.save();ctx.fillStyle=moodColor;ctx.globalAlpha=.12+stress*.0015;ctx.beginPath();ctx.arc(point[0],point[1],9+stress*.11,0,Math.PI*2);ctx.fill();ctx.restore();}
  drawAvatar(p,point[0],point[1],now,p.id===state.selected);
 });
 ctx.fillStyle="#dce9de";ctx.globalAlpha=.8;ctx.font="10px 'DM Mono',monospace";ctx.fillText("NORTH",1130,27);ctx.fillText("▲",1142,43);ctx.globalAlpha=1;
 const modeLabel=$("mapModeLabel");if(modeLabel)modeLabel.textContent=state.showMood?"MOOD HEAT":"PEOPLE + FRIEND LINKS";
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
 const relationships=p.relationships||{},relations=Object.keys(relationships).length+(p.friend_ids||[]).filter(id=>!relationships[String(id)]).length;
 const memories=p.memory_count??0,partner=p.partner_name||"Not partnered";
 const needs=[["HAPPINESS",p.happiness],["ENERGY",p.energy],["STRESS",100-Number(p.stress??0)],["TRUST",p.trust]];
 $("residentDetail").innerHTML='<div class="resident-top"><div class="resident-avatar">'+esc(initials(p.name))+'</div><div><div class="resident-name">'+esc(p.name)+'</div><div class="resident-meta">'+esc(p.age)+' YEARS · '+esc(p.job)+' · '+esc(p.district)+'</div><div class="resident-tags"><span class="tag state">'+esc(stateName(p).toUpperCase())+'</span><span class="tag">HOUSEHOLD '+esc(p.family_id??"—")+'</span></div></div></div><div class="resident-quote"><label>WHAT IS ON THEIR MIND</label>'+esc(p.goal||"Going about their day")+'</div><div class="needs">'+needs.map(([n,v])=>'<div class="need-row"><span>'+n+'</span><div class="need-track"><i style="width:'+Math.max(0,Math.min(100,Number(v)||0))+'%"></i></div><span class="need-val">'+Math.round(Number(v)||0)+'</span></div>').join("")+'</div><div class="resident-facts"><span>WALLET <b>₹'+Number(p.money||0).toLocaleString("en-IN")+'</b></span><span>CONNECTIONS <b>'+relations+'</b></span><span>MEMORIES <b>'+memories+'</b></span></div><div class="resident-facts"><span>PARTNER <b>'+esc(partner)+'</b></span><span>OPEN CASE <b>'+(p.case_open?"YES":"NO")+'</b></span></div><div class="resident-actions"><button class="primary" id="followResident">◎ Center on map</button><button id="thinkResident">✧ Think now</button><button id="talkResident">Talk</button></div><div id="residentDeepDive" class="resident-deep-dive"><div class="profile-loading">Loading personal history…</div></div>';
 $("followResident").onclick=()=>{state.followId=p.id;state.zoom=Math.max(state.zoom,1.08);renderMap();toast("Centered on "+p.name);};
 $("thinkResident").onclick=()=>thinkResident(p);
 $("talkResident").onclick=()=>openChat(p);
 renderResidentDeepDive(p.id);
 if(!state.profileCache[p.id])loadResidentProfile(p.id);
}
function renderResidentDeepDive(id){
 const root=$("residentDeepDive"),profile=state.profileCache[id];if(!root||!profile)return;
 const personality=Object.entries(profile.personality||{});
 const traitHtml=personality.map(([key,value])=>'<span class="trait-chip"><small>'+esc(key.replaceAll("_"," "))+'</small><b>'+esc(value)+'</b></span>').join("")||'<span class="profile-muted">No personality notes yet.</span>';
 const relations=profile.relationships||{};
 const ids=[...new Set([...Object.keys(relations).map(Number),...(profile.friend_ids||[]),...(profile.partner_id?[profile.partner_id]:[])])].filter(Number.isFinite).slice(0,6);
 const relationHtml=ids.map(rid=>{
  const target=state.world.residents.find(x=>x.id===rid),rel=relations[String(rid)]||{};if(!target)return "";
  const label=rel.label||(rid===profile.partner_id?"partner":"friend"),trust=Math.max(0,Math.min(100,Number(rel.trust??60)));
  return '<div class="relationship-row"><span class="relation-avatar">'+esc(initials(target.name))+'</span><div class="relation-main"><b>'+esc(target.name)+'</b><small>'+esc(label)+'</small></div><div class="relation-trust"><i style="width:'+trust+'%"></i></div></div>';
 }).join("")||'<div class="profile-muted">Their social circle will appear as they meet people.</div>';
 const memories=(profile.memories||[]).slice(-3).reverse();
 const memoryHtml=memories.map(m=>'<div class="memory-row"><small>DAY '+esc(m.day??"—")+' · '+esc(m.time??"")+'</small><p>'+esc(m.text)+'</p></div>').join("")||'<div class="profile-muted">No personal memories recorded yet. Their story is just beginning.</div>';
 root.innerHTML='<section class="profile-section"><div class="profile-heading">PERSONALITY <span>INDIVIDUAL TRAITS</span></div><div class="trait-grid">'+traitHtml+'</div></section><section class="profile-section"><div class="profile-heading">SOCIAL CIRCLE <span>'+ids.length+' KNOWN</span></div><div class="relationship-list">'+relationHtml+'</div></section><section class="profile-section"><div class="profile-heading">RECENT MEMORIES <span>LAST 3</span></div><div class="memory-list">'+memoryHtml+'</div></section><div class="influence-note">You can offer advice or challenge their plans. They still make their own choices.</div>';
}
async function loadResidentProfile(id){
 if(state.profileCache[id]){renderResidentDeepDive(id);return;}
 if(state.profileLoading[id])return;
 state.profileLoading[id]=true;
 try{const profile=await api("/api/residents/"+id);state.profileCache[id]=profile;if(state.selected===id)renderResidentDeepDive(id);}
 catch(error){const root=$("residentDeepDive");if(root&&state.selected===id)root.innerHTML='<div class="profile-muted">Could not load this resident’s personal history: '+esc(error.message)+'</div>';}
 finally{delete state.profileLoading[id];}
}
async function thinkResident(p){
 const button=$("thinkResident");if(button)button.disabled=true;
 try{await api("/api/agents/"+p.id+"/think",{method:"POST"});delete state.profileCache[p.id];await refresh();await loadResidentProfile(p.id);toast(p.name+" made a fresh decision.");}
 catch(error){toast(error.message);}
 finally{if(button)button.disabled=false;}
}
function renderDirectory(){
 if(!state.world)return;
 const q=$("citizenSearch").value.trim().toLowerCase(),filter=$("citizenFilter").value;
 const list=state.world.residents.filter(p=>(!q||p.name.toLowerCase().includes(q)||p.job.toLowerCase().includes(q)||p.district.toLowerCase().includes(q))&&(filter==="all"||p.state===filter)&&(state.district==="All districts"||p.district===state.district)).slice(0,90);
 $("citizenList").innerHTML=list.map(p=>'<div class="citizen-row '+(p.id===state.selected?"selected":"")+'" data-id="'+p.id+'"><div class="citizen-left"><i class="citizen-dot '+esc(p.state)+'"></i><div><div class="citizen-name">'+esc(p.name)+'</div><div class="citizen-job">'+esc(p.job)+' · '+esc(p.district)+'</div></div></div><span class="citizen-state">'+esc(String(p.state||"home").toUpperCase())+'</span></div>').join("")||'<div class="empty-state">No residents match those filters.</div>';
 document.querySelectorAll(".citizen-row").forEach(row=>row.onclick=()=>{state.selected=Number(row.dataset.id);state.followId=state.selected;renderResident();renderDirectory();renderMap();});
}
function renderTimeline(){
 if(!state.world)return;
 const list=state.world.events||[];
 $("timelineList").innerHTML=list.slice(0,9).map(e=>'<article class="timeline-item"><div class="timeline-meta"><span class="timeline-type">'+esc(String(e.kind||"CITY").toUpperCase())+'</span> · '+esc(e.time||"NOW")+'</div><div class="timeline-text">'+esc(e.message)+'</div></article>').join("")||'<div class="empty-state">The city is quiet for now.</div>';
}
async function refresh(){try{const world=await api("/api/state");renderWorld(world);$("connectionStatus").textContent="SERVER CONNECTED · SYNCED";}catch(e){$("connectionStatus").textContent="SERVER NOT REACHABLE";$("aiStatusTitle").textContent="World server unavailable";$("aiStatusSub").textContent="Start the backend to load the city";}}
async function control(payload){try{await api("/api/control",{method:"POST",body:JSON.stringify(payload)});await refresh();}catch(e){toast(e.message);}}
function openChat(p){state.chatResident=p.id;$("chatTitle").textContent="Conversation with "+p.name;$("chatLog").innerHTML='<div class="chat-system">Speak to '+esc(p.name)+' directly. Their response is shaped by their personality and memories; they can disagree with your suggestions.</div>';$("chatInput").value="";$("chatModal").hidden=false;$("chatInput").focus();}
async function sendChat(event){event.preventDefault();const input=$("chatInput"),message=input.value.trim();if(!message||!state.chatResident)return;const send=$("sendChat");send.disabled=true;const log=$("chatLog");log.insertAdjacentHTML("beforeend",'<div class="chat-message user">'+esc(message)+'</div>');input.value="";log.scrollTop=log.scrollHeight;const wait=document.createElement("div");wait.className="chat-message resident";wait.textContent="Thinking…";log.appendChild(wait);try{const result=await api("/api/residents/"+state.chatResident+"/interact",{method:"POST",body:JSON.stringify({message})});wait.textContent=result.reply||"I am not sure what to say.";log.scrollTop=log.scrollHeight;delete state.profileCache[state.chatResident];await refresh();await loadResidentProfile(state.chatResident);}catch(e){wait.textContent=e.message;toast(e.message);}finally{send.disabled=false;input.focus();}}
$("pauseBtn").onclick=()=>control({running:state.world?!state.world.running:true});
document.querySelectorAll("[data-speed]").forEach(b=>b.onclick=()=>{state.speed=Number(b.dataset.speed);document.querySelectorAll("[data-speed]").forEach(x=>x.classList.toggle("active",x===b));control({speed:state.speed});});
$("citizenSearch").addEventListener("input",renderDirectory);$("citizenFilter").addEventListener("change",renderDirectory);
$("mapPeople").onclick=()=>{state.showMood=false;$("mapPeople").classList.add("active");$("mapHeat").classList.remove("active");renderMap();};
$("mapHeat").onclick=()=>{state.showMood=true;$("mapHeat").classList.add("active");$("mapPeople").classList.remove("active");renderMap();};
$("mapReset").onclick=()=>{state.zoom=1;state.followId=null;renderMap();};
$("zoomIn").onclick=()=>{state.zoom=Math.min(1.45,state.zoom+.1);renderMap();};
$("zoomOut").onclick=()=>{state.zoom=Math.max(.75,state.zoom-.1);renderMap();};
$("closeChat").onclick=()=>{$("chatModal").hidden=true;};
$("chatModal").addEventListener("click",e=>{if(e.target===$("chatModal"))$("chatModal").hidden=true;});
$("chatForm").addEventListener("submit",sendChat);
document.querySelectorAll("[data-chat-prompt]").forEach(button=>button.addEventListener("click",()=>{$("chatInput").value=button.dataset.chatPrompt||"";$("chatInput").focus();}));
$("peopleNav").onclick=()=>{$("directory").scrollIntoView({behavior:"smooth",block:"center"});};
$("eventsNav").onclick=()=>{$("timeline").scrollIntoView({behavior:"smooth",block:"center"});};
$("settingsBtn").onclick=()=>toast("Server settings: configure Ollama in your backend environment, never in this browser.");
canvas.addEventListener("click",e=>{
 if(!state.world)return;const rect=canvas.getBoundingClientRect();const px=(e.clientX-rect.left)*1200/rect.width,py=(e.clientY-rect.top)*760/rect.height;
 let nearest=24,match=null;
 for(const p of state.world.residents){const visual=state.visualPositions[String(p.id)]||{x:(p.position||[0,0])[0],y:(p.position||[0,0])[1]},projected=projectPoint(visual.x,visual.y),d=Math.hypot(projected[0]-px,projected[1]-py);if(d<nearest){nearest=d;match=p;}}
 if(match){state.selected=match.id;state.followId=match.id;renderResident();renderDirectory();renderMap();}
});
$("chatModal").hidden=true;
refresh();
function animate(){renderMap();state.animationFrame=requestAnimationFrame(animate);}
state.animationFrame=requestAnimationFrame(animate);
state.poll=setInterval(refresh,1000);
})();