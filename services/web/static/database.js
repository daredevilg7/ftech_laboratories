"use strict";
const $ = id => document.getElementById(id);
const state = {source:null, tables:[], table:null, offset:0, limit:50, total:0};
const headers = {"X-Lab-UI":"1"};

function message(text) { $("message").hidden=!text;$("message").textContent=text; }
async function request(url, options={}) {
  const response=await fetch(url,{...options,headers,signal:AbortSignal.timeout(30000)});
  const result=await response.json();
  if(!response.ok)throw new Error(result.error?.message||`HTTP ${response.status}`);
  return result;
}
function base() {
  if(!state.source)throw new Error("Сначала выберите базу");
  return state.source.kind==="live"?`/bridge/${state.source.service}/internal/v1/database`:`/database/files/${state.source.id}`;
}
function sourceLabel() {
  $("source-info").textContent=state.source.kind==="live"?`Источник: ${state.source.service}. Данные работающего сервиса, только чтение.`:`Файл: ${state.source.filename}. Копия на момент выбора, только чтение.`;
}
function updatePager() {
  $("previous").disabled=state.offset===0||!state.table;
  $("next").disabled=!state.table||state.offset+state.limit>=state.total;
  $("download").disabled=state.source?.kind!=="live";
}
async function busy(action) {
  document.querySelectorAll("button").forEach(button=>button.disabled=true);
  try {await action();message("");}catch(error){message(error.message||"Не удалось получить данные");}
  finally {document.querySelectorAll("button").forEach(button=>button.disabled=false);updatePager();}
}
function drawTables() {
  $("tables").replaceChildren();
  const title=document.createElement("h3");title.textContent="Таблицы";$("tables").append(title);
  state.tables.forEach(table=>{
    const button=document.createElement("button");button.type="button";button.textContent=`${table.name} (${table.row_count})`;
    LabHints.attach(button,LabHints.table(table.name));
    button.classList.toggle("active",state.table===table.name);
    button.addEventListener("click",()=>busy(async()=>{state.table=table.name;state.offset=0;await loadRows();}));
    $("tables").append(button);
  });
}
function cell(tag, value) {const el=document.createElement(tag);el.textContent=value;return el;}
async function loadRows() {
  const result=await request(`${base()}/tables/${encodeURIComponent(state.table)}?limit=${state.limit}&offset=${state.offset}`);
  state.total=result.total;
  $("table-title").textContent=result.table;
  LabHints.attach($("table-title"),LabHints.table(result.table));
  const head=document.createElement("tr");
  result.columns.forEach(column=>{
    const header=cell("th",column.name);
    LabHints.attach(header,LabHints.column(result.table,column.name));
    head.append(header);
  });
  $("data-table").tHead.replaceChildren(head);
  const rows=result.rows.map(values=>{
    const row=document.createElement("tr");
    values.forEach(value=>{const item=cell("td",value===null?"NULL":String(value));if(value===null)item.className="null";row.append(item);});return row;
  });
  if(!rows.length){const row=document.createElement("tr"),empty=cell("td","Нет записей");empty.colSpan=result.columns.length;row.append(empty);rows.push(row);}
  $("data-table").tBodies[0].replaceChildren(...rows);
  $("schema-table").tBodies[0].replaceChildren(...result.columns.map(column=>{
    const row=document.createElement("tr");[column.name,column.type||"—",column.not_null?"да":"нет",column.primary_key?"да":"нет"].forEach((value,index)=>{
      const item=cell("td",value);
      if(index===0)LabHints.attach(item,LabHints.column(result.table,column.name));
      row.append(item);
    });return row;
  }));
  $("row-count").textContent=result.total?`Строки ${result.offset+1}–${Math.min(result.offset+result.limit,result.total)} из ${result.total}`:"Строк: 0";
  drawTables();updatePager();
}
async function setSource(source, tables) {
  state.source=source;state.tables=tables;state.offset=0;
  state.table=tables.some(t=>t.name==="entries")?"entries":tables[0]?.name||null;
  sourceLabel();drawTables();
  if(state.table)await loadRows();
  else {$("table-title").textContent="Таблиц нет";$("data-table").tHead.replaceChildren();$("data-table").tBodies[0].replaceChildren();$("schema-table").tBodies[0].replaceChildren();$("row-count").textContent="Строк: 0";state.total=0;}
}
async function openLive() {
  const service=$("live-source").value;
  const result=await request(`/bridge/${service}/internal/v1/database/tables`);
  await setSource({kind:"live",service},result.tables);
}
$("live-form").addEventListener("submit",e=>{e.preventDefault();busy(openLive);});
$("file-form").addEventListener("submit",e=>{
  e.preventDefault();
  busy(async()=>{
    const data=new FormData();
    const files=[...$("database-file").files];
    if(!files.length)throw new Error("Выберите SQLite-файл");
    if(files.reduce((sum,f)=>sum+f.size,0)>32*1024*1024-8192)throw new Error("Размер выбранных файлов должен быть менее 32 МиБ");
    files.forEach(file=>data.append("files",file));
    const result=await request("/database/files",{method:"POST",body:data});
    await setSource({kind:"file",id:result.id,filename:result.filename},result.tables);
  });
});
$("refresh").addEventListener("click",()=>busy(async()=>{
  const result=await request(`${base()}/tables`);state.tables=result.tables;
  if(!state.tables.some(t=>t.name===state.table)){await setSource(state.source,state.tables);return;}
  const selected=state.tables.find(t=>t.name===state.table);
  if(state.offset>=selected.row_count)state.offset=0;
  await loadRows();
}));
$("previous").addEventListener("click",()=>busy(async()=>{state.offset=Math.max(0,state.offset-state.limit);await loadRows();}));
$("next").addEventListener("click",()=>busy(async()=>{state.offset+=state.limit;await loadRows();}));
$("download").addEventListener("click",()=>busy(async()=>{
  if(state.source?.kind!=="live")return;
  const response=await fetch(`/bridge/${state.source.service}/internal/v1/database/snapshot`,{headers,signal:AbortSignal.timeout(30000)});
  if(!response.ok){const result=await response.json();throw new Error(result.error?.message||"Не удалось скачать снимок");}
  const url=URL.createObjectURL(await response.blob());
  const link=document.createElement("a");link.href=url;link.download=`${state.source.service}.db`;document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}));
busy(openLive);
