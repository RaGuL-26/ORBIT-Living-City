(() => {
"use strict";
const $ = (id) => document.getElementById(id);
const state = { world:null, selected:1, paused:false, speed:1, zoom:1, showMood:false, chatResident:null, district:"All districts", poll:null, visualPositions:{}, animationFrame:0, followId:null, profileCache:{}, profileLoading:{}, feedItems:[], feedFilter:"all", feedLive:true, feedUnread:0, feedHeadStamp:0, lastFrameTime:0 };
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
 $("brainCopy").textContent=connected?"Residents keep personal ambitions, next-step plans and memories. Their decisions run in the background while the city keeps moving.":"Start the Ollama app and install the configured local model to enable resident minds.";
 const memory=world.metrics?.residents_with_memories||0;
 $("memoryProgress").textContent=memory+" / "+world.residents.length;
 $("memoryBar").style.width=(memory/Math.max(1,world.residents.length)*100)+"%";
 $("pauseBtn").textContent=world.running?"Ⅱ Pause":"▶ Resume";
 const walkingNow=world.residents.filter(p=>p.is_moving).length;
 $("mapLiveText").textContent=world.running?("WORLD LIVE · "+walkingNow+" RESIDENTS MOVING"):"WORLD SIMULATION PAUSED";
 $("connectionStatus").textContent="SERVER CONNECTED · "+(connected?"OLLAMA READY":"OLLAMA NOT READY");
 $("directoryCount").textContent=world.residents.length;
 renderMap();renderDistricts();renderDirectory();renderResident();
}
function projectPoint(x,y,z=0){
 let centerX=600,centerY=380;
 if(state.followId&&state.world){
  const resident=state.world.residents.find(p=>p.id===state.followId);
  if(resident){const v=state.visualPositions[String(resident.id)]||{x:Number((resident.position||[600,380])[0]),y:Number((resident.position||[600,380])[1])};centerX=v.x;centerY=v.y;}
 }
 const dx=(x-centerX)*state.zoom,dy=(y-centerY)*state.zoom;
 // A compact oblique projection: readable isometric depth without a WebGL dependency.
 return [600+dx*.78-dy*.34,380+dx*.18+dy*.48-z*state.zoom];
}
function polygon(points,fill,stroke=null,lineWidth=1){
 ctx.beginPath();points.forEach((point,i)=>{if(i===0)ctx.moveTo(point[0],point[1]);else ctx.lineTo(point[0],point[1]);});
 ctx.closePath();ctx.fillStyle=fill;ctx.fill();
 if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=lineWidth;ctx.stroke();}
}
function worldPolygon(points,fill,stroke=null,lineWidth=1){
 polygon(points.map(p=>projectPoint(p[0],p[1],p[2]||0)),fill,stroke,lineWidth);
}
function worldLine(points,color,width=1,dash=[]){
 ctx.save();ctx.beginPath();points.forEach((p,i)=>{const q=projectPoint(p[0],p[1],p[2]||0);if(i===0)ctx.moveTo(q[0],q[1]);else ctx.lineTo(q[0],q[1]);});
 ctx.strokeStyle=color;ctx.lineWidth=width;ctx.setLineDash(dash);ctx.stroke();ctx.restore();
}
function drawCuboid(x,y,w,h,height,colors,baseZ=0,details=false){
 const a=projectPoint(x,y,baseZ),b=projectPoint(x+w,y,baseZ),c=projectPoint(x+w,y+h,baseZ),d=projectPoint(x,y+h,baseZ);
 const A=projectPoint(x,y,baseZ+height),B=projectPoint(x+w,y,baseZ+height),C=projectPoint(x+w,y+h,baseZ+height),D=projectPoint(x,y+h,baseZ+height);
 if(baseZ===0){ctx.save();ctx.globalAlpha=.32;polygon([[a[0]+8,a[1]+12],[b[0]+8,b[1]+12],[c[0]+8,c[1]+12],[d[0]+8,d[1]+12]],"#02090d");ctx.restore();}
 // Two visible vertical faces and the roof create the raised-building silhouette.
 polygon([b,c,C,B],colors.sideB);
 polygon([d,c,C,D],colors.sideA);
 const roof=ctx.createLinearGradient(A[0],A[1],C[0],C[1]);roof.addColorStop(0,colors.top);roof.addColorStop(1,colors.roof||colors.top);
 polygon([A,B,C,D],roof,"#d7eee033",1);
 if(details){
  for(let t=.16;t<.92;t+=.25){
   const wx=x+w*t;
   const p1=projectPoint(wx-4,y+h,8),p2=projectPoint(wx+4,y+h,8),p3=projectPoint(wx+4,y+h,24),p4=projectPoint(wx-4,y+h,24);
   polygon([p1,p2,p3,p4],"#bce4e3b8","#e3ffff55",.6);
  }
  for(let t=.18;t<.88;t+=.28){
   const wy=y+h*t;
   const p1=projectPoint(x+w,wy-4,8),p2=projectPoint(x+w,wy+4,8),p3=projectPoint(x+w,wy+4,23),p4=projectPoint(x+w,wy-4,23);
   polygon([p1,p2,p3,p4],"#bce4e3a8");
  }
 }
 return {a,b,c,d,A,B,C,D};
}
function drawBuilding(b){
 const paletteByType={
  homes:{top:"#527d78",roof:"#3c6864",sideA:"#244c4d",sideB:"#315c5b"},
  market:{top:"#b18a4d",roof:"#8f6c3d",sideA:"#5d4930",sideB:"#745832"},
  work:{top:"#628ba4",roof:"#456b87",sideA:"#263f57",sideB:"#365773"},
  school:{top:"#8983ad",roof:"#69648d",sideA:"#3b3a5b",sideB:"#4d4a70"},
  hospital:{top:"#bd7b82",roof:"#9b5b65",sideA:"#603b49",sideB:"#764954"},
  park:{top:"#58916d",roof:"#3f7657",sideA:"#28553f",sideB:"#38694d"}
 };
 const colors=paletteByType[b.type]||paletteByType.homes;
 const height=b.type==="work"?58:b.type==="hospital"?43:b.type==="school"?34:b.type==="market"?28:b.type==="park"?9:32;
 drawCuboid(b.x,b.y,b.w,b.h,height,colors,0,b.type!=="park");
 if(b.type==="homes"){
  drawCuboid(b.x+35,b.y+28,48,35,14,{top:"#c58d70",roof:"#a46e59",sideA:"#704d43",sideB:"#845847"},height,false);
  drawCuboid(b.x+125,b.y+58,55,40,13,{top:"#d5ae78",roof:"#aa8257",sideA:"#73563f",sideB:"#8a6747"},height,false);
 }else if(b.type==="market"){
  for(let i=0;i<3;i++)drawCuboid(b.x+28+i*66,b.y+38,42,34,7,{top:i%2?"#e7bd76":"#d58c70",roof:"#b77d56",sideA:"#75513b",sideB:"#936344"},height,false);
 }else if(b.type==="work"){
  drawCuboid(b.x+42,b.y+35,48,45,28,{top:"#8ec0c8",roof:"#5b8998",sideA:"#315466",sideB:"#3f6c7e"},height,false);
  drawCuboid(b.x+132,b.y+55,58,48,19,{top:"#9cc5c2",roof:"#648f91",sideA:"#31515e",sideB:"#426b79"},height,false);
 }else if(b.type==="school"){
  drawCuboid(b.x+47,b.y+35,125,62,10,{top:"#c8bb91",roof:"#9b8e70",sideA:"#625a4d",sideB:"#766d58"},height,false);
  const sign=projectPoint(b.x+b.w*.5,b.y+b.h*.27,height+12);ctx.fillStyle="#f4edc9";ctx.font="700 10px Manrope";ctx.fillText("CAMPUS",sign[0]-20,sign[1]);
 }else if(b.type==="hospital"){
  const cross=projectPoint(b.x+b.w*.52,b.y+b.h*.34,height+3);
  ctx.fillStyle="#f4e6df";ctx.fillRect(cross[0]-3,cross[1]-13,6,26);ctx.fillRect(cross[0]-13,cross[1]-3,26,6);
 }else if(b.type==="park"){
  const pond=projectPoint(b.x+b.w*.61,b.y+b.h*.55,height+2);
  ctx.save();ctx.fillStyle="#5ca5a4";ctx.globalAlpha=.9;ctx.beginPath();ctx.ellipse(pond[0],pond[1],28*state.zoom,13*state.zoom,-.12,0,Math.PI*2);ctx.fill();ctx.restore();
  for(let i=0;i<5;i++)drawTree(b.x+35+i*40,b.y+48+(i%2)*28,i,.78);
 }
 const label=projectPoint(b.x+9,b.y+14,height+5);
 ctx.save();ctx.font="700 10px 'DM Mono',monospace";ctx.textBaseline="middle";
 const width=ctx.measureText(b.name).width+12;ctx.fillStyle="#08171dcc";ctx.beginPath();ctx.roundRect(label[0]-2,label[1]-8,width,16,4);ctx.fill();
 ctx.fillStyle="#e3f0e9";ctx.fillText(b.name,label[0]+4,label[1]);ctx.restore();
}
function drawStreetLamp(x,y){
 const p=projectPoint(x,y),s=state.zoom;
 ctx.save();ctx.fillStyle="#07141a";ctx.globalAlpha=.32;ctx.beginPath();ctx.ellipse(p[0]+3,p[1]+5,7*s,3*s,0,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;
 ctx.strokeStyle="#263e43";ctx.lineWidth=3*s;ctx.lineCap="round";ctx.beginPath();ctx.moveTo(p[0],p[1]);ctx.lineTo(p[0],p[1]-27*s);ctx.lineTo(p[0]+7*s,p[1]-31*s);ctx.stroke();
 ctx.fillStyle="#f7d99a";ctx.shadowColor="#f7d99a";ctx.shadowBlur=13*s;ctx.beginPath();ctx.ellipse(p[0]+8*s,p[1]-31*s,4*s,2.8*s,0,0,Math.PI*2);ctx.fill();ctx.restore();
}
function drawCar(x,y,color){
 const p=projectPoint(x,y,1),s=state.zoom;
 ctx.save();ctx.fillStyle="#061016";ctx.globalAlpha=.42;ctx.beginPath();ctx.ellipse(p[0]+2*s,p[1]+7*s,17*s,7*s,0,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;
 const body=[[p[0]-18*s,p[1]],[p[0]-7*s,p[1]-7*s],[p[0]+13*s,p[1]-3*s],[p[0]+18*s,p[1]+3*s],[p[0]+6*s,p[1]+10*s],[p[0]-14*s,p[1]+6*s]];
 polygon(body,color,"#e5f1e977",.7);
 polygon([[p[0]-6*s,p[1]-6*s],[p[0]+7*s,p[1]-3*s],[p[0]+2*s,p[1]-10*s],[p[0]-4*s,p[1]-11*s]],"#a9d0d1","#e7ffff88",.6);
 polygon([[p[0]+7*s,p[1]-3*s],[p[0]+13*s,p[1]-3*s],[p[0]+8*s,p[1]-9*s],[p[0]+2*s,p[1]-10*s]],"#527a83","#dffaff55",.5);
 ctx.fillStyle="#10191f";[[-10,5],[10,5]].forEach(([dx,dy])=>{ctx.beginPath();ctx.ellipse(p[0]+dx*s,p[1]+dy*s,3.2*s,2.4*s,0,0,Math.PI*2);ctx.fill();});
 ctx.fillStyle="#f7dca3";ctx.fillRect(p[0]+15*s,p[1]+1*s,2*s,2*s);ctx.restore();
}
function drawTree(x,y,index,scale=1){
 const p=projectPoint(x,y),s=scale*state.zoom;
 ctx.save();
 ctx.fillStyle="#07120f";ctx.globalAlpha=.3;ctx.beginPath();ctx.ellipse(p[0]+3,p[1]+6,11*s,4*s,-.15,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;
 ctx.fillStyle="#75543b";ctx.fillRect(p[0]-2*s,p[1]-1*s,4*s,11*s);
 const greens=["#39785c","#4b8d69","#5e9b70","#36775c"],leaf=greens[index%greens.length];
 const grad=ctx.createRadialGradient(p[0]-4*s,p[1]-15*s,1,p[0],p[1]-8*s,18*s);grad.addColorStop(0,"#a5d18a");grad.addColorStop(.45,leaf);grad.addColorStop(1,"#1f513e");
 ctx.fillStyle=grad;
 [[-5,-15,10],[5,-17,11],[0,-25,10],[-1,-8,9]].forEach(([ox,oy,r])=>{ctx.beginPath();ctx.arc(p[0]+ox*s,p[1]+oy*s,r*s,0,Math.PI*2);ctx.fill();});
 ctx.restore();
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
 const bg=ctx.createLinearGradient(0,0,w,h);bg.addColorStop(0,"#183b3d");bg.addColorStop(.5,"#163238");bg.addColorStop(1,"#10262e");ctx.fillStyle=bg;ctx.fillRect(0,0,w,h);
 // Isometric ground grid: the angled lines establish the camera and scale.
 ctx.save();ctx.strokeStyle="#9dc8b7";ctx.globalAlpha=.12;ctx.lineWidth=1;
 for(let x=0;x<=1200;x+=70){const a=projectPoint(x,0),b=projectPoint(x,760);ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.stroke();}
 for(let y=0;y<=760;y+=70){const a=projectPoint(0,y),b=projectPoint(1200,y);ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.stroke();}
 ctx.restore();
 // Meandering canal with raised banks and subtle water highlights.
 const riverTop=[[0,315],[160,292],[320,320],[480,305],[650,335],[820,305],[1000,290],[1200,260]];
 const riverBottom=[[1200,355],[1000,385],[820,405],[650,390],[480,365],[320,385],[160,355],[0,390]];
 worldPolygon(riverTop.concat(riverBottom),"#24596a");
 worldLine(riverTop,"#78aeb0aa",3);
 worldLine(riverBottom.slice().reverse(),"#0c333f99",3);
 // Streets and pavements are drawn as proper angled slabs, not flat screen-space lines.
 worldPolygon([[0,370],[1200,370],[1200,420],[0,420]],"#64736d");
 worldPolygon([[0,379],[1200,379],[1200,412],[0,412]],"#344950");
 worldPolygon([[690,0],[755,0],[755,760],[690,760]],"#65746d");
 worldPolygon([[700,0],[745,0],[745,760],[700,760]],"#344950");
 worldPolygon([[0,250],[1200,250],[1200,278],[0,278]],"#4e625e");
 worldPolygon([[0,655],[1200,655],[1200,682],[0,682]],"#4e625e");
 worldLine([[0,395],[1200,395]],"#d6d1a766",2,[14,13]);
 worldLine([[722,0],[722,760]],"#d6d1a744",2,[14,13]);
 // Crosswalk markings at the central bridge.
 for(let i=0;i<7;i++)worldPolygon([[690+i*9,356],[695+i*9,356],[695+i*9,375],[690+i*9,375]],"#e3e7d2aa");
 // Sidewalk pockets and small public plazas.
 worldPolygon([[335,435],[415,435],[415,495],[335,495]],"#4c755e");
 worldPolygon([[680,170],[745,170],[745,235],[680,235]],"#4c755e");
 worldLine([[30,28],[180,28]],"#8fc5ae55",1);
 const riverLabel=projectPoint(130,345);ctx.fillStyle="#a9d5d0";ctx.font="9px 'DM Mono',monospace";ctx.fillText("RIVER WALK",riverLabel[0]-26,riverLabel[1]);
 const avenueLabel=projectPoint(970,440);ctx.fillStyle="#d6e0d3";ctx.fillText("ORBIT AVENUE",avenueLabel[0]-34,avenueLabel[1]);
 // Relationship links sit on the ground so buildings and people naturally overlap them.
 const residents=state.world.residents||[];
 const selectedResident=residents.find(p=>p.id===state.selected);
 if(selectedResident){
  const origin=state.visualPositions[String(selectedResident.id)]||{x:Number((selectedResident.position||[600,380])[0]),y:Number((selectedResident.position||[600,380])[1])};
  const originPoint=projectPoint(origin.x,origin.y);
  (selectedResident.friend_ids||[]).slice(0,8).forEach(friendId=>{
   const friend=residents.find(p=>p.id===friendId);if(!friend)return;
   const pos=state.visualPositions[String(friend.id)]||{x:Number((friend.position||[0,0])[0]),y:Number((friend.position||[0,0])[1])};
   const end=projectPoint(pos.x,pos.y);
   ctx.save();ctx.strokeStyle="#b3e6d4";ctx.globalAlpha=.2;ctx.setLineDash([4,7]);ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(originPoint[0],originPoint[1]);ctx.lineTo(end[0],end[1]);ctx.stroke();ctx.restore();
  });
 }
 const objects=[];
 mapLayout.buildings.forEach(b=>objects.push({depth:(b.x+b.w)*.18+(b.y+b.h)*.48,draw:()=>drawBuilding(b)}));
 // Deterministic street trees; keep pavements and landmark footprints clear.
 for(let i=0;i<58;i++){
  const x=(i*173+71)%1160+20,y=(i*127+53)%710+20;
  const inBuilding=mapLayout.buildings.some(b=>x>b.x-16&&x<b.x+b.w+16&&y>b.y-16&&y<b.y+b.h+16);
  if(inBuilding||Math.abs(y-395)<62||Math.abs(x-722)<68||Math.abs(y-265)<32||Math.abs(y-668)<30)continue;
  objects.push({depth:x*.18+y*.48,draw:()=>drawTree(x,y,i,.72+(i%3)*.12)});
 }
 [[315,300],[1020,300],[360,470],[900,470],[665,215],[780,540],[250,620],[1080,620]].forEach(point=>objects.push({depth:point[0]*.18+point[1]*.48,draw:()=>drawStreetLamp(point[0],point[1])}));
 [[260,395,"#b7c7bd"],[940,395,"#c38c69"],[722,555,"#809db7"],[722,170,"#c5a16a"]].forEach(car=>objects.push({depth:car[0]*.18+car[1]*.48,draw:()=>drawCar(car[0],car[1],car[2])}));
 residents.forEach(p=>{
  const target=p.position||p.pos||[100,100],key=String(p.id);
  if(!state.visualPositions[key])state.visualPositions[key]={x:Number(target[0]),y:Number(target[1])};
  const visual=state.visualPositions[key],dx=Number(target[0])-visual.x,dy=Number(target[1])-visual.y;
  visual.x+=dx*.065;visual.y+=dy*.065;
  const wander=stateName(p)==="social"?3.4:stateName(p)==="work"?1.2:.45;
  const phase=(Number(p.id)||1)*1.713;
  const px=visual.x+Math.sin(now*.0008+phase)*wander,py=visual.y+Math.cos(now*.0007+phase)*wander*.55;
  objects.push({depth:px*.18+py*.48,draw:()=>{
   const point=projectPoint(px,py);
   if(state.showMood){
    const happiness=Math.max(0,Math.min(100,Number(p.happiness)||50)),stress=Math.max(0,Math.min(100,Number(p.stress)||0));
    const moodColor=happiness<40||stress>70?"#ed8e93":happiness>72&&stress<35?"#81ddc7":"#e9bd75";
    ctx.save();ctx.fillStyle=moodColor;ctx.globalAlpha=.15+stress*.0015;ctx.beginPath();ctx.ellipse(point[0],point[1]+5,10+stress*.1,5+stress*.05,0,0,Math.PI*2);ctx.fill();ctx.restore();
   }
   drawAvatar(p,point[0],point[1],now,p.id===state.selected);
  }});
 });
 objects.sort((a,b)=>a.depth-b.depth).forEach(o=>o.draw());
 const vignette=ctx.createRadialGradient(600,340,180,600,350,760);vignette.addColorStop(0,"#c0e8d00a");vignette.addColorStop(1,"#02090c8f");ctx.fillStyle=vignette;ctx.fillRect(0,0,w,h);
 ctx.save();ctx.fillStyle="#dce9de";ctx.globalAlpha=.84;ctx.font="10px 'DM Mono',monospace";ctx.fillText("N",1138,28);ctx.font="16px sans-serif";ctx.fillText("▲",1134,47);ctx.restore();
 const modeLabel=$("mapModeLabel");if(modeLabel)modeLabel.textContent=state.showMood?"MOOD HEAT":"ISOMETRIC CITY · PEOPLE + FRIENDS";
}function renderDistricts(){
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
 const planProgress=Math.max(0,Math.min(100,Number(p.plan_progress)||0));
 const lastDecision=p.last_decision||{};
 const lifePlan='<section class="resident-life-plan"><div class="life-plan-head"><label>LONG-TERM AMBITION</label><span>'+planProgress+'% PROGRESS</span></div><p>'+esc(p.life_goal||"Finding a direction in life.")+'</p><div class="life-plan-track"><i style="width:'+planProgress+'%"></i></div><div class="life-plan-next"><small>NEXT STEP</small><b>'+esc(p.plan_step||"Deciding what to work toward next.")+'</b></div><div class="life-plan-reason"><small>LAST DECISION · '+esc(String(lastDecision.action||"NOT YET").replaceAll("_"," ").toUpperCase())+'</small><span>'+esc(lastDecision.reason||"This resident is still building their personal history.")+'</span></div></section>';
 $("residentDetail").innerHTML='<div class="resident-top"><div class="resident-avatar">'+esc(initials(p.name))+'</div><div><div class="resident-name">'+esc(p.name)+'</div><div class="resident-meta">'+esc(p.age)+' YEARS · '+esc(p.job)+' · '+esc(p.district)+'</div><div class="resident-tags"><span class="tag state">'+esc(stateName(p).toUpperCase())+'</span><span class="tag">HOUSEHOLD '+esc(p.family_id??"—")+'</span></div></div></div><div class="resident-quote"><label>WHAT IS ON THEIR MIND</label>'+esc(p.goal||"Going about their day")+'</div>'+lifePlan+'<div class="needs">'+needs.map(([n,v])=>'<div class="need-row"><span>'+n+'</span><div class="need-track"><i style="width:'+Math.max(0,Math.min(100,Number(v)||0))+'%"></i></div><span class="need-val">'+Math.round(Number(v)||0)+'</span></div>').join("")+'</div><div class="resident-facts"><span>WALLET <b>₹'+Number(p.money||0).toLocaleString("en-IN")+'</b></span><span>CONNECTIONS <b>'+relations+'</b></span><span>MEMORIES <b>'+memories+'</b></span></div><div class="resident-facts"><span>PARTNER <b>'+esc(partner)+'</b></span><span>RELATIONSHIP <b>'+esc(p.marriage_status||"single")+'</b></span><span>CONVERSATIONS <b>'+Number(p.conversation_count||0)+'</b></span></div><div class="resident-facts"><span>OPEN CASE <b>'+(p.case_open?"YES":"NO")+'</b></span><span>CRIMINAL RECORD <b>'+(Array.isArray(p.criminal_record)?p.criminal_record.length:0)+'</b></span></div><div class="resident-actions"><button class="primary" id="followResident">◎ Center on map</button><button id="thinkResident">✧ Think now</button><button id="talkResident">Talk</button></div><div id="residentDeepDive" class="resident-deep-dive"><div class="profile-loading">Loading personal history…</div></div>';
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
 try{await api("/api/agents/"+p.id+"/think",{method:"POST"});delete state.profileCache[p.id];await refresh();await refreshActivity();await loadResidentProfile(p.id);toast(p.name+" made a fresh decision.");}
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
function feedAge(value){
 const date=new Date(value),seconds=Math.max(0,Math.floor((Date.now()-date.getTime())/1000));
 if(Number.isNaN(date.getTime()))return "JUST NOW";
 if(seconds<12)return "JUST NOW";
 if(seconds<60)return seconds+"S AGO";
 if(seconds<3600)return Math.floor(seconds/60)+"M AGO";
 return date.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
}
function feedPresentation(item){
 const category=String(item.category||"SYSTEM").toUpperCase(),status=String(item.status||"INFO").toUpperCase(),name=item.resident_name||"ORBIT";
 let bucket="model",label="SYSTEM",title=name,message=item.message||"",quote=item.detail||"",icon="✧";
 if(category==="DECISION"&&status==="SUCCESS"){bucket="decisions";label="LIFE DECISION";icon="✦";title=name;}
 else if(category==="MODEL"&&status==="REQUEST"){bucket="model";label="THINKING";icon="◌";title=name;message=name+" is thinking through their next move.";quote="";}
 else if(category==="MODEL"&&status==="ERROR"){bucket="model";label="MODEL ISSUE";icon="!";title=name;quote="";}
 else if(category==="CHAT"&&status==="REQUEST"){bucket="social";label="CONVERSATION";icon="↗";title=name;message="A conversation with "+name+" has started.";quote="";}
 else if(category==="CHAT"&&status==="SUCCESS"){bucket="social";label="OBSERVER CHAT";icon="“";title=name;message=name+" replied to the observer.";}
 else if(category==="SOCIAL"&&status==="REQUEST"){bucket="social";label="STARTED TALKING";icon="↗";title=name;quote="";}
 else if(category==="SOCIAL"&&status==="SUCCESS"){bucket="social";label="LIVE CONVERSATION";icon="“";title=name;}
 else if(category==="SOCIAL"&&status==="ERROR"){bucket="social";label="CONVERSATION FAILED";icon="!";title=name;quote="";}
 else if(category==="CHAT"&&status==="ERROR"){bucket="social";label="CONVERSATION ISSUE";icon="!";title=name;quote="";}
 else if(category==="OLLAMA"){bucket="model";label=status==="ONLINE"?"LOCAL MODEL ONLINE":"LOCAL MODEL OFFLINE";icon=status==="ONLINE"?"●":"!";title="ORBIT BRAIN";quote="";}
 else if(category==="CITY"){bucket="system";label="CITY MOMENT";icon="✦";title="ORBIT CITY";quote="";}
 else{bucket="system";label=category==="SYSTEM"?"CITY SYSTEM":"CITY UPDATE";icon="⌁";title="ORBIT CITY";quote="";}
 return {bucket,label,title,message,quote,icon,status,name};
}
function feedMatches(item){
 const p=feedPresentation(item),filter=state.feedFilter;
 if(filter==="all")return true;
 if(filter==="decisions")return p.bucket==="decisions";
 if(filter==="social")return p.bucket==="social"||(p.bucket==="decisions"&&/social|friend|help|argue|reconcil/i.test(p.message));
 return p.bucket==="model"||p.bucket==="system";
}
function renderActivityFeed(preserveScroll=false){
 const root=$("activityFeed");if(!root)return;
 const oldScroll=root.scrollTop,atTop=oldScroll<24,items=state.feedItems.filter(feedMatches);
 root.innerHTML=items.length?items.map(item=>{
  const p=feedPresentation(item),residentId=Number(item.resident_id)||0;
  const avatar=p.bucket==="model"?"✧":p.bucket==="system"?"◉":initials(p.name);
  const kindClass=p.bucket==="decisions"?"decision":p.bucket==="social"?"social":p.status==="ERROR"?"error":p.bucket==="system"?"system":"thinking";
  const detail=p.quote?'<div class="feed-quote">'+esc(p.quote)+'</div>':"";
  const clickable=residentId?' data-resident-id="'+residentId+'"':"";
  return '<article class="activity-entry '+kindClass+'"'+clickable+'><div class="feed-avatar">'+esc(avatar)+'</div><div class="feed-entry-body"><div class="feed-meta"><div class="feed-title">'+esc(p.title)+'</div><time>'+esc(feedAge(item.created_at))+'</time></div><div class="feed-tags"><span class="feed-kind">'+esc(p.label)+'</span>'+(residentId?'<span class="feed-resident-id">CITIZEN #'+String(residentId).padStart(4,"0")+'</span>':"")+'</div><p class="feed-message">'+esc(p.message)+'</p>'+detail+'</div></article>';
 }).join(""):'<div class="feed-empty"><span>✧</span><b>No activity in this view yet</b><small>Resident choices and conversations will appear here automatically.</small></div>';
 if(!preserveScroll||atTop)root.scrollTop=0;else root.scrollTop=oldScroll;
 $("feedStatus").textContent=state.feedLive?"LIVE · "+state.feedItems.length+" RECENT EVENTS":"PAUSED · "+state.feedItems.length+" EVENTS LOADED";
 $("feedLiveLabel").textContent=state.feedLive?"LIVE":"PAUSED";
 $("feedLiveToggle").textContent=state.feedLive?"Ⅱ":"▶";
 $("feedLiveToggle").classList.toggle("paused",!state.feedLive);
 const button=$("feedNewCount");button.hidden=state.feedUnread===0;button.textContent=state.feedUnread?state.feedUnread+" NEW · JUMP TO LATEST ↓":"";
}
async function refreshActivity(){
 if(!state.feedLive)return;
 try{
  const data=await api("/api/logs?limit=60"),incoming=data.items||[],feed=$("activityFeed"),wasAtTop=!feed||feed.scrollTop<24;
  const latestStamp=incoming.length?Date.parse(incoming[0].created_at)||0:0;
  if(state.feedHeadStamp&&latestStamp>state.feedHeadStamp&&!wasAtTop)state.feedUnread+=incoming.filter(x=>(Date.parse(x.created_at)||0)>state.feedHeadStamp).length;
  else if(wasAtTop)state.feedUnread=0;
  state.feedHeadStamp=Math.max(state.feedHeadStamp,latestStamp);state.feedItems=incoming;renderActivityFeed(true);
  $("feedSubtitle").textContent=(data.model||"LOCAL MODEL")+" · DECISIONS, CONVERSATIONS & CITY MOMENTS";
 }catch(error){$("feedStatus").textContent="FEED DISCONNECTED";$("feedSubtitle").textContent="Unable to reach the activity stream";}
}
function chooseFeedFilter(filter){
 state.feedFilter=filter;document.querySelectorAll("[data-feed-filter]").forEach(button=>button.classList.toggle("active",button.dataset.feedFilter===filter));renderActivityFeed(true);
}
async function refresh(){try{const world=await api("/api/state");renderWorld(world);$("connectionStatus").textContent="SERVER CONNECTED · SYNCED";}catch(e){$("connectionStatus").textContent="SERVER NOT REACHABLE";$("aiStatusTitle").textContent="World server unavailable";$("aiStatusSub").textContent="Start the backend to load the city";}}
async function control(payload){try{await api("/api/control",{method:"POST",body:JSON.stringify(payload)});await refresh();}catch(e){toast(e.message);}}
function openChat(p){state.chatResident=p.id;$("chatTitle").textContent="Conversation with "+p.name;$("chatLog").innerHTML='<div class="chat-system">Speak to '+esc(p.name)+' directly. Their response is shaped by their personality and memories; they can disagree with your suggestions.</div>';$("chatInput").value="";$("chatModal").hidden=false;$("chatInput").focus();}
async function sendChat(event){event.preventDefault();const input=$("chatInput"),message=input.value.trim();if(!message||!state.chatResident)return;const send=$("sendChat");send.disabled=true;const log=$("chatLog");log.insertAdjacentHTML("beforeend",'<div class="chat-message user">'+esc(message)+'</div>');input.value="";log.scrollTop=log.scrollHeight;const wait=document.createElement("div");wait.className="chat-message resident";wait.textContent="Thinking…";log.appendChild(wait);try{const result=await api("/api/residents/"+state.chatResident+"/interact",{method:"POST",body:JSON.stringify({message})});wait.textContent=result.reply||"I am not sure what to say.";log.scrollTop=log.scrollHeight;delete state.profileCache[state.chatResident];await refresh();await refreshActivity();await loadResidentProfile(state.chatResident);}catch(e){wait.textContent=e.message;toast(e.message);}finally{send.disabled=false;input.focus();}}
$("pauseBtn").onclick=()=>control({running:state.world?!state.world.running:true});
document.querySelectorAll("[data-speed]").forEach(b=>b.onclick=()=>{state.speed=Number(b.dataset.speed);document.querySelectorAll("[data-speed]").forEach(x=>x.classList.toggle("active",x===b));control({speed:state.speed});});
$("citizenSearch").addEventListener("input",renderDirectory);$("citizenFilter").addEventListener("change",renderDirectory);
$("feedFilters").addEventListener("click",event=>{const button=event.target.closest("[data-feed-filter]");if(button)chooseFeedFilter(button.dataset.feedFilter);});
$("feedLiveToggle").addEventListener("click",()=>{state.feedLive=!state.feedLive;renderActivityFeed(true);if(state.feedLive)refreshActivity();});
$("feedNewCount").addEventListener("click",()=>{state.feedUnread=0;$("activityFeed").scrollTo({top:0,behavior:"smooth"});renderActivityFeed(true);});
$("activityFeed").addEventListener("scroll",()=>{if($("activityFeed").scrollTop<24&&state.feedUnread){state.feedUnread=0;renderActivityFeed(true);}});
$("activityFeed").addEventListener("click",event=>{const row=event.target.closest("[data-resident-id]");if(!row||!state.world)return;const id=Number(row.dataset.residentId),person=state.world.residents.find(x=>x.id===id);if(!person)return;state.selected=id;state.followId=id;renderResident();renderDirectory();renderMap();toast("Following "+person.name);});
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
$("eventsNav").onclick=()=>{$("activityPanel").scrollIntoView({behavior:"smooth",block:"center"});};
$("settingsBtn").onclick=()=>toast("Local simulation · Ollama · saved to SQLite");
canvas.addEventListener("click",e=>{
 if(!state.world)return;const rect=canvas.getBoundingClientRect();const px=(e.clientX-rect.left)*1200/rect.width,py=(e.clientY-rect.top)*760/rect.height;
 let nearest=24,match=null;
 for(const p of state.world.residents){const visual=state.visualPositions[String(p.id)]||{x:(p.position||[0,0])[0],y:(p.position||[0,0])[1]},projected=projectPoint(visual.x,visual.y),d=Math.hypot(projected[0]-px,projected[1]-py);if(d<nearest){nearest=d;match=p;}}
 if(match){state.selected=match.id;state.followId=match.id;renderResident();renderDirectory();renderMap();}
});
$("chatModal").hidden=true;
refresh();refreshActivity();
function animate(now){if(now-state.lastFrameTime>33){renderMap();state.lastFrameTime=now;}state.animationFrame=requestAnimationFrame(animate);}
state.animationFrame=requestAnimationFrame(animate);
state.poll=setInterval(refresh,1400);
state.feedTimer=setInterval(()=>{if(state.feedLive)refreshActivity();},2200);
})();