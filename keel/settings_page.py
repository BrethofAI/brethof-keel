"""Keel's settings page: one page, tabs, the tab kept in the address. The page itself holds nothing; it asks for
the install's key once (kept for the browser tab only) and reads everything through /admin with it."""

HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Keel</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E%3Crect width=%2264%22 height=%2264%22 rx=%2214%22 fill=%22%230f766e%22/%3E%3Cpath d=%22M32 10v30%22 stroke=%22%23fff%22 stroke-width=%226%22 stroke-linecap=%22round%22/%3E%3Cpath d=%22M12 36c4 12 12 18 20 18s16-6 20-18%22 fill=%22none%22 stroke=%22%23fbbf24%22 stroke-width=%226%22 stroke-linecap=%22round%22/%3E%3Ccircle cx=%2232%22 cy=%2212%22 r=%225%22 fill=%22%23fff%22/%3E%3C/svg%3E"><style>
:root{--bg:#f6f5f1;--card:#fff;--ink:#1d1d1b;--mute:#6b6a65;--line:#dedcd3;--acc:#1f5f5b;--bad:#a5321f;--good:#2f7d32}
@media(prefers-color-scheme:dark){:root{--bg:#161715;--card:#1f201d;--ink:#ecebe5;--mute:#9a998f;--line:#33342f;--acc:#6fc3bb;--bad:#e58a76;--good:#7bc47f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:12px 16px 0;z-index:2}
h1{margin:0 0 8px;font-size:18px;letter-spacing:.04em}nav{display:flex;gap:4px;overflow-x:auto}
nav a{padding:8px 14px;border-radius:8px 8px 0 0;color:var(--mute);text-decoration:none;white-space:nowrap;border:1px solid transparent;border-bottom:0}
nav a.on{color:var(--ink);background:var(--card);border-color:var(--line)}nav b{color:var(--acc)}
main{max-width:980px;margin:0 auto;padding:16px}section{display:none}section.on{display:block}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:12px;overflow-x:auto}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:13px}td.n{font-variant-numeric:tabular-nums}
input,select,button{font:inherit;padding:7px 10px;border-radius:7px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}
button{background:var(--acc);color:var(--bg);border-color:var(--acc);cursor:pointer}button.x{background:none;color:var(--bad);border-color:var(--line)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.mute{color:var(--mute)}.bad{color:var(--bad)}
code{background:var(--bg);padding:2px 6px;border-radius:5px;word-break:break-all}
.pl-list{display:flex;flex-direction:column;gap:14px}
.pl-item{border:1px solid var(--line);border-left:4px solid var(--acc);border-radius:8px;padding:12px 16px;background:var(--card)}
.pl-title{font-size:18px;font-weight:700;color:var(--acc);line-height:1.3;display:flex;gap:10px;align-items:baseline}
.pl-n{flex:none;min-width:26px;height:26px;border-radius:50%;background:var(--acc);color:var(--bg);font-size:14px;display:inline-flex;align-items:center;justify-content:center}
.pl-text{font-size:13px;margin:8px 0 0 36px;line-height:1.5;max-width:110ch}.pl-done{font-size:12px;color:var(--mute);margin:8px 0 0 36px}.pl-done b{color:var(--good)}
.pl-sec{font-size:13px;color:var(--mute);margin:18px 0 2px;font-weight:600;letter-spacing:.02em}
.pj{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px}.pj .card{padding:10px 14px}.pj a{display:block;text-decoration:none;color:var(--ink)}
.pj .card{margin:0;height:100%}.pj .card.on{border-color:var(--acc);box-shadow:inset 4px 0 0 var(--acc)}
.sub{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0}.sub a{padding:5px 12px;border-radius:999px;border:1px solid var(--line);color:var(--mute);text-decoration:none;cursor:pointer}
.sub a.on{background:var(--acc);color:var(--bg);border-color:var(--acc)}
.md h1{font-size:20px;margin:6px 0 10px}.md h2{font-size:17px;margin:18px 0 8px}.md h3{font-size:15px;margin:14px 0 6px}
.md p,.md li{max-width:110ch}.md pre{background:var(--bg);padding:10px;border-radius:8px;overflow-x:auto;font-size:12.5px}
.md table{margin:8px 0}.mm{background:#fff;border-radius:8px;padding:8px;overflow-x:auto}
.mm{cursor:zoom-in}#zv{position:fixed;inset:0;background:rgba(20,20,18,.92);z-index:9;display:none;overflow:hidden;cursor:grab}
#zv.on{display:block}#zv.drag{cursor:grabbing}#zv .zc{position:absolute;left:0;top:0;transform-origin:0 0;background:#fff;border-radius:8px;padding:16px}
#zv .zb{position:fixed;top:12px;right:12px;display:flex;gap:6px;z-index:10}#zv .zb button{min-width:40px}
#zv .zh{position:fixed;bottom:12px;left:50%;transform:translateX(-50%);color:#ddd;font-size:13px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 12px}.chips a{font-size:13px;padding:3px 10px;border-radius:6px;border:1px solid var(--line);cursor:pointer;color:var(--ink)}.chips a.on{border-color:var(--acc);color:var(--acc)}

</style></head><body>
<header><h1>KEEL</h1><nav id="nav"></nav></header><main>
<div class="card" id="login" style="display:none"><p><b>Open the settings</b></p>
<p>Paste this install's key: <code>KEEL_KEY</code> in the pack's <code>.env</code> file. Once is enough: this browser stays signed in until you sign out.</p>
<form class="row" onsubmit="signin();return false"><input id="key" type="password" size="48" placeholder="the key" autocomplete="off"><button>Open</button><span id="lerr" class="bad"></span></form></div>
<div id="zv"><div class="zb"><button onclick="zoomBy(1.4)">+</button><button onclick="zoomBy(1/1.4)">−</button><button onclick="zoomFit()">Fit</button><button class="x" onclick="zoomClose()">Close</button></div><div class="zc"></div><div class="zh">Click to zoom in · wheel to zoom · hold the left button and move to pan · Esc to close</div></div>
<section id="projects"><div id="pjl" class="pj"></div><div id="pjv"></div></section>
<section id="status"><div class="card" id="st"></div></section>
<section id="connections"><div class="card"><table id="ct"></table></div>
<div class="card" id="ae" style="display:none"></div>
<div class="card"><p><b>New connection</b> <span class="mute">its key is shown once</span></p><div class="row">
<input id="cn" placeholder="name, e.g. grok-build"><select id="ck"><option value="agent">agent: the whole memory</option><option value="knowledge">knowledge: only the bases below</option></select>
<input id="ca" size="34" placeholder='access, e.g. {"marketing":"write"}'><button onclick="mk()">Create</button></div><p id="cm"></p></div></section>
<section id="rules"><div class="card"><p><b>Keel's rules</b> <span class="mute">only the owner changes them, here; applications never can</span></p><table id="rl"></table><p id="rm2"></p></div></section>
<section id="models"><div class="card"><p><b>Models Keel uses for itself</b> <span class="mute">any OpenAI-compatible
address: a model on this machine (Ollama, vLLM, LM Studio) or a cloud service. Nothing runs on a model you did not switch on.</span></p></div>
<div class="card" id="m-table"></div><div class="card" id="m-search"></div></section>
<section id="knowledge"><div id="kb"></div></section>
<section id="databases"><div class="card"><table id="dt"></table></div>
<div class="card"><p><b>New database</b> <span class="mute">for an application that needs its own storage; its key is shown once</span></p><div class="row">
<input id="dn" placeholder="name, e.g. aurora"><button onclick="mkdb()">Create</button></div><p id="dm"></p></div></section>
<section id="chat"><div class="card"><table id="pt"></table></div></section></main>
<script>
const TABS=[["projects","Projects"],["status","Status"],["connections","Connections"],["rules","Rules"],["models","Models"],["knowledge","Knowledge bases"],["databases","Databases"],["chat","Chat archive"]];let D=null;
const $=i=>document.getElementById(i),esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
let TRIED=false;
async function api(path,opt={}){const r=await fetch(path,{...opt,credentials:"same-origin",headers:{"Content-Type":"application/json"}});
  const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||("HTTP "+r.status));return j}
function show(){let t=(location.hash.slice(1)||"projects");if(!TABS.some(x=>x[0]==t))t="projects";$("nav").innerHTML=!D?"":TABS.map(([i,n])=>`<a href="#${i}" class="${i==t?"on":""}">${n}${D&&i=="connections"?` <b>${D.connections.length}</b>`:""}</a>`).join("")+`<a href="#" onclick="signout();return false">Sign out</a>`;
  document.querySelectorAll("section").forEach(s=>s.classList.toggle("on",!!D&&s.id==t))}
async function load(){try{D=await api("/admin/overview")}catch(e){D=null;$("login").style.display="";$("lerr").textContent=TRIED?("That key was not accepted ("+e.message+")."):"";show();return}
  $("login").style.display="none";
  try{const R=(await api("/admin/rules")).rules;$("rl").innerHTML="<tr><th>Rule</th><th>On</th></tr>"+R.map(r=>`<tr><td>${esc(r.about)}<br><span class="mute">${esc(r.name)}</span></td>
   <td><input type="checkbox" ${r.value?"checked":""} onchange="setRule('${r.name}',this.checked)"></td></tr>`).join("")}catch(e){$("rl").innerHTML=`<tr><td class="bad">${esc(e.message)}</td></tr>`}
  loadModels();loadProjects();
  $("st").innerHTML=`<table><tr><th>Chat turns</th><td class="n">${D.projects.reduce((a,p)=>a+p.turns,0).toLocaleString()}</td></tr><tr><th>Projects</th><td class="n">${D.projects.length}</td></tr>
   <tr><th>Knowledge bases</th><td class="n">${D.knowledge.length}</td></tr><tr><th>Connections</th><td class="n">${D.connections.length}</td></tr><tr><th>Application databases</th><td class="n">${(D.databases||[]).length}</td></tr>
   <tr><th>Database size</th><td>${esc(D.database_size)}</td></tr><tr><th>Waiting to be made searchable by meaning</th><td class="n">${D.waiting_for_embedding}</td></tr></table>`;
  $("ct").innerHTML="<tr><th>Name</th><th>Kind</th><th>Reaches</th><th>Last seen</th><th></th></tr>"+(D.connections.map(c=>`<tr><td>${esc(c.name)}</td><td>${c.kind}</td>
   <td>${c.access?esc(JSON.stringify(c.access)):"everything"}</td><td class="mute">${esc(c.last_seen||"never")}</td><td>${c.kind=="knowledge"?`<button onclick="ed('${esc(c.name)}')">Access</button> `:""}<button class="x" onclick="rm('${esc(c.name)}')">Remove</button></td></tr>`).join("")||'<tr><td colspan=5 class="mute">No connections yet. The install\'s own key reaches everything.</td></tr>');
  $("kb").innerHTML=D.knowledge.map(b=>`<div class="card"><p><b>${esc(b.base)}</b> <span class="mute">${esc(b.description||"")}</span></p><table><tr><th>Table</th><th>Rows</th><th>Searched automatically for</th><th>Fields</th></tr>
   ${b.tables.map(t=>`<tr><td><code>${esc(t.name)}</code></td><td class="n">${t.rows.toLocaleString()}</td><td>${auto(t.name)}</td><td class="mute">${esc((t.fields||[]).map(f=>f.name).join(", "))}</td></tr>`).join("")}</table></div>`).join("")||'<div class="card mute">No knowledge bases yet.</div>';
  $("dt").innerHTML="<tr><th>Database</th><th>Size</th><th></th></tr>"+((D.databases||[]).map(d=>{const n=d.database.slice(4);return `<tr><td><code>${esc(d.database)}</code></td><td>${esc(d.size)}</td>
   <td><button onclick="dbkey('${esc(n)}')">New key</button> <button class="x" onclick="rmdb('${esc(n)}')">Delete</button></td></tr>`}).join("")||'<tr><td colspan=3 class="mute">No application databases yet.</td></tr>');
  $("pt").innerHTML="<tr><th>Project</th><th>Turns</th><th>Last turn</th></tr>"+(D.projects.map(p=>`<tr><td>${esc(p.project)}</td><td class="n">${p.turns.toLocaleString()}</td><td class="mute">${esc(p.last)}</td></tr>`).join("")||'<tr><td colspan=3 class="mute">The archive is empty.</td></tr>');show()}
const MJ={table:{t:"Table model",what:"Reads each project's description and each knowledge table's description, and decides which tables are searched with that project's prompts. Without it, every prompt is compared with every table, and the pointers get looser as the knowledge grows.",
  cost:"Runs when a project or a table is added or its description changes: a few thousand tokens per project. A paid cloud model is fine here.",sw:[["on","Match tables to projects"]]},
 search:{t:"Search model",what:"One call on every prompt. It writes the questions Keel searches with, so a long or short message finds what it is about, and it files the previous exchange as short notes by subject, so the history is found by subject.",
  cost:"Runs on every prompt and on every exchange: about a thousand tokens each time. On a paid service this is the cost to watch; a model on this machine costs nothing. A prompt waits up to 30 seconds for the questions.",sw:[["questions","Questions on every prompt"],["pieces","Notes of the history by subject"]]}};
async function loadModels(){try{const S=(await api("/admin/models")).slots;for(const[n,m]of Object.entries(S)){const j=MJ[n],u=m.usage||{};
  $("m-"+n).innerHTML=`<p><b>${j.t}</b></p><p>${j.what}</p><p class="mute">${j.cost}</p>
  <div class="row"><input id="${n}-url" size="40" placeholder="address, e.g. http://host.docker.internal:11434/v1" value="${esc(m.url)}">
  <input id="${n}-model" size="22" placeholder="model name" value="${esc(m.model)}">
  <input id="${n}-key" type="password" size="22" autocomplete="off" placeholder="${m.key_set?"key set (blank keeps it)":"key, if the service needs one"}"></div>
  <div class="row" style="margin-top:8px">${j.sw.map(([k,l])=>`<label><input type="checkbox" id="${n}-${k}" ${m[k]?"checked":""}> ${l}</label>`).join("")}
  <button onclick="saveModel('${n}')">Save</button><button onclick="testModel('${n}')">Test</button>${m.key_set?`<button class="x" onclick="saveModel('${n}',1)">Forget the key</button>`:""}<span id="${n}-msg"></span></div>
  <p class="mute">Last 7 days: ${u.calls||0} calls, ${(u.tokens_in||0).toLocaleString()} tokens in and ${(u.tokens_out||0).toLocaleString()} out; about ${(u.per_call||0).toLocaleString()} a call, ${(u.per_day||0).toLocaleString()} a day${u.calls?`, ${u.seconds_per_call} s a call`:""}${n=="search"&&u.notes?`; ${u.notes.toLocaleString()} notes filed`:""}.</p>`}}
  catch(e){$("m-table").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function saveModel(n,clear){const b={url:$(n+"-url").value,model:$(n+"-model").value};MJ[n].sw.forEach(([k])=>b[k]=$(n+"-"+k).checked);
  if(clear)b.clear_key=true;else if($(n+"-key").value.trim())b.key=$(n+"-key").value.trim();
  try{await api("/admin/models/"+n,{method:"PUT",body:JSON.stringify(b)});await loadModels();$(n+"-msg").textContent=" Saved."}catch(e){$(n+"-msg").innerHTML=` <span class="bad">${esc(e.message)}</span>`}}
async function testModel(n){$(n+"-msg").textContent=" Asking the model…";try{const r=await api("/admin/models/"+n+"/test",{method:"POST"});
  $(n+"-msg").innerHTML=r.ok?` It answered in ${(r.ms/1000).toFixed(1)} s: <code>${esc(r.said)}</code>`:` <span class="bad">No answer: ${esc(r.said)}</span>`}catch(e){$(n+"-msg").innerHTML=` <span class="bad">${esc(e.message)}</span>`}}

// ---- Projects (founder 2026-12-03): every project's plan, atlas, sheet, rules and memory, readable ----
let PJ=null,PD=null,PS="plan",GL=null,SH=null;
const APPS={"":"Claude Code",hermes:"Hermes",grok:"Grok Build",pi:"Pi",dsh:"The DeepSeek harness"},appOf=p=>(String(p).match(/^([a-z0-9-]+):/)||[])[1]||"",fileOf=p=>String(p).replace(/^[a-z0-9-]+:/,"");
const inl=t=>esc(t).replace(/`([^`]+)`/g,"<code>$1</code>").replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>").replace(/(^|[\s(])\*([^*\s][^*]*)\*/g,"$1<i>$2</i>")
  .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,(m,a,h)=>/\.md(#.*)?$/.test(h)&&!/^https?:/.test(h)?`<a href="#" onclick="openPart('${esc(h.split("/").pop().split("#")[0])}');return false">${a}</a>`:`<a href="${h}" target="_blank" rel="noopener">${a}</a>`);
function md(t){const L=String(t||"").replace(/^---\n[\s\S]*?\n---\n/,"").split("\n");let o="",i=0;
  while(i<L.length){let l=L[i];
    if(/^```/.test(l)){const lang=l.slice(3).trim();let b=[];i++;while(i<L.length&&!/^```/.test(L[i]))b.push(L[i++]);i++;
      o+=lang=="mermaid"?`<div class="mm"><pre class="mermaid">${esc(b.join("\n"))}</pre></div>`:`<pre>${esc(b.join("\n"))}</pre>`;continue}
    let h=l.match(/^(#{1,4})\s+(.*)/);if(h){o+=`<h${Math.min(h[1].length+0,3)}>${inl(h[2])}</h${Math.min(h[1].length,3)}>`;i++;continue}
    if(/^\s*\|/.test(l)){let rows=[];while(i<L.length&&/^\s*\|/.test(L[i]))rows.push(L[i++].trim());rows=rows.filter(r=>!/^\|[\s:|-]+\|$/.test(r));
      o+="<table>"+rows.map((r,k)=>"<tr>"+r.replace(/^\||\|$/g,"").split("|").map(c=>k?`<td>${inl(c.trim())}</td>`:`<th>${inl(c.trim())}</th>`).join("")+"</tr>").join("")+"</table>";continue}
    if(/^\s*([-*]|\d+\.)\s/.test(l)){const ol=/^\s*\d+\./.test(l);let it=[];
      while(i<L.length&&(/^\s*([-*]|\d+\.)\s/.test(L[i])||(/^\s+[^\s|]/.test(L[i])&&it.length))){if(/^\s*([-*]|\d+\.)\s/.test(L[i])&&!/^\s{4,}/.test(L[i]))it.push(L[i].replace(/^\s*([-*]|\d+\.)\s/,""));else it[it.length-1]+=" "+L[i].trim();i++}
      o+=(ol?"<ol>":"<ul>")+it.map(x=>`<li>${inl(x)}</li>`).join("")+(ol?"</ol>":"</ul>");continue}
    if(!l.trim()){i++;continue}
    let p=[];while(i<L.length&&L[i].trim()&&!/^(#{1,4}\s|```|\s*\||\s*([-*]|\d+\.)\s)/.test(L[i]))p.push(L[i++]);o+=`<p>${inl(p.join(" "))}</p>`}
  return `<div class="md">${o}</div>`}
function plan(t){const L=String(t||"").split("\n");let out="",items=[],cur=null,n=0;
  const flush=()=>{if(items.length){out+=`<div class="pl-list">${items.map(x=>{const[body,done]=x.body.split(/Finished when:/);
     return `<div class="pl-item"><div class="pl-title"><span class="pl-n">${x.n}</span>${inl(x.title)}</div>${body.trim()?`<div class="pl-text">${inl(body.trim().replace(/^[:.\s]+/,""))}</div>`:""}${done?`<div class="pl-done"><b>Finished when:</b> ${inl(done.trim())}</div>`:""}</div>`}).join("")}</div>`;items=[]}};
  for(const l of L.slice(1)){const m=l.match(/^(?:(\d+[a-z0-9]*)\.|-)\s+\*\*(.+?)\*\*(.*)$/);
    if(m){cur={n:m[1]||++n,title:m[2].replace(/[:.]$/,""),body:m[3]};if(m[1])n=+m[1]||n;items.push(cur);continue}
    if(/^\s+\S/.test(l)&&cur){cur.body+=" "+l.trim();continue}
    if(!l.trim())continue;cur=null;flush();out+=`<div class="pl-sec">${inl(l.replace(/^#+\s*/,""))}</div>`}
  flush();return out}
async function loadProjects(){try{PJ=(await api("/admin/projects")).projects}catch(e){$("pjl").innerHTML=`<div class="card bad">${esc(e.message)}</div>`;return}
  const L=PJ.filter(p=>p.folder!="~");if(!L.length){$("pjl").innerHTML='<div class="card mute">No project has sent its documents yet. They arrive with the next turn of a session in each project.</div>';return}
  $("pjl").innerHTML=L.map(p=>`<a onclick="openProject('${esc(p.folder)}')"><div class="card ${PD&&PD.folder==p.folder?"on":""}" title="${esc(p.description||"")}"><b>${esc(p.name)}</b></div></a>`).join("")}
async function openProject(f){const d=(await api("/admin/projects/docs?folder="+encodeURIComponent(f))).docs;PD={folder:f,docs:d,part:"atlas.md"};
  if(!GL)GL=(await api("/admin/projects/docs?folder="+encodeURIComponent("~")).catch(()=>({docs:[]}))).docs;loadProjects();showP(PS)}
function openPart(n){PD.part=n;showP("atlas")}
async function showP(t){PS=t;const D=PD.docs,by=k=>D.filter(x=>x.kind==k),one=(k,n)=>D.find(x=>x.kind==k&&x.path.endsWith("/"+n));let h="";
  if(t=="plan"){const p=one("plan","plan.md");h=p?plan(p.text):'<p class="mute">This project has no plan.</p>';
    const more=by("plan").filter(x=>!x.path.endsWith("/plan.md"));if(more.length)h+='<div class="pl-sec">The plan\'s own files</div>'+more.map(x=>`<details class="card"><summary><b>${esc(x.path.split("/").pop())}</b></summary>${md(x.text)}</details>`).join("")}
  if(t=="atlas"){const parts=by("atlas");h=parts.length?`<div class="chips">${parts.map(x=>{const n=x.path.split("/").pop();return `<a class="${n==PD.part?"on":""}" onclick="openPart('${esc(n)}')">${esc(n.replace(/\.md$/,""))}</a>`}).join("")}</div>`+
    `<div class="card">${md((parts.find(x=>x.path.endsWith("/"+PD.part))||parts[0]).text)}</div>`:'<p class="mute">This project has no atlas.</p>'}
  if(t=="sheet"){const s=by("sheet");h=s.length?s.map(x=>`<div class="card">${md(x.text)}</div>`).join(""):'<p class="mute">This project has no product sheet.</p>'}
  if(t=="rules"){h=by("rules").map(x=>`<div class="card"><p class="mute">${esc(fileOf(x.path))} in the project${appOf(x.path)?", read by "+APPS[appOf(x.path)]:""}</p>${md(x.text)}</div>`).join("")||'<p class="mute">This project has no rules file of its own.</p>';
    h+=(GL||[]).filter(x=>x.kind=="rules-global").map(x=>`<details class="card"><summary><b>${esc(APPS[appOf(x.path)]||appOf(x.path))}: its rules for every project</b> <span class="mute">${esc(fileOf(x.path))}</span></summary>${md(x.text)}</details>`).join("")}
  if(t=="memory"){const m=by("memory").filter(x=>!x.path.endsWith("/MEMORY.md")&&!appOf(x.path)),am=by("memory").filter(x=>appOf(x.path)).concat((GL||[]).filter(x=>x.kind=="memory-global"));
    h=`<p class="mute">This project's memories (${m.length}), as the agent keeps them</p>`+m.map(x=>{const f=x.text.match(/^---\n([\s\S]*?)\n---/),fm=f?f[1]:"",g=k=>(fm.match(new RegExp("^"+k+":\\s*(.*)$","m"))||[])[1]||"";
      return `<details class="card"><summary><b>${esc(g("name")||x.path.split("/").pop())}</b> <span class="mute">${esc(g("description"))}</span></summary>${md(x.text)}</details>`}).join("");
    for(const a of Object.keys(APPS)){const l=am.filter(x=>appOf(x.path)==a);if(!l.length)continue;
      h+=`<p class="mute" style="margin-top:18px">${esc(APPS[a])}'s own memory (${l.length})</p>`+l.map(x=>`<details class="card"><summary><b>${esc(fileOf(x.path))}</b></summary>${md(x.text)}</details>`).join("")}
    if(!SH)SH=(await api("/admin/projects/shared").catch(()=>({memories:[]}))).memories;
    h+=`<p class="mute" style="margin-top:18px">Shared memories, for every project (${SH.length})</p>`+SH.map(r=>`<details class="card"><summary><b>${esc(r.title||r.key)}</b> <span class="mute">${esc(r.kind||"")}</span></summary>${md(r.memory||"")}${r.why?`<p><b>Why:</b> ${inl(r.why)}</p>`:""}${r.how_to_apply?`<p><b>How to apply:</b> ${inl(r.how_to_apply)}</p>`:""}</details>`).join("")}
  const name=(PJ.find(p=>p.folder==PD.folder)||{}).name||"";
  $("pjv").innerHTML=`<h2 style="margin:18px 0 0">${esc(name)}</h2><div class="sub">${[["plan","Plan"],["atlas","Atlas"],["sheet","Sheet"],["rules","Rules"],["memory","Memory"]].map(([k,l])=>`<a class="${k==t?"on":""}" onclick="showP('${k}')">${l}</a>`).join("")}</div>${h}`;
  if($("pjv").querySelector(".mermaid"))drawMermaid()}
// THE DIAGRAM, BIG (founder 2026-12-03): a click opens it over the page; click or wheel zooms, holding the left button pans
let Z={s:1,x:0,y:0,drag:null,moved:false};
const zc=()=>document.querySelector("#zv .zc"),zset=()=>{zc().style.transform=`translate(${Z.x}px,${Z.y}px) scale(${Z.s})`};
function zoomOpen(el){const svg=el.querySelector("svg");if(!svg)return;const c=zc();c.innerHTML="";const k=svg.cloneNode(true);
  const vb=(svg.getAttribute("viewBox")||"").split(/\s+/).map(Number);if(vb.length==4){k.setAttribute("width",vb[2]);k.setAttribute("height",vb[3])}
  k.style.maxWidth="none";c.appendChild(k);$("zv").classList.add("on");zoomFit()}
function zoomFit(){const c=zc(),w=c.offsetWidth,h=c.offsetHeight;Z.s=Math.min((innerWidth-40)/w,(innerHeight-80)/h);Z.x=(innerWidth-w*Z.s)/2;Z.y=(innerHeight-h*Z.s)/2;zset()}
function zoomBy(f,cx=innerWidth/2,cy=innerHeight/2){const s=Math.min(20,Math.max(.1,Z.s*f));Z.x=cx-(cx-Z.x)*s/Z.s;Z.y=cy-(cy-Z.y)*s/Z.s;Z.s=s;zset()}
function zoomClose(){$("zv").classList.remove("on")}
(()=>{const v=$("zv");v.addEventListener("wheel",e=>{e.preventDefault();zoomBy(e.deltaY<0?1.15:1/1.15,e.clientX,e.clientY)},{passive:false});
  v.addEventListener("mousedown",e=>{if(e.button||e.target.closest(".zb"))return;Z.drag={x:e.clientX,y:e.clientY,ox:Z.x,oy:Z.y};Z.moved=false;v.classList.add("drag")});
  addEventListener("mousemove",e=>{if(!Z.drag)return;const dx=e.clientX-Z.drag.x,dy=e.clientY-Z.drag.y;if(Math.abs(dx)+Math.abs(dy)>4)Z.moved=true;Z.x=Z.drag.ox+dx;Z.y=Z.drag.oy+dy;zset()});
  addEventListener("mouseup",e=>{if(!Z.drag)return;Z.drag=null;v.classList.remove("drag");if(!Z.moved&&!e.target.closest(".zb"))zoomBy(1.5,e.clientX,e.clientY)});
  addEventListener("keydown",e=>{if(e.key=="Escape")zoomClose()})})();
function drawMermaid(){const go=()=>{try{mermaid.initialize({startOnLoad:false,theme:"neutral"});mermaid.run({querySelector:"#pjv .mermaid"}).then(()=>
    document.querySelectorAll("#pjv .mm").forEach(m=>m.onclick=()=>zoomOpen(m)))}catch(e){}};
  if(window.mermaid)return go();const sc=document.createElement("script");sc.src="/settings/mermaid.js";sc.onload=go;document.head.appendChild(sc)}
function auto(n){const p=(D.automatic||{})[n]||[];return p.includes("*")?"<b>every project</b>":(p.length?esc(p.join(", ")):'<span class="mute">nobody (only when an agent searches it)</span>')}
async function mkdb(){try{const r=await api("/admin/databases",{method:"POST",body:JSON.stringify({name:$("dn").value})});
   $("dm").innerHTML=`Made <b>${esc(r.database)}</b>. Its key, shown once: <code>${esc(r.key)}</code>`;load()}catch(e){$("dm").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function dbkey(n){if(!confirm("Give app_"+n+" a new key? The old key stops working at once."))return;
  try{const r=await api("/admin/databases/"+encodeURIComponent(n)+"/key",{method:"POST"});$("dm").innerHTML=`New key for <b>app_${esc(n)}</b>, shown once: <code>${esc(r.key)}</code>`;load()}catch(e){$("dm").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function rmdb(n){const t=prompt("This deletes app_"+n+" and everything in it. Type app_"+n+" to confirm.");if(t==null)return;
  try{await api("/admin/databases/"+encodeURIComponent(n)+"?confirm="+encodeURIComponent(t),{method:"DELETE"});$("dm").textContent="Deleted app_"+n+".";load()}catch(e){$("dm").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function setRule(n,v){try{await api("/admin/rules",{method:"POST",body:JSON.stringify({name:n,value:v})});$("rm2").textContent=n+" is now "+(v?"on":"off")+"."}catch(e){$("rm2").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
const LV=[["","as above"],["none","not seen"],["read","read"],["write","write"]];
function sel(id,v,top){return `<select id="${id}">${LV.filter(x=>!(top&&x[0]=="")).map(([k,t])=>`<option value="${k}" ${k==(v??(top?"none":""))?"selected":""}>${top&&k=="none"?"not seen":t}</option>`).join("")}</select>`}
function ed(n){const c=D.connections.find(x=>x.name==n);const a=c.access||{};const shown=new Set();
  const rows=D.knowledge.map(b=>{shown.add(b.base);const t=b.tables.map(t=>{const k=b.base+"."+(t.table||t.name);shown.add(k);
     return `<tr><td style="padding-left:22px"><code>${esc(k)}</code></td><td>${sel("a:"+k,a[k],false)}</td></tr>`}).join("");
    return `<tr><td><b>${esc(b.base)}</b> <span class="mute">${esc(b.description||"")}</span></td><td>${sel("a:"+b.base,a[b.base],true)}</td></tr>`+t}).join("");
  const other=Object.fromEntries(Object.entries(a).filter(([k])=>!shown.has(k)));
  $("ae").style.display="";$("ae").innerHTML=`<p><b>What ${esc(n)} reaches</b> <span class="mute">a table "as above" follows its base</span></p><table>${rows}</table>
   <p class="mute">Kept as they are (patterns): <input id="ao" size="60" value='${esc(JSON.stringify(other))}'></p>
   <div class="row"><button onclick="saveAcc('${esc(n)}')">Save</button><button class="x" onclick="$('ae').style.display='none'">Close</button><span id="am"></span></div>`;$("ae").scrollIntoView()}
async function saveAcc(n){const acc={};document.querySelectorAll('#ae select').forEach(x=>{const k=x.id.slice(2);if(x.value)acc[k]=x.value});
  let other={};try{other=JSON.parse($("ao").value||"{}")}catch(e){$("am").innerHTML='<span class="bad">the patterns are not valid JSON</span>';return}
  Object.assign(acc,other);for(const k of Object.keys(acc))if(!k.includes(".")&&acc[k]=="none"&&!Object.keys(acc).some(x=>x.startsWith(k+".")&&acc[x]!="none"))delete acc[k];
  if(!Object.keys(acc).length){$("am").innerHTML='<span class="bad">it would reach nothing; give it at least one base or table</span>';return}
  try{await api("/admin/connections/"+encodeURIComponent(n)+"/access",{method:"PUT",body:JSON.stringify({access:acc})});$("am").textContent=" Saved: the key works with this at once.";load()}catch(e){$("am").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function sendKey(k){TRIED=true;try{await api("/admin/signin",{method:"POST",body:JSON.stringify({key:k})})}catch(e){}}
async function signin(){const k=$("key").value.trim();$("key").value="";await sendKey(k);load()}
async function signout(){try{await api("/admin/signout",{method:"POST"})}catch(e){}TRIED=false;location.reload()}
async function mk(){let a=null;try{a=$("ca").value.trim()?JSON.parse($("ca").value):null}catch(e){$("cm").innerHTML='<span class="bad">access is not valid JSON</span>';return}
  try{const r=await api("/admin/connections",{method:"POST",body:JSON.stringify({name:$("cn").value,kind:$("ck").value,access:a})});
   $("cm").innerHTML=`Key for <b>${esc(r.name)}</b>, shown once: <code>${esc(r.key)}</code>`;load()}catch(e){$("cm").innerHTML=`<span class="bad">${esc(e.message)}</span>`}}
async function rm(n){if(!confirm("Remove "+n+"? Its key stops working at once."))return;await api("/admin/connections/"+encodeURIComponent(n),{method:"DELETE"});load()}
async function takeKey(){const h=location.hash,c=h.startsWith("#code=");if(!c&&!h.startsWith("#key="))return false;const k=decodeURIComponent(h.slice(c?6:5));
  history.replaceState(null,"",location.pathname+"#projects");TRIED=true;try{await api("/admin/signin",{method:"POST",body:JSON.stringify(c?{code:k}:{key:k})})}catch(e){}return true}
addEventListener("hashchange",async()=>{(await takeKey())?load():show()});takeKey().then(load);
</script></body></html>"""
