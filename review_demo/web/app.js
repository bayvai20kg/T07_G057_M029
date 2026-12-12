"use strict";
const $ = id => document.getElementById(id);
const routes = {review:"Cần review", gt_check:"Đối chiếu GT", spot:"Lấy mẫu không GT", auto:"Tự chấp nhận"};
const flags = {low_confidence:"Confidence thấp",abnormal_size:"Box nhỏ bất thường",spatial_overlap:"Box chồng lấn",rare_class:"Lớp hiếm",false_negative_risk:"Nguy cơ sót vật thể",high_risk_density:"Mật độ dự đoán"};
const errorNames = {wrong_cls:"Sai lớp",loc_err:"Lệch vị trí",fp_err:"Box thừa",fn_err:"Sót vật thể"};
const num = (n,k=0) => n.toLocaleString("vi-VN",{minimumFractionDigits:k,maximumFractionDigits:k});
const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e};
let config, batch, rows=[], current, labels=[], layer="edit", picked=-1, drawing=false, drag, dirty=false, stats=false;
let elapsed=0, started=0, busy=false, cvatSnapshot=null, cvatLoading=false;
let gtCrossSnapshot=null, gtCrossLoading=false;
let timingSnapshot=null, timingLoading=false;
let cvatReviewers=null;
const selectedReviewers=new Set();
let operations={added:0,updated:0,deleted:0};
function pause(){if(started){elapsed+=performance.now()-started;started=0}}
function resume(){if(current && !batch?.cvat && !batch?.gt_cross && !batch?.timing && !stats && !document.hidden && !document.querySelector("dialog[open]") && !started)started=performance.now()}
document.addEventListener("visibilitychange",()=>document.hidden?pause():resume());
function clean(){return !dirty || confirm("Bỏ các thay đổi chưa lưu trên ảnh này?")}
window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue=""}});
async function api(url,opt){const res=await fetch(url,opt);if(!res.ok){let msg=res.statusText;try{msg=(await res.json()).detail||msg}catch{}throw Error(msg)}return res.json()}
function notify(msg){$("notice").textContent=msg;$("notice").hidden=!msg}
function original(r){return r.preds.filter(p=>p.conf>=.25).map(p=>({cls:p.cls,box:[...p.box]}))}
async function init(id){
 config=await api("/api/batches");
 $("batches").replaceChildren(...config.batches.map(b=>new Option(b.name,b.id)));
 $("classPicker").replaceChildren(...config.classes.map((c,i)=>new Option(c,i)));
 const previousId=id??localStorage.getItem("m29-batch");
 const choice=config.batches.find(b=>b.id===previousId)||config.batches.findLast(b=>b.cvat)||
   config.batches.findLast(b=>b.source==="sample")||config.batches.at(-1);
 if(choice)await openBatch(choice.id);
 else showPage();

}
async function openBatch(id){
 const data=await api("/api/batches/"+id+"/tasks");
 batch=config.batches.find(b=>b.id===id);rows=data;cvatSnapshot=null;gtCrossSnapshot=null;timingSnapshot=null;$("batches").value=id;
 for(const kind of ["cvat","timing"])$(kind+"SyncFeedback")?.replaceChildren();
 if(batch.practice)cvatSnapshot=await api("/api/batches/"+id+"/cvat");
 localStorage.setItem("m29-batch",id);
 $("routeFilter").value="all";
 select(rows.find(r=>["review","gt_check","spot"].includes(r.route)&&original(r).length<=18)||rows[0]);showPage();
 renderStats();if(batch.cvat)refreshCvat();if(batch.gt_cross)refreshGtCross();if(batch.timing)refreshTiming()
}
function select(r){pause();current=r;picked=-1;drag=null;elapsed=0;dirty=false;drawing=false;layer="edit";
 operations={added:0,updated:0,deleted:0};
 $("reviewer").readOnly=Boolean(batch.practice);
 $("reviewer").value=batch.practice?(r.assigned_member||""):localStorage.getItem("m29-reviewer")||"";
 labels=structuredClone(r.labels??original(r));render();resume()}
function renderList(){
 const filter=$("routeFilter").value, visible=rows.filter(r=>filter==="all"||(filter==="done"?r.labels!==null:r.route===filter));
 $("queueCount").textContent=visible.length;
 const fragment=document.createDocumentFragment();
 visible.forEach(r=>{const b=node("button",null,"row"+(r.id===current.id?" sel":"")),img=new Image();img.loading="lazy";img.src="/api/images/"+r.id;img.alt="";const t=node("span");t.append(node("b",r.name),node("small",(r.labels!==null?"✓ Đã duyệt":routes[r.route])+" · "+num(r.risk,2)));b.append(img,t);b.onclick=()=>{if(!busy && r.id!==current.id && clean())select(r)};fragment.append(b)});
 if(!visible.length)fragment.append(node("p","Chưa có ảnh trong bộ lọc này.","hint"));
 $("list").replaceChildren(fragment)
}
function render(){
 const r=current;renderList();$("localTools").hidden=!canEdit();$("localSave").hidden=!canEdit();renderCvatImage();$("imageName").textContent=r.name;$("routeBadge").textContent=routes[r.route];$("routeBadge").className="pill "+r.route;
 $("score").textContent=num(r.risk,2);$("bar").style.width=Math.min(100,r.risk/(2*config.tau)*100)+"%";$("threshold").textContent="Ngưỡng review "+num(config.tau,4);
 const realFlags=r.flags.filter(f=>f!=="high_risk_density");$("flagCount").textContent=realFlags.length+"/5";
 $("flags").replaceChildren(...realFlags.map(f=>{let row=node("div",null,"flag");row.append(node("i",null,"dot"),node("span",flags[f]||f));return row}));
 if(!realFlags.length)$("flags").append(node("p","Không có cờ nào bật.","hint"));
 $("errors").replaceChildren();
 if(r.errors){for(const [key,title] of Object.entries(errorNames)){let row=node("div",null,"errLine");row.append(node("span",title),node("b",r.errors[key]));$("errors").append(row)}}
 else $("errors").append(node("p","Ảnh này chưa có GT để đối chiếu.","hint"));
 document.querySelector('[data-layer="gt"]').disabled=r.gt===null;
 renderCanvas()
}
const ns="http://www.w3.org/2000/svg";
function canEdit(){return !batch.cvat&&!batch.gt_cross&&!batch.timing&&(!batch.practice||Boolean(current.assigned_member))}
function svg(tag,attrs){const el=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);return el}
function renderCanvas(){
 const r=current,c=$("canvas");c.setAttribute("viewBox","0 0 "+r.w+" "+r.h);c.style.aspectRatio=r.w+"/"+r.h;
 c.replaceChildren(svg("image",{href:"/api/images/"+r.id,width:r.w,height:r.h}));
 const boxes=layer==="edit"?labels:layer==="gt"?r.gt:r.preds.filter(p=>p.conf>=.25);
 boxes.forEach((b,i)=>{const [x,y,X,Y]=b.box,active=layer==="edit"&&i===picked;
 const color=active?"#ffda66":layer==="gt"?"#7ad9ff":"#a2f0a0";
 const rect=svg("rect",{x,y,width:X-x,height:Y-y,stroke:color,fill:active?"#ffe88924":"transparent","stroke-width":active?3:1.7,"vector-effect":"non-scaling-stroke","data-i":i});c.append(rect);
 if(active || (layer!=="edit"&&boxes.length<=18)){const txt=svg("text",{x:x+2,y:y>18?y-5:y+15,fill:color,stroke:"#12211e","stroke-width":3,"paint-order":"stroke","font-size":20,"font-weight":650,"pointer-events":"none"});txt.textContent=config.classes[b.cls]+(b.conf!=null?" "+num(b.conf,2):"");c.append(txt)}
 if(active) c.append(svg("rect",{x:X-8,y:Y-8,width:16,height:16,fill:color,stroke:"#173126","data-handle":"1","data-i":i}));
 });
 document.querySelectorAll("[data-layer]").forEach(b=>b.classList.toggle("active",b.dataset.layer===layer));
 const edit=layer==="edit"&&canEdit();$("addBox").disabled=!edit;$("removeBox").disabled=!edit||picked<0;
 $("classPicker").disabled=!edit||(!drawing&&picked<0);if(picked>=0&&edit)$("classPicker").value=labels[picked].cls;
 $("addBox").textContent=drawing?"Hủy vẽ":"＋ Vẽ box";$("save").disabled=!edit||busy;
 $("hint").textContent=(batch.cvat||batch.timing) && layer==="edit"? (r.labels===null?"Chưa nhận nhãn đã duyệt. Đang hiển thị prelabel.":"Nhãn đã duyệt từ CVAT.") : drawing?"Chọn lớp rồi kéo trên ảnh để vẽ box.":edit?(labels.length+" box · Chọn box để đổi lớp, kéo để di chuyển, kéo góc vàng để chỉnh kích thước." ):layer==="raw"?"Prelabel gốc · Hiển thị các box có confidence ≥ 0,25.":"GT gốc của ảnh · Dùng để đối chiếu.";
}
function point(e){const p=new DOMPoint(e.clientX,e.clientY).matrixTransform($("canvas").getScreenCTM().inverse());return [Math.max(0,Math.min(current.w,p.x)),Math.max(0,Math.min(current.h,p.y))]}
$("canvas").onpointerdown=e=>{
 if(layer!=="edit"||busy||!canEdit())return;const [x,y]=point(e);const idx=e.target.dataset.i,before=structuredClone(labels);
 if(drawing){labels.push({cls:Number($("classPicker").value),box:[x,y,x,y]});picked=labels.length-1;drag={type:"draw",x,y,before}}
 else if(idx!==undefined){picked=Number(idx);drag={type:e.target.dataset.handle?"resize":"move",x,y,box:[...labels[picked].box],before}}
 else{picked=-1;renderCanvas();return}
 $("canvas").setPointerCapture(e.pointerId);renderCanvas()
};
$("canvas").onpointermove=e=>{
 if(!drag)return;const [x,y]=point(e);let box;
 if(drag.type==="draw")box=[Math.min(x,drag.x),Math.min(y,drag.y),Math.max(x,drag.x),Math.max(y,drag.y)];
 else{let [a,b,A,B]=drag.box;if(drag.type==="resize")box=[a,b,Math.max(a+0.01,x),Math.max(b+0.01,y)];
 else{let dx=Math.max(-a,Math.min(current.w-A,x-drag.x)),dy=Math.max(-b,Math.min(current.h-B,y-drag.y));box=[a+dx,b+dy,A+dx,B+dy]}}
 labels[picked].box=box;renderCanvas()
};
$("canvas").onpointerup=()=>{if(!drag)return;let [a,b,A,B]=labels[picked].box;
 if(drag.type==="draw"&&(A-a<2||B-b<2)){labels=drag.before;picked=-1}
 else if(JSON.stringify(labels)!==JSON.stringify(drag.before)){
   operations[drag.type==="draw"?"added":"updated"]++;dirty=true;
 }
 drawing=false;drag=null;renderCanvas()};
$("canvas").onpointercancel=()=>{if(drag){labels=drag.before;drag=null;picked=-1;drawing=false;renderCanvas()}};
$("addBox").onclick=()=>{drawing=!drawing;picked=-1;renderCanvas()};
$("removeBox").onclick=()=>{if(picked>=0){labels.splice(picked,1);operations.deleted++;dirty=true;picked=-1;renderCanvas()}};
$("classPicker").onchange=()=>{const cls=Number($("classPicker").value);if(picked>=0&&labels[picked].cls!==cls){labels[picked].cls=cls;operations.updated++;dirty=true;renderCanvas()}};
document.querySelectorAll("[data-layer]").forEach(b=>b.onclick=()=>{layer=b.dataset.layer;picked=-1;drawing=false;renderCanvas()});
$("reviewer").value=localStorage.getItem("m29-reviewer")||"";
$("save").onclick=async()=>{
 const reviewer=$("reviewer").value.trim();if(!reviewer){notify("Nhập tên người chấm trước khi lưu.");$("reviewer").focus();return}
 if(busy || drag)return;busy=true;pause();const r=current;renderCanvas();
 try{
 await api("/api/tasks/"+r.id,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({labels,reviewer,seconds:Math.round(elapsed/1000),revision:r.revision,operations})});
 if(batch.practice)cvatSnapshot=await api("/api/batches/"+batch.id+"/cvat");
 else localStorage.setItem("m29-reviewer",reviewer);
 rows=await api("/api/batches/"+batch.id+"/tasks");select(rows.find(row=>row.id===r.id));notify("Đã lưu kết quả cho "+r.name);renderStats()
 }catch(e){notify(e.message)}finally{busy=false;renderCanvas();resume()}
};
function renderStats(){
 if(!batch)return;
 const done=rows.filter(r=>r.labels!==null);
 const metrics=[
   ["Ảnh trong lô",rows.length],
   ["Rủi ro cao",rows.filter(r=>r.route==="review").length],
   ["Đối chiếu GT",rows.filter(r=>r.route==="gt_check").length],
   ["Lấy mẫu không GT",rows.filter(r=>r.route==="spot").length],
   ["Đã duyệt",done.length]
 ];
 $("candidates").hidden=!["production","sample"].includes(batch.source);
 $("candidates").textContent=batch.source==="sample"?"ZIP fine-tune mẫu":"Ứng viên fine-tune";
 const assigned=Boolean(batch.cvat||batch.practice);
 $("cvatPanel").hidden=!assigned;
 $("cvatHeading").textContent=batch.practice?"Tiến độ chia thử":"Tiến độ CVAT";
 $("cvatSync").hidden=!batch.cvat;
 const separateReport=Boolean(batch.gt_cross||batch.timing);
 $("localLog").hidden=assigned||separateReport;
 $("people").hidden=assigned||separateReport;
 $("gtCrossPanel").hidden=!batch.gt_cross;
 $("timingPanel").hidden=!batch.timing;
 $("metrics").hidden=separateReport;
 for(const kind of ["csv","json","reviewed"])$(kind).hidden=Boolean(batch.gt_cross);
 $("timing").hidden=false;
 if(separateReport){
   $("candidates").hidden=true;
   if(batch.timing)renderTiming();else renderGtCross();
   return;
 }
 $("metrics").replaceChildren(...metrics.map(([t,v])=>{const d=node("div",t,"metric");d.append(node("b",v));return d}));
 if(assigned){renderCvatDashboard();return}
 const events=rows.flatMap(r=>(r.history||[]).map(h=>({...h,name:r.name,route:r.route}))).sort((a,b)=>b.saved.localeCompare(a.saved));
 const people=new Map();
 for(const e of events){
   const summary=people.get(e.reviewer)||{seconds:0,reviews:0};
   summary.seconds+=e.seconds;summary.reviews++;people.set(e.reviewer,summary);
 }
 $("people").replaceChildren(...Array.from(people,([name,s])=>node("span",name+" · "+s.reviews+" lượt · "+num(s.seconds)+" giây","pill")));
 if(done.length){
   const last=r=>r.history.at(-1).counts;
   const observed=done.reduce((sum,r)=>sum+last(r).total,0);
   const spots=done.filter(r=>r.route==="spot");
   const spotErrors=spots.reduce((sum,r)=>sum+last(r).total,0);
   $("people").append(node("p","So với nhãn người chấm mới nhất: "+observed+" lỗi trên "+done.length+" ảnh đã duyệt. Spot-check: "+spotErrors+" lỗi trên "+spots.length+" ảnh.","hint"));
 }
 $("logRows").replaceChildren(...events.map(e=>{const tr=node("tr");[e.name,e.reviewer,routes[e.route],num(e.seconds)+" giây",e.changed?"Có chỉnh sửa":"Xác nhận prelabel"].forEach(v=>tr.append(node("td",v)));return tr}));
 if(!events.length){const tr=node("tr"),td=node("td","Chưa có lượt review đã lưu.");td.colSpan=5;tr.append(td);$("logRows").append(tr)}
 $("candidates").hidden=batch.source!=="production";
}
function showPage(){$("empty").hidden=Boolean(batch);$("studio").hidden=stats||!batch;$("stats").hidden=!stats||!batch;renderDispatch();}
function switchPage(on){if(busy)return;stats=on;showPage();$("title").textContent=on?"Thống kê review":"Kiểm duyệt ảnh";$("workspace").classList.toggle("active",!on);$("dashboard").classList.toggle("active",on);if(on){pause();renderStats()}else resume()}
$("dashboard").onclick=()=>switchPage(true);$("workspace").onclick=()=>switchPage(false);
$("routeFilter").onchange=renderList;$("batches").onchange=async()=>{if(busy||!clean()){$("batches").value=batch.id;return}try{await openBatch($("batches").value);notify("")}catch(e){notify(e.message)}};
$("deleteBatch").onclick=async()=>{
 if(busy||!batch||$("batches").value!==batch.id)return;
 const {id,name}=batch;
 if(!confirm(`Xóa lô “${name}” cùng ảnh, nhãn và lịch sử trong mini web? Thao tác này không thể hoàn tác.`))return;
 busy=true;
 pause();
 renderDispatch();
 $("deleteBatch").textContent="Đang xóa…";
 notify(`Đang xóa lô “${name}”…`);
 try{
   await api("/api/batches/"+encodeURIComponent(id),{method:"DELETE"});
   batch=null;
   current=null;
   rows=[];
   dirty=false;
   drag=null;
   localStorage.removeItem("m29-batch");
   showPage();
   await init();
   notify(`Đã xóa lô “${name}”.`);
 }catch(e){
   notify(e.message);
 }finally{
   busy=false;
   $("deleteBatch").textContent="Xóa lô";
   renderDispatch();
   resume();
 }
};
for(const kind of ["csv","timing","json","reviewed","candidates"])$(kind).onclick=async()=>{try{
 $(kind).disabled=true;if(kind==="candidates")notify("Đang đối chiếu ảnh đã duyệt với các tập giữ riêng…");
 const r=await fetch("/api/batches/"+batch.id+"/export/"+kind);if(!r.ok)throw Error((await r.json()).detail);
 const url=URL.createObjectURL(await r.blob()),a=node("a");a.href=url;a.download=r.headers.get("Content-Disposition")?.match(/filename=([^;]+)/)?.[1]||"review-export";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);notify("Đã xuất tệp.")
 }catch(e){notify(e.message)}finally{$(kind).disabled=false}};
$("openImport").onclick=()=>{if(busy||!clean())return;pause();$("dialog").showModal()};$("closeDialog").onclick=()=>{if(!$("submitImport").disabled)$("dialog").close()};
$("dialog").oncancel=e=>{if($("submitImport").disabled)e.preventDefault()};$("dialog").onclose=resume;
function data64(file){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(",")[1]);reader.onerror=()=>reject(Error("Không đọc được ảnh"));reader.readAsDataURL(file)})}
$("importForm").onsubmit=async e=>{e.preventDefault();const btn=$("submitImport");btn.disabled=true;
 try{const fs=[...$("files").files];const maxImages=config.max_batch_images??100;
 if(fs.length>maxImages||fs.reduce((s,f)=>s+f.size,0)>100e6)throw Error("Chọn tối đa "+maxImages+" ảnh và 100 MB mỗi lô");
 const mf=$("manifest").files[0];const data=mf?JSON.parse(await mf.text()):[];
 if(!Array.isArray(data))throw Error("Manifest phải là danh sách các bản ghi theo ảnh");
 const map=new Map(data.map(r=>[r.name,r]));if(map.size!==data.length||data.some(r=>!fs.some(f=>f.name===r.name)))throw Error("Có tên ảnh trùng hoặc không khớp trong manifest");
 $("importStatus").textContent="Đang tạo prelabel và tính điểm rủi ro…";
 const items=[];for(const f of fs)items.push({...map.get(f.name),name:f.name,data:await data64(f)});
 const res=await api("/api/batches",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:$("batchName").value,source:$("source").value,rate:+$("rate").value,items})});
 await init(res.id);switchPage(false);$("dialog").close();$("importForm").reset();$("importStatus").textContent="";notify("Đã tạo lô. Dùng nút Giao job trên CVAT để chia hàng đợi.")
 }catch(err){$("importStatus").textContent=err.message}finally{btn.disabled=false}};
const stateNames={new:"Chưa bắt đầu", "in progress":"Đang làm", rejected:"Cần làm lại", completed:"Hoàn tất"};
const stageNames={annotation:"Gán nhãn", validation:"Kiểm tra", acceptance:"Nghiệm thu"};
function cvatLink(url, text){
 const a=node("a",text,"cvat-link");
 a.href=url;a.target="_blank";a.rel="noopener noreferrer";
 return a;
}
function renderCvatImage(){
 const target=$("cvatImage");
 target.hidden=!(batch?.cvat||batch?.practice);
 if(target.hidden||!current)return;
 const job=cvatSnapshot?.jobs.find(j=>j.task===current.id);
 target.replaceChildren(batch.practice
   ?node("span",job?"Job mẫu "+job.job_id+" · "+job.member : "Ảnh ngoài hàng đợi review.")
   :job?.url
   ?cvatLink(job.url,"Mở job CVAT · "+(job.assignee||job.member))
   :node("span",job?"Đang chờ giao trên CVAT.":"Ảnh ở nhánh tự động."));
}
function renderCvatDashboard(){
 $("cvatTimingReport").href="/api/batches/"+batch.id+"/export/timing";
 const snapshot=cvatSnapshot;
 if(!snapshot){
   $("cvatStatus").textContent="Đang tải tiến độ…";
   $("cvatMembers").replaceChildren();
   $("cvatRows").replaceChildren();
   return;
 }
 const errors=snapshot.groups.map(g=>g.events_error).filter(Boolean);
 const received=snapshot.jobs.filter(job=>job.returned).length;
 const workingTime=snapshot.jobs.some(job=>Object.values(job.activity).some(a=>a.milliseconds!=null));
 $("cvatWorkColumn").textContent=snapshot.task_mode?"Job / số ảnh":"Ảnh / Job";
 for(const head of $("cvatPanel").querySelectorAll("[data-analytics]"))head.hidden=snapshot.lite;
 $("cvatStatus").textContent=snapshot.practice
   ?"Lô mô phỏng. Chọn một ảnh trong bảng để thao tác bằng vai người được giao."
   :snapshot.error||(!snapshot.jobs.length?"Lô này không có ảnh cần giao.":[
   snapshot.synced ? "Lần đồng bộ: "+new Date(snapshot.synced).toLocaleString("vi-VN") : "Đang chuẩn bị job.",
   `Đã nhận nhãn ${received}/${snapshot.jobs.length} ảnh.`,
   snapshot.lite ? "Thời lượng và số thao tác cần CVAT Analytics."
     : errors[0]||(snapshot.groups.some(g=>g.events_pending)?"Đang chờ CVAT trả dữ liệu Analytics.":received && !workingTime
       ? "Analytics chưa có thời gian thao tác. Số box tính theo sự kiện CVAT, có thể gồm box nạp sẵn."
       : "Thời gian và số box lấy từ sự kiện CVAT.")
 ].join(" "));
 const people=new Map(snapshot.groups.map(g=>[g.member,{assigned:0,done:0,working:0,ms:null,edits:0,logged:false}]));
 const person=name=>{
   if(!people.has(name))people.set(name,{assigned:0,done:0,working:0,ms:null,edits:0,logged:false});
   return people.get(name);
 };
 const entries=[];
 const work=snapshot.task_mode?snapshot.groups.map(group=>{
   const images=snapshot.jobs.filter(job=>job.member===group.member);
   const first=images[0];
   return {...first,
     name:(first.job_id?"Job #"+first.job_id:"Chờ tạo job")+" · "+images.length+" ảnh",
     imageCount:images.length,
     returnedCount:images.filter(job=>job.returned).length,
     activity:images.find(job=>Object.keys(job.activity).length)?.activity||{}};
 }):snapshot.jobs;
 for(const job of work){
   const assignee=job.assignee||(job.updated?null:job.member);
   if(assignee){
     const assigned=person(assignee);
     assigned.assigned+=job.imageCount??1;
     assigned.done+=job.returnedCount??(job.returned?1:0);
     assigned.working+=job.state==="in progress"?1:0;
   }
   const actors=snapshot.lite?[]:Object.entries(job.activity);
   for(const [name,a] of actors){
     const p=person(name);
     if(a.milliseconds!==null)p.ms=(p.ms||0)+a.milliseconds;
     p.edits+=a.added+a.updated+a.deleted;p.logged=true;
   }
   for(const [actor,a] of actors.length?actors:[["",null]]){
     const tr=node("tr"), image=node("td");
     if(snapshot.practice){
       const button=node("button",job.name,"cvat-link job-button");
       button.onclick=()=>{if(clean()){select(rows.find(r=>r.id===job.task));switchPage(false)}};
       image.append(button);
     }else image.append(job.url?cvatLink(job.url,job.name):node("span",job.name));
     tr.append(image);
     const state=stateNames[job.state]||(job.job_id?"Chờ đồng bộ":"Chờ giao");
     const updated=job.updated?new Date(job.updated).toLocaleString("vi-VN"):"—";
     const values=[assignee||"Chưa gán",[stageNames[job.stage],state].filter(Boolean).join(" · "),updated];
     if(!snapshot.lite)values.push(actor||"—",
       a?.milliseconds!=null?num(a.milliseconds/1000,1)+" giây":"—",
       a?[a.added,a.updated,a.deleted].join(" / "):"—");
     values.forEach(v=>tr.append(node("td",v)));
     entries.push(tr);
   }
 }
 $("cvatRows").replaceChildren(...entries);
 $("cvatMembers").replaceChildren(...Array.from(people,([name,p])=>{
   const card=node("article",null,"member-card");
   const progress=node("progress");progress.max=Math.max(1,p.assigned);progress.value=p.done;
   progress.setAttribute("aria-label","Tiến độ "+name);
   card.append(node("b",name));
   if(p.assigned)card.append(node("span",p.done+"/"+p.assigned+" ảnh đã nhận nhãn"),progress);
   card.append(snapshot.lite?node("small",p.working+" job đang làm"):
     node("small",(p.ms==null?"Chưa có thời gian":num(p.ms/1000,1)+" giây")+" · "+(p.logged?p.edits+" box thao tác":"Chưa có thao tác")));
   return card;
 }));
}
async function refreshCvat(){
 if(!batch?.cvat||cvatLoading)return;
 const id=batch.id;
 cvatLoading=true;
 try{
   const snapshot=await api("/api/batches/"+id+"/cvat");
   if(batch?.id!==id)return;
   const updated=JSON.stringify(snapshot)!==JSON.stringify(cvatSnapshot);
   if(!updated)return;
   const refreshed=await api("/api/batches/"+id+"/tasks");
   if(batch?.id!==id)return;
   cvatSnapshot=snapshot;rows=refreshed;
   current=rows.find(r=>r.id===current.id)||rows[0];
   labels=structuredClone(current.labels??original(current));
   render();renderStats();
 }catch(e){if(batch?.id===id)$("cvatStatus").textContent=e.message}
 finally{cvatLoading=false}
}
const post=(url,body={})=>api(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
async function syncWithFeedback(kind, refresh, describe){
 const id=batch.id, button=$(kind+"Sync");
 if(!button||button.disabled)return;
 let feedback=$(kind+"SyncFeedback");
 if(!feedback){
   feedback=node("p",null,"hint");
   feedback.id=kind+"SyncFeedback";
   feedback.setAttribute("role","status");
   const summary=$(kind==="timing"?"timingSummary":"cvatStatus");
   (summary||button).after(feedback);
 }
 button.disabled=true;
 feedback.textContent="Đang đồng bộ với CVAT…";
 try{
   const result=await post("/api/batches/"+id+"/"+kind+"/sync?wait=true");
   if(batch?.id!==id)return;
   feedback.textContent=result.queued?"Đã gửi yêu cầu đồng bộ.":describe(result);
   await refresh();
 }catch(e){if(batch?.id===id)feedback.textContent=e.message}
 finally{button.disabled=false}
}
$("cvatSync").onclick=()=>syncWithFeedback("cvat",refreshCvat,result=>
 result.error|| (result.synced?"Đã đồng bộ tiến độ CVAT.":"Đang chờ CVAT tạo job."));
function renderGtCross(){
 $("gtCrossReport").href="/api/batches/"+batch.id+"/gt-cross/export";
 $("gtCrossTimingReport").href="/api/batches/"+batch.id+"/export/timing";
 const snapshot=gtCrossSnapshot;
 $("gtAdjudicate").hidden=!snapshot||Boolean(snapshot.adjudicator)||!snapshot.counts.disagree;
 $("gtAdjudicate").disabled=busy||Boolean(snapshot?.counts.pending);
 if(!snapshot){
   $("gtCrossSummary").textContent="Đang tải kết quả A/B…";
   $("gtCrossReviewers").replaceChildren();
   $("gtCrossRows").replaceChildren();
   return;
 }
 const {agree,disagree,pending}=snapshot.counts;
 $("gtCrossSummary").textContent=agree+" ảnh đồng thuận · "+disagree+" ảnh cần phân xử · "+pending+
   " ảnh chờ đủ hai lượt. Ngưỡng IoU "+num(snapshot.iou,2)+".";
 const participants=[...snapshot.reviewers];
 if(snapshot.adjudicator)participants.push(snapshot.adjudicator);
 $("gtCrossReviewers").replaceChildren(...participants.map(r=>{
   const card=node("article",null,"member-card");
   const title=(r.side==="C"?"Phân xử":"Lượt "+r.side)+" · "+r.reviewer;
   card.append(r.job_url?cvatLink(r.job_url,title):node("b",title),
     node("span",r.returned+"/"+r.images+" ảnh đã nhận nhãn"),
     node("small",r.error||stateNames[r.state]||"Chờ giao"));
   return card;
 }));
 const states={pending:"Chờ đủ A và B",agree:"Đồng thuận",disagree:"Cần phân xử"};
 const adjudicationStates={pending:"Đã giao phân xử",completed:"Đã phân xử",review_changed:"A/B đã đổi sau khi giao"};
 $("gtCrossRows").replaceChildren(...snapshot.images.map(image=>{
   const tr=node("tr");
   [image.name,image.boxes_a??"—",image.boxes_b??"—",states[image.status],adjudicationStates[image.adjudication]||"—"]
     .forEach(value=>tr.append(node("td",value)));
   return tr;
 }));
}
async function refreshGtCross(force=false){
 if(!batch?.gt_cross||gtCrossLoading)return;
 const id=batch.id;
 const endpoint="/api/batches/"+id+"/gt-cross";
 gtCrossLoading=true;
 try{
   if(force)await post(endpoint+"/sync");
   const snapshot=await api(endpoint);
   if(batch?.id!==id)return;
   gtCrossSnapshot=snapshot;
   renderGtCross();
 }catch(e){if(batch?.id===id)$("gtCrossSummary").textContent=e.message}
 finally{gtCrossLoading=false}
}
$("gtCrossSync").onclick=()=>refreshGtCross(true);
function renderTiming(){
 $("timingReport").href="/api/batches/"+batch.id+"/timing/export";
 if(!timingSnapshot){
   $("timingSummary").textContent="Đang tải các job đo thời gian…";
   $("timingTotals").replaceChildren();$("timingRows").replaceChildren();
   return;
 }
 const total=timingSnapshot.totals.manual;
 const sessions=timingSnapshot.sessions.filter(s=>s.method==="manual");
 const missing=sessions.filter(s=>s.completed===s.images&&s.seconds==null&&!s.error);
 $("timingSummary").textContent=missing.some(s=>s.events_pending)
   ?"Đang chờ CVAT trả thời gian cho job đã hoàn tất."
   :missing.length?"CVAT chưa có dữ liệu thời gian cho một số job đã hoàn tất."
   :"Thời gian và số thao tác lấy từ CVAT Analytics sau khi job hoàn tất.";
 const card=node("article",null,"member-card");
 card.append(node("b",total.completed+"/"+total.images+" ảnh hoàn tất"),
   node("small",total.seconds_per_image==null?"Chờ số liệu":num(total.seconds_per_image,2)+" giây / ảnh"));
 $("timingTotals").replaceChildren(card);
 $("timingRows").replaceChildren(...sessions.map(s=>{
   const tr=node("tr"), work=node("td");
   work.append(s.job_url?cvatLink(s.job_url,"Mở job"):node("span","Chờ giao"));
   if(s.error)work.append(node("p",s.error,"err"));
   tr.append(work);
   const edits=s.operations;
   [s.reviewer,s.subset,s.completed+"/"+s.images,
    s.seconds==null?"—":num(s.seconds,1)+" giây",
    s.seconds_per_image==null?"—":num(s.seconds_per_image,2),
    edits==null?"—":[edits.added,edits.updated,edits.deleted].map(value=>num(value)).join(" / ")]
     .forEach(value=>tr.append(node("td",value)));
   return tr;
 }));
}
async function refreshTiming(){
 if(!batch?.timing||timingLoading)return;
 const id=batch.id, endpoint="/api/batches/"+id+"/timing";
 timingLoading=true;
 try{
   const snapshot=await api(endpoint);
   if(batch?.id!==id)return;
   const updated=JSON.stringify(snapshot)!==JSON.stringify(timingSnapshot);
   timingSnapshot=snapshot;renderTiming();
   if(updated){
     const refreshed=await api("/api/batches/"+id+"/tasks");
     if(batch?.id!==id)return;
     rows=refreshed;
     current=rows.find(r=>r.id===current.id)||rows[0];
     labels=structuredClone(current.labels??original(current));
     render();
   }
 }catch(e){if(batch?.id===id)$("timingSummary").textContent=e.message}
 finally{timingLoading=false}
}
$("timingSync").onclick=()=>syncWithFeedback("timing",refreshTiming,result=>
 result.sessions.find(s=>s.error)?.error||
 (result.sessions.every(s=>s.synced)?"Đã đồng bộ tiến độ CVAT.":"Đang chờ CVAT tạo job."));
$("gtAdjudicate").onclick=async()=>{
 const snapshot=gtCrossSnapshot;
 if(busy||!snapshot||snapshot.adjudicator||snapshot.counts.pending)return;
 busy=true;renderGtCross();
 try{
   const {reviewers}=await api("/api/cvat/gt-reviewers");
   const assigned=new Set(snapshot.reviewers.map(side=>side.reviewer));
   const eligible=reviewers.filter(name=>!assigned.has(name));
   if(!eligible.length)throw Error("Cần một Worker khác với người chấm A và B.");
   $("gtAdjudicator").replaceChildren(new Option("Chọn người phân xử",""),...eligible.map(name=>new Option(name,name)));
   $("gtAdjudicateCount").textContent="Giao "+snapshot.counts.disagree+" ảnh bất đồng vào một job riêng.";
   $("gtAdjudicateStatus").textContent="";
   $("gtAdjudicateDialog").showModal();
 }catch(e){notify(e.message)}
 finally{busy=false;renderGtCross()}
};
$("gtAdjudicateForm").onsubmit=async e=>{
 e.preventDefault();
 if(busy)return;
 const id=batch.id;
 busy=true;$("gtAdjudicateSubmit").disabled=true;
 try{
   await post("/api/batches/"+id+"/gt-cross/adjudicate",{reviewer:$("gtAdjudicator").value});
   $("gtAdjudicateDialog").close();
   notify("Đã xếp hàng tạo job phân xử.");
   await refreshGtCross();
 }catch(e){$("gtAdjudicateStatus").textContent=e.message}
 finally{busy=false;$("gtAdjudicateSubmit").disabled=false;renderGtCross()}
};
setInterval(()=>{if(!document.hidden){refreshCvat();refreshGtCross();refreshTiming()}},5000);
const gtCount=()=>rows.filter(r=>r.gt!==null).length;
function renderDispatch(){
 const pending=rows.filter(r=>r.route!=="auto").length;
 const unassigned=Boolean(batch&&!batch.cvat&&!batch.practice&&!batch.gt_cross&&!batch.timing);
 $("batches").disabled=busy||!batch;
 $("deleteBatch").disabled=busy||!batch;
 $("practiceDispatch").hidden=batch?.source!=="sample";
 $("practiceDispatch").disabled=busy||!unassigned||!pending;
 $("liveDispatch").disabled=busy||!unassigned||!pending||!config.cvat.enabled
   ||(config.cvat.lite&&!selectedReviewers.size);
 $("gtCrossDispatch").hidden=!batch||!config.cvat.gt_cross_available;
 $("gtCrossDispatch").disabled=busy||!unassigned||!gtCount()||rows.some(r=>r.labels!==null);
 $("timingDispatch").hidden=!batch||!config.cvat.timing_available;
 $("timingDispatch").disabled=busy||!unassigned||rows.length<2||rows.some(r=>r.labels!==null);
 $("testConnection").hidden=!config.cvat.enabled;
 $("testConnection").textContent=config.cvat.lite?"Tải thành viên CVAT":"Kiểm tra kết nối";
 $("cvatReviewerPicker").hidden=!config.cvat.lite||!unassigned||!cvatReviewers?.length;
 $("openCvat").href=config.cvat.url||"https://app.cvat.ai/";
 $("openCvat").textContent=config.cvat.lite?"Mở CVAT Local":"Mở CVAT";
 $("newSample").disabled=busy;
 const connection=config.cvat.enabled
   ? "CVAT: "+config.cvat.url+(config.cvat.org?" · "+config.cvat.org:"")+
     (unassigned&&config.cvat.lite&&cvatReviewers===null?" · Tải thành viên trước khi giao job.":"")
   : "CVAT thật chưa cấu hình. Có thể chia thử bằng lô mẫu.";
 $("dispatchInfo").textContent=(batch?pending+" / "+rows.length+" ảnh trong hàng đợi · ":"")
   +(batch?.practice?"Đã chia thử · ":batch?.cvat?"Đã gửi yêu cầu giao · ":batch?.gt_cross?"Đã chia GT chéo A/B · ":batch?.timing?"Đã giao gán nhãn từ đầu · ":"")+connection;
}
async function changeAssignment(action,id){
 if(busy||!clean())return;
 busy=true;renderDispatch();
 try{
   const created=await action();
   await init(id||created.id);
   notify(id?"Đã chia hàng đợi. Xem người được giao trong bảng tiến độ.":"Đã tạo lô mẫu mới.");
 }catch(e){notify(e.message)}
 finally{busy=false;renderDispatch();if(current)renderCanvas();}
 if(id&&(batch?.practice||batch?.cvat))switchPage(true);
}
$("newSample").onclick=()=>changeAssignment(()=>post("/api/demo/sample",{rate:+$("sampleRate").value}));
$("practiceDispatch").onclick=()=>{
 const id=batch.id;
 return changeAssignment(()=>post("/api/batches/"+id+"/dispatch",{mode:"practice"}),id);
};
$("liveDispatch").onclick=()=>{
 if(dirty){notify("Lưu hoặc bỏ thay đổi trước khi giao job.");return}
 const count=rows.filter(r=>r.route!=="auto").length;
 const destination=config.cvat.org?config.cvat.url+" · "+config.cvat.org:config.cvat.url;
 const reviewers=config.cvat.lite?[...selectedReviewers]:config.cvat.users;
 if(!confirm("Gửi "+count+" ảnh và prelabel đến "+destination+" để giao cho "+reviewers.join(", ")+"?"))return;
 const id=batch.id;
 return changeAssignment(()=>post("/api/batches/"+id+"/dispatch",{mode:"cvat",reviewers}),id);
};
$("gtCrossDispatch").onclick=async()=>{
 if(busy||!clean())return;
 const id=batch.id;
 busy=true;renderDispatch();
 try{
   const {reviewers}=await api("/api/cvat/gt-reviewers");
   if(reviewers.length<2)throw Error("Organization cần ít nhất hai Worker đang hoạt động.");
   if(batch.id!==id)return;
   for(const input of ["gtReviewerA","gtReviewerB"]){
     $(input).replaceChildren(...reviewers.map(name=>new Option(name,name)));
   }
   $("gtReviewerB").selectedIndex=1;
   $("gtCrossFormStatus").textContent="";
   $("gtCrossCount").textContent=gtCount()+" ảnh có GT sẽ được giao cho cả hai người, mỗi người trong một job riêng.";
   pause();$("gtCrossDialog").showModal();
 }catch(e){notify(e.message)}
 finally{busy=false;renderDispatch()}
};
$("timingDispatch").onclick=async()=>{
 if(busy||!clean())return;
 const id=batch.id;
 busy=true;renderDispatch();
 try{
   const {reviewers}=await api("/api/cvat/gt-reviewers");
   if(reviewers.length<2)throw Error("Organization cần ít nhất hai Worker đang hoạt động.");
   if(batch.id!==id)return;
   for(const input of ["timingReviewerA","timingReviewerB"]){
     $(input).replaceChildren(...reviewers.map(name=>new Option(name,name)));
   }
   $("timingReviewerB").selectedIndex=1;
   $("timingReviewerC").replaceChildren(new Option("Không chọn người thứ ba",""),
     ...reviewers.map(name=>new Option(name,name)));
   $("timingReviewerCLabel").hidden=reviewers.length<3;
   if(reviewers.length>=3&&rows.length>=3)$("timingReviewerC").value=reviewers[2];
   $("timingFormStatus").textContent="";
   renderTimingPlan();
   pause();$("timingDialog").showModal();
 }catch(e){notify(e.message)}
 finally{busy=false;renderDispatch()}
};
function timingReviewers(){
 return [$("timingReviewerA").value,$("timingReviewerB").value,$("timingReviewerC").value].filter(Boolean);
}
function renderTimingPlan(){
 const groups=timingReviewers().length;
 $("timingCount").textContent=rows.length+" ảnh được chia thành "+groups+" nhóm. Mỗi người nhận một job với ảnh trống.";
 $("timingSubmit").textContent="Giao "+groups+" job trên CVAT";
}
$("timingReviewerC").onchange=renderTimingPlan;
$("timingForm").onsubmit=async e=>{
 e.preventDefault();
 if(busy)return;
 const id=batch.id;
 const reviewers=timingReviewers();
 if(new Set(reviewers).size!==reviewers.length){
   $("timingFormStatus").textContent="Chọn Worker khác nhau cho từng nhóm ảnh.";
   return;
 }
 if(rows.length<reviewers.length){
   $("timingFormStatus").textContent="Cần ít nhất "+reviewers.length+" ảnh cho số người đã chọn.";
   return;
 }
 busy=true;$("timingSubmit").disabled=true;
 try{
   await post("/api/batches/"+id+"/timing/manual",{reviewers});
   $("timingDialog").close();
   await init(id);
   notify("Đã xếp hàng tạo "+reviewers.length+" job gán nhãn từ đầu.");
 }catch(e){$("timingFormStatus").textContent=e.message;return}
 finally{busy=false;$("timingSubmit").disabled=false;renderDispatch()}
 switchPage(true);
};
for(const prefix of ["gtCross","gtAdjudicate","timing"]){
 const dialog=$(prefix+"Dialog");
 $(prefix+"Close").onclick=()=>{if(!busy)dialog.close()};
 dialog.oncancel=e=>{if(busy)e.preventDefault()};
 dialog.onclose=resume;
}
$("gtCrossForm").onsubmit=async e=>{
 e.preventDefault();
 if(busy)return;
 const reviewers=[$("gtReviewerA").value,$("gtReviewerB").value];
 if(reviewers[0]===reviewers[1]){
   $("gtCrossFormStatus").textContent="Chọn hai Worker khác nhau.";
   return;
 }
 const id=batch.id;
 busy=true;$("gtCrossSubmit").disabled=true;
 try{
   await post("/api/batches/"+id+"/gt-cross",{reviewers});
   $("gtCrossDialog").close();
   await init(id);
   notify("Đã xếp hàng tạo hai job GT chéo.");
 }catch(e){$("gtCrossFormStatus").textContent=e.message;return}
 finally{busy=false;$("gtCrossSubmit").disabled=false;renderDispatch()}
 switchPage(true);
};
$("testConnection").onclick=async()=>{
 try{
   const result=await post("/api/cvat/check");
   if(config.cvat.lite){
     if(cvatReviewers===null)result.users.forEach(name=>selectedReviewers.add(name));
     cvatReviewers=result.users;
     for(const name of selectedReviewers)if(!cvatReviewers.includes(name))selectedReviewers.delete(name);
     $("cvatReviewers").replaceChildren(...cvatReviewers.map(name=>{
       const label=node("label",null,"cvat-reviewer");
       const box=node("input");box.type="checkbox";box.checked=selectedReviewers.has(name);
       box.onchange=()=>{
         if(box.checked)selectedReviewers.add(name);else selectedReviewers.delete(name);
         renderDispatch();
       };
       label.append(box,node("span",name));return label;
     }));
     renderDispatch();
   }
   notify(result.users.length?"Đã tìm thấy "+result.users.join(", ")+" trên CVAT.":"Organization chưa có Worker đang hoạt động.");
 }catch(e){notify(e.message)}
};
init().catch(e=>notify(e.message));
