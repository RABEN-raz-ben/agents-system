"""Trusted standalone renderer for a managed application descriptor."""

from html import escape


def render(spec):
    locale = "he" if spec["locale"] == "he" else "en"
    title = escape(spec["title"], quote=True)
    return f"""<!doctype html>
<html lang="{locale}" dir="{'rtl' if locale == 'he' else 'ltr'}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="app.css"><script defer src="app.js"></script></head>
<body><header><div class="frame mast"><h1>{title}</h1><div id="account"></div></div></header>
<main class="frame" id="app"></main><p class="frame" id="message" role="status" aria-live="polite"></p>
<dialog id="dialog"></dialog></body></html>"""


CSS = """
*{box-sizing:border-box}
:root{color-scheme:light;--ink:#183b35;--muted:#52655f;--line:#cad7d0;--paper:#fbfcfa;--accent:#006650}
body{margin:0;background:#f1f4ef;color:var(--ink);font:1rem/1.5 "Atkinson Hyperlegible Next",Arial,sans-serif}
.frame{width:min(1080px,100% - 2rem);margin-inline:auto}
header{background:#163e36;color:white;border-bottom:4px solid #a4c4ad}
.mast,.heading,.buttons,.pager,.account{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.75rem}
.mast{min-height:5.5rem;padding-block:1rem}.mast h1{font:600 clamp(1.5rem,4vw,2.25rem)/1.15 Georgia,serif;margin:0}
main{padding-block:1.5rem}h1,h2,h3,p,td,th{overflow-wrap:anywhere}
h2{font:600 1.6rem/1.3 Georgia,serif;margin:0 0 .75rem}
.surface,dialog{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:clamp(1rem,3vw,1.5rem)}
.surface+.surface{margin-top:1rem}.login{max-width:28rem;margin:3rem auto}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(8rem,100%),1fr));gap:.75rem;margin:0}
.stats div{background:#edf3eb;padding:.85rem;border-radius:8px;min-width:0}
.stats dt{font-size:.9rem;color:var(--muted);overflow-wrap:anywhere}.stats dd{margin:0;font-size:1.65rem;font-weight:700}
form,.fields{display:grid;gap:1rem}label{display:grid;gap:.25rem;font-weight:600;min-width:0}
.filters{display:flex;flex-wrap:wrap;align-items:end;gap:.65rem;margin-block:1rem}.filters label{flex:1 1 9rem}
input,select,button{font:inherit;border-radius:6px;border:1px solid #8da599;padding:.45rem .65rem;background:white;color:var(--ink)}
input,select{width:100%;min-width:0}button{cursor:pointer;line-height:1.4}button:disabled{opacity:.65;cursor:default}
button.primary{background:var(--accent);border-color:var(--accent);color:white}button.danger{color:#952f2a}
:focus-visible{outline:3px solid #aa7219;outline-offset:2px}
table{width:100%;border-collapse:collapse;text-align:start;table-layout:fixed}
th,td{text-align:start;vertical-align:top;padding:.75rem .45rem;border-bottom:1px solid var(--line)}
th{font-size:.86rem;color:var(--muted)}td .buttons,.account,.buttons{justify-content:flex-start}
.pager{margin-top:1rem}.pager p{margin:0;color:var(--muted)}
.empty,#message{color:var(--muted)}dialog{width:min(30rem,calc(100% - 2rem));max-height:90vh;overflow:auto;color:var(--ink)}
dialog::backdrop{background:#132a235e}dialog .buttons{margin-top:.4rem}.error{color:#922d27}
@media(max-width:680px){
  .frame{width:calc(100% - 1.25rem)}.mast{min-height:4rem}main{padding-block:.75rem}
  table,tbody,tr,td{display:block}thead{position:absolute;clip-path:inset(100%);width:1px;height:1px;overflow:hidden}
  tbody tr{border-top:1px solid var(--line);padding-block:.5rem}td{border:0;padding:.25rem 0}
  td[data-field]::before{content:attr(data-label);display:block;color:var(--muted);font-size:.8rem}
  .filters>*{max-width:100%}
}
"""


JS = r"""
"use strict";
(() => {
  const $ = selector => document.querySelector(selector);
  const t = (en, he) => document.documentElement.lang === "he" ? he : en;
  const app = $("#app"), account = $("#account"), dialog = $("#dialog"), message = $("#message");
  let spec, role, csrf, busy = false, offset = 0, search = "", filters = {};
  const limit = 25;
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value !== false && value != null) node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children.flat(Infinity)) if (child != null) node.append(child);
    return node;
  }
  function handle(fn) {
    return async event => {
      event.preventDefault();
      if (busy) return;
      busy = true; message.textContent = "";
      try { await fn(); }
      catch (e) {
        if (e.status === 401 && role) login();
        const box = dialog.open ? dialog.querySelector('[role="status"]') : message;
        box.textContent = e.message; box.classList.add("error");
      } finally { busy = false; }
    };
  }
  function button(text, id, fn, cls) {
    const b = el("button", { type:"button", "data-action":id, class:cls }, text);
    b.addEventListener("click", handle(fn));
    return b;
  }
  const label = (text, input) => el("label", {}, text, input);
  const submit = (text, id) => el("button", { type:"submit", "data-action":id, class:"primary" }, text);
  async function api(path, method = "GET", data) {
    const headers = {};
    if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
    if (data !== undefined) headers["Content-Type"] = "application/json";
    const res = await fetch("api/" + path, {
      method, headers, credentials:"same-origin", cache:"no-store", redirect:"error",
      body:data === undefined ? undefined : JSON.stringify(data),
    });
    const value = res.status === 204 ? null : await res.json();
    if (!res.ok) {
      const error = new Error(res.status === 401 ? t("Sign-in failed or the session expired.", "הכניסה נכשלה או שתוקף ההפעלה פג.")
        : t("Request failed", "הבקשה נכשלה") + " (" + (value?.error || res.status) + ")");
      error.status = res.status; throw error;
    }
    return value;
  }
  function login() {
    role = csrf = spec = null; filters = {}; offset = 0; search = "";
    delete app.dataset.role; dialog.close(); dialog.replaceChildren(); account.replaceChildren();
    const select = el("select", { name:"role" }, el("option",{value:"editor"},t("Editor","עורך")),el("option",{value:"reader"},t("Reader","קורא")));
    const password = el("input", { type:"password", name:"password", autocomplete:"current-password", required:true });
    const form = el("form", {}, label(t("Role","תפקיד"),select),label(t("Password","סיסמה"),password),submit(t("Sign in","כניסה"),"login"));
    form.addEventListener("submit",handle(async () => {
      const entered = password.value; password.value = "";
      await signedIn(await api("login","POST",{role:select.value,password:entered}));
    }));
    app.replaceChildren(el("section",{class:"surface login"},el("h2",{},t("Sign in","כניסה")),form));
  }
  async function signedIn(session) {
    role = session.role; csrf = session.csrf; spec = await api("spec");
    await refresh();
    account.replaceChildren(el("div",{class:"account"},role === "editor" ? t("Editor","עורך") : t("Reader","קורא"),
      button(t("Sign out","יציאה"),"logout",async () => { await api("logout","POST",{}); login(); })));
  }
  function inputFor(field, value, filter = false) {
    const attrs = filter ? {"data-filter":field.key} : {name:field.key,required:field.required};
    let control;
    if (field.type === "choice") {
      control = el("select",attrs,el("option",{value:""},filter ? t("All","הכול") : "—"),
        field.options.map(option => el("option",{value:option},option)));
    } else {
      control = el("input",{...attrs, dir:"auto", type:field.type === "integer" ? "number" : field.type === "email" && !filter ? "email" : "text",
        step:field.type === "integer" ? "1" : null});
    }
    control.value = value == null ? "" : String(value);
    return control;
  }
  function modal(heading, body) {
    dialog.replaceChildren(el("h2",{id:"modal-title"},heading),body,el("p",{role:"status",class:"error"}));
    dialog.setAttribute("aria-labelledby","modal-title"); dialog.showModal();
  }
  function edit(record) {
    const inputs = new Map();
    const form = el("form",{"data-form":"record"});
    for (const field of spec.fields) {
      const input = inputFor(field,record ? record[field.key] : field.default);
      inputs.set(field.key,input); form.append(label(field.label,input));
    }
    form.append(el("div",{class:"buttons"},submit(t("Save","שמירה"),"save"),button(t("Cancel","ביטול"),"cancel",()=>dialog.close())));
    form.addEventListener("submit",handle(async () => {
      const values = {};
      for (const field of spec.fields) {
        const input = inputs.get(field.key);
        values[field.key] = input.value === "" ? null : field.type === "integer" ? Number(input.value) : input.value;
      }
      await api(record ? "records/"+encodeURIComponent(record.id) : "records",record ? "PATCH" : "POST",values);
      dialog.close(); await refresh();
    }));
    modal((record ? t("Edit","עריכת") : t("Add","הוספת"))+" "+spec.singular,form);
  }
  function remove(record) {
    const name = record[spec.fields[0].key] ?? record.id;
    modal(t("Delete","מחיקת")+" "+spec.singular,el("section",{},
      el("p",{dir:"auto"},t("Delete this record?","למחוק את הרשומה?")," ",String(name)),
      el("div",{class:"buttons"},button(t("Delete record","מחיקת הרשומה"),"confirm-delete",async () => {
        await api("records/"+encodeURIComponent(record.id),"DELETE",{});dialog.close();await refresh();
      },"danger"),button(t("Cancel","ביטול"),"cancel",()=>dialog.close()))));
  }
  function dashboard(data) {
    const stat = (name,count,attrs={}) => el("div",{},el("dt",{},name),el("dd",attrs,String(count)));
    return el("section",{class:"surface"},el("h2",{},t("Overview","סקירה כללית")),el("dl",{class:"stats"},
      stat(t("Total records","סך הרשומות"),data.total,{"data-total":""}),
      data.groups.map(g=>stat(g.value ?? t("Unspecified","לא צוין"),g.count,{"data-group":g.value ?? ""}))));
  }
  function listView(records) {
    const picker = el("form",{class:"filters"});
    const query = el("input",{name:"search",type:"search",value:search,dir:"auto"});
    if (spec.search.length) picker.append(label(t("Search","חיפוש"),query));
    const options = [];
    for (const key of spec.filters) {
      const field = spec.fields.find(f=>f.key===key), control = inputFor(field,Object.hasOwn(filters,key) ? filters[key] : null,true);
      picker.append(label(field.label,control));options.push([key,control]);
    }
    if (spec.search.length || options.length) picker.append(submit(t("Apply filters","החלת סינון"),"apply-filters"));
    picker.addEventListener("submit",handle(async()=>{
      search=query.value.trim();filters=Object.fromEntries(options.filter(([,v])=>v.value!=="").map(([k,v])=>[k,v.value]));
      offset=0;await refresh();
    }));
    const rows = records.items.map(row=>el("tr",{"data-record-id":row.id},
      spec.fields.map(f=>el("td",{class:"record-value","data-field":f.key,"data-label":f.label},el("bdi",{dir:"auto"},String(row[f.key] ?? "—")))),
      role === "editor" ? el("td",{},el("div",{class:"buttons"},button(t("Edit","עריכה"),"edit",()=>edit(row)),button(t("Delete","מחיקה"),"delete",()=>remove(row),"danger"))) : null));
    const table = el("table",{},el("thead",{},el("tr",{},spec.fields.map(f=>el("th",{scope:"col"},f.label)),
      role === "editor" ? el("th",{scope:"col"},t("Actions","פעולות")) : null)),el("tbody",{},rows));
    const previous = button(t("Previous","הקודם"),"previous",async()=>{offset=Math.max(0,offset-limit);await refresh();});
    const next = button(t("Next","הבא"),"next",async()=>{offset+=limit;await refresh();});
    previous.disabled=offset===0; next.disabled=offset+limit>=records.total;
    return el("section",{class:"surface"},el("div",{class:"heading"},el("h2",{},spec.plural),
      role==="editor" ? button(t("Add","הוספת")+" "+spec.singular,"create",()=>edit(null),"primary") : null),
      picker,rows.length ? table : el("p",{class:"empty"},t("No matching records","לא נמצאו רשומות")),
      records.total>limit ? el("div",{class:"pager"},previous,el("p",{},String(offset+1)+"–"+String(offset+rows.length)+" / "+String(records.total)),next) : null);
  }
  async function refresh() {
    const params = new URLSearchParams({limit:String(limit),offset:String(offset)});
    if(search) params.set("search",search);
    for(const [name,value] of Object.entries(filters)) params.set("filter."+name,value);
    const [data,records]=await Promise.all([api("dashboard"),api("records?"+params)]);
    if(offset>0 && !records.items.length){offset=Math.max(0,Math.floor((records.total-1)/limit)*limit);return refresh();}
    app.replaceChildren(dashboard(data),listView(records)); app.dataset.role=role;
  }
  api("session").then(session=>session.role ? signedIn(session) : login()).catch(e=>{login();message.textContent=e.message;});
})();
"""
