"use strict";
const $ = id => document.getElementById(id);
const pretty = value => JSON.stringify(value, null, 2);
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const unique = prefix => `${prefix}-${Date.now().toString(36)}-${crypto.randomUUID().slice(0, 8)}`;
const history = [];
const inputs = new Map();
let selected = 1;
const methods = [
  {service:"accounts", method:"GET", path:"/health", name:"Проверка сервиса"},
  {service:"accounts", method:"GET", path:"/api/v1/accounts", name:"Список счетов"},
  {service:"accounts", method:"POST", path:"/api/v1/accounts", name:"Создать счёт", body:{external_id:unique("account-test-ui"),owner_reference:"customer-test-001",currency:"RUB",status:"active",allow_overdraft:false}},
  {service:"accounts", method:"GET", path:"/api/v1/accounts/{id}", name:"Получить счёт"},
  {service:"ledger", method:"GET", path:"/health", name:"Проверка сервиса"},
  {service:"ledger", method:"POST", path:"/internal/v1/opening-balances", name:"Начальный остаток", body:{account_id:1,amount_minor:100000,currency:"RUB",reference:unique("seed-ui")}},
  {service:"ledger", method:"POST", path:"/internal/v1/transfer-postings", name:"Создать проводку", hidden:true, body:{transfer_id:900001,source_account_id:1,destination_account_id:2,amount_minor:25000,currency:"RUB"}},
  {service:"ledger", method:"GET", path:"/internal/v1/transfer-postings/{id}", name:"Квитанция перевода"},
  {service:"ledger", method:"GET", path:"/api/v1/accounts/{id}/balance", name:"Остаток счёта"},
  {service:"ledger", method:"GET", path:"/api/v1/accounts/{id}/entries", name:"Проводки счёта"},
  {service:"transfers", method:"GET", path:"/health", name:"Проверка сервиса"},
  {service:"transfers", method:"POST", path:"/api/v1/transfers", name:"Создать перевод", key:true, body:{source_account_id:1,destination_account_id:2,amount_minor:25000,currency:"RUB"}},
  {service:"transfers", method:"GET", path:"/api/v1/transfers/{id}", name:"Получить перевод"},
  {service:"transfers", method:"GET", path:"/api/v1/transfers/{id}/audit", name:"Аудит статусов"},
  {service:"accounts", method:"PATCH", path:"/api/v1/accounts/{id}", name:"Изменить счёт", body:{status:"blocked"}},
  {service:"accounts", method:"DELETE", path:"/api/v1/accounts/{id}", name:"Удалить счёт (закрыть)"},
];
let transferKey = unique("transfer-ui");
try {
  const previous=JSON.parse(localStorage.getItem("fintech-api-last-transfer"));
  if(previous && typeof previous.key==="string" && previous.body && typeof previous.body==="object") {
    transferKey=previous.key;
    inputs.set(11,{id:"1",key:previous.key,body:pretty(previous.body)});
  }
} catch {}
$("idempotency-key").value=transferKey;

function message(text) { $("message").textContent=text; $("message").hidden=!text; }
function preserveInputs() {
  inputs.set(selected,{id:$("entity-id").value,key:$("idempotency-key").value,body:$("request-body").value});
}
function choose(index, preserve=true) {
  if(preserve) preserveInputs();
  selected=index;
  const m=methods[index], saved=inputs.get(index);
  $("endpoint").textContent=`${m.method} ${m.path}`;
  LabHints.attach($("endpoint"),LabHints.method(m.service,m.method,m.path));
  $("id-field").hidden=!m.path.includes("{id}");
  $("key-field").hidden=!m.key;
  $("body-field").hidden=!m.body;
  $("entity-id").value=saved?.id||"1";
  $("idempotency-key").value=saved?.key||transferKey;
  $("request-body").value=saved?.body||(m.body?pretty(m.body):"");
  document.querySelectorAll("nav button").forEach(button=>button.classList.toggle("active",Number(button.dataset.method)===index));
}
function renderResult(result) {
  $("response-status").textContent=`HTTP ${result.status||"нет ответа"} · ${result.ms} мс`;
  $("response-body").textContent=pretty(result.data);
  $("sent-request").textContent=pretty({service:result.service,method:result.method,path:result.path,headers:{"X-Correlation-ID":result.correlation,...(result.key?{"Idempotency-Key":result.key}:{})},...(result.body===null?{}:{body:result.body})});
}
function renderHistory() {
  $("history").innerHTML=history.map((r,i)=>`<tr><td>${escapeHTML(r.method)}</td><td>${escapeHTML(r.service+r.path)}</td><td>${r.status||"—"}</td><td>${r.ms} мс</td><td><button type="button" data-response="${i}">Ответ</button></td></tr>`).join("");
}
async function api(service, method, path, body=null, key=null, track=true) {
  const correlation=unique("req-ui");
  const headers={"X-Lab-UI":"1","X-Correlation-ID":correlation};
  if(body!==null) headers["Content-Type"]="application/json";
  if(key)headers["Idempotency-Key"]=key;
  const started=performance.now();
  let result;
  try {
    const r=await fetch(`/bridge/${service}${path}`,{method,headers,body:body===null?undefined:pretty(body),signal:AbortSignal.timeout(30000)});
    result={ok:r.ok,status:r.status,data:await r.json()};
  } catch {
    result={ok:false,status:0,data:{error:{code:"NO_RESPONSE",message:"Ответ не получен. При повторе перевода сохраните исходный Idempotency-Key."}}};
  }
  Object.assign(result,{service,method,path,body,key,correlation,ms:Math.round(performance.now()-started)});
  if(track) { history.unshift(result);history.splice(50);renderHistory();renderResult(result); }
  return result;
}
function requireOK(result) {
  if(!result.ok) throw new Error(result.data.error?.message||`HTTP ${result.status}`);
  return result.data;
}
async function health() {
  const results=await Promise.all(["accounts","ledger","transfers"].map(async service=>{
    const r=await api(service,"GET","/health",null,null,false);
    return `${service[0].toUpperCase()+service.slice(1)}: ${r.ok?"доступен":"недоступен"}`;
  }));
  $("health").textContent=results.join(" · ");
}
async function send() {
  preserveInputs();
  const m=methods[selected];
  let path=m.path,body=null;
  if(path.includes("{id}")) {
    const id=Number($("entity-id").value);
    if(!Number.isSafeInteger(id)||id<1) throw new Error("ID должен быть положительным целым числом.");
    path=path.replace("{id}",String(id));
  }
  if(m.body) {
    try {body=JSON.parse($("request-body").value);} catch {throw new Error("Неверный JSON в теле запроса.");}
    if(body===null||Array.isArray(body)||typeof body!=="object")throw new Error("Тело запроса должно быть JSON-объектом.");
  }
  const key=m.key?$("idempotency-key").value.trim():null;
  if(m.key&&!key)throw new Error("Укажите Idempotency-Key.");
  if(m.key) { try {localStorage.setItem("fintech-api-last-transfer",pretty({body,key}));}catch{} }
  message("");
  return api(m.service,m.method,path,body,key);
}
async function busy(button, action) {
  if(button.disabled)return;
  button.disabled=true;
  try {await action();}catch(error){message(error.message);}finally{button.disabled=false;}
}
$("methods").innerHTML=["accounts","ledger","transfers"].map(service=>`<h3>${service[0].toUpperCase()+service.slice(1)}</h3>${methods.map((m,i)=>m.service===service&&!m.hidden?`<button type="button" data-method="${i}"><span>${m.method}</span> ${escapeHTML(m.name)}</button>`:"").join("")}`).join("");
document.querySelectorAll("#methods [data-method]").forEach(button=>{
  const m=methods[Number(button.dataset.method)];
  LabHints.attach(button,LabHints.method(m.service,m.method,m.path));
});
document.querySelectorAll("#methods h3").forEach(heading=>LabHints.attach(heading,LabHints.service(heading.textContent.toLowerCase())));
$("methods").addEventListener("click",e=>{const button=e.target.closest("[data-method]");if(button)choose(Number(button.dataset.method));});
$("request-form").addEventListener("submit",e=>{e.preventDefault();busy($("send"),send);});
$("check-health").addEventListener("click",e=>busy(e.currentTarget,health));
$("history").addEventListener("click",e=>{const button=e.target.closest("[data-response]");if(button)renderResult(history[Number(button.dataset.response)]);});

async function demo() {
  message("");$("demo").hidden=false;$("demo-results").replaceChildren();
  const add=text=>{const item=document.createElement("li");item.textContent=text;$("demo-results").append(item);};
  const check=(condition,text)=>{if(!condition)throw new Error(text);};
  const prefix=unique("demo-ui");
  const account=async suffix=>requireOK(await api("accounts","POST","/api/v1/accounts",{external_id:`account-test-${prefix}-${suffix}`,owner_reference:`customer-test-${suffix}`,currency:"RUB"}));
  const a=await account("a"),b=await account("b");add(`Созданы счета #${a.id} и #${b.id}.`);
  requireOK(await api("ledger","POST","/internal/v1/opening-balances",{account_id:a.id,amount_minor:100000,currency:"RUB",reference:`seed-${prefix}`}));add(`Счёт #${a.id}: начислено 100000 копеек.`);
  const body={source_account_id:a.id,destination_account_id:b.id,amount_minor:25000,currency:"RUB"},key=`transfer-${prefix}`;
  inputs.set(11,{id:"1",key,body:pretty(body)});
  try {localStorage.setItem("fintech-api-last-transfer",pretty({body,key}));}catch{}
  const transfer=await api("transfers","POST","/api/v1/transfers",body,key);
  const t=requireOK(transfer);check(t.status==="completed",`Перевод #${t.id}: ${t.status}. Уточните его результат с исходным ключом.`);add(`Перевод #${t.id}: completed, сумма 25000 копеек.`);
  const pair=requireOK(await api("ledger","GET",`/internal/v1/transfer-postings/${t.id}`));
  check(pair.entries.length===2&&pair.entries.filter(e=>e.direction==="debit"&&e.amount_minor===25000&&e.currency==="RUB").length===1&&pair.entries.filter(e=>e.direction==="credit"&&e.amount_minor===25000&&e.currency==="RUB").length===1,"Ошибка двойной записи.");add("Проводки: debit 25000, credit 25000, валюта RUB.");
  const balances=async()=>Promise.all([a.id,b.id].map(async id=>requireOK(await api("ledger","GET",`/api/v1/accounts/${id}/balance`)).balance_minor));
  check(pretty(await balances())===pretty([75000,25000]),"Неверные остатки.");add(`Остатки: #${a.id} — 75000; #${b.id} — 25000 копеек.`);
  const repeated=requireOK(await api("transfers","POST","/api/v1/transfers",body,key));
  check(repeated.id===t.id&&pretty(await balances())===pretty([75000,25000]),"Повтор изменил ID или остатки.");add(`Повтор: тот же перевод #${t.id}, остатки не изменились.`);
  const conflict=await api("transfers","POST","/api/v1/transfers",{...body,amount_minor:25001},key);
  check(conflict.status===409,"Ожидался конфликт 409.");add("Другие параметры с прежним ключом: HTTP 409.");
  const before=requireOK(await api("ledger","GET",`/api/v1/accounts/${a.id}/entries`)).entries.length;
  const rejection=await api("transfers","POST","/api/v1/transfers",{...body,amount_minor:999999},`rejected-${prefix}`);
  const after=requireOK(await api("ledger","GET",`/api/v1/accounts/${a.id}/entries`)).entries.length;
  check(rejection.status===422&&rejection.data.error?.code==="INSUFFICIENT_FUNDS"&&before===after&&pretty(await balances())===pretty([75000,25000]),"Неверная обработка недостатка средств.");add("Недостаточно средств: HTTP 422, проводки и остатки не изменились.");
  choose(11,false);renderResult(transfer);
  message("Учебный сценарий выполнен. В форме оставлен исходный запрос: его можно отправить повторно.");
}
$("run-demo").addEventListener("click",e=>busy(e.currentTarget,demo));
choose(1,false);
Promise.all([health(),send()]).catch(error=>message(error.message));
