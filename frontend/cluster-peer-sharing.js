import { api, t } from "./app.js";
import { actions, el, field, panel } from "./dom.js";

export function shareLocalRecord(localProject, project, signal, stage, onStaged) {
  const type=el("select",{"aria-label":t("Local record type","סוג רשומה מקומית")},
    el("option",{value:"note"},t("Local project note","הערת פרויקט מקומית")),
    el("option",{value:"evaluation"},t("Local evaluation receipt","תוצאת הערכה מקומית")));
  const run=el("input",{maxlength:32,pattern:"[a-f0-9]{32}",autocomplete:"off"});
  const selector=el("select",{"aria-label":t("Shared local note","הערה מקומית המיועדת לשיתוף")});
  const preview=el("div");
  const noteField=field(t("Shared local note","הערה מקומית המיועדת לשיתוף"),selector);
  const runField=field(t("Evaluation run identifier","מזהה הרצת ההערכה"),run);
  const confirm=el("input",{type:"checkbox",required:true});
  const submit=el("button",{type:"submit",class:"primary"},t("Queue record for sync","הוספת רשומה לתור הסנכרון"));
  const status=el("p",{role:"status"});
  const notes=new Map();
  let loaded=false;
  let submitting=false;

  function renderPreview() {
    const note=notes.get(selector.value);
    preview.replaceChildren(...(type.value==="note" && note
      ? [el("pre",{class:"break",dir:"auto"},note.content)] : []));
    confirm.checked=false;
  }

  function toggle() {
    const isNote=type.value==="note";
    noteField.hidden=!isNote;
    selector.disabled=!isNote || !notes.size;
    selector.required=isNote;
    runField.hidden=isNote;
    run.disabled=isNote;
    run.required=!isNote;
    submit.disabled=submitting || (isNote && !notes.size);
    renderPreview();
  }

  const form=el("form",{class:"form stack",onsubmit:async event=>{
    event.preventDefault();
    if (submit.disabled) return;
    submitting=true;
    submit.disabled=true;
    const isNote=type.value==="note";
    try {
      await stage(isNote ? "local-note" : "local-evaluation",
        isNote ? {local_project:localProject,note_id:selector.value,expected_version:0} : {run_id:run.value});
      if (!signal.aborted && form.isConnected) {
        confirm.checked=false;
        await onStaged();
      }
    } catch {
      if (!signal.aborted && form.isConnected) status.textContent=t("The record could not be queued. Check the selection and sharing permissions.",
        "לא ניתן להוסיף את הרשומה לתור. יש לבדוק את הבחירה ואת הרשאות השיתוף.");
    } finally {
      submitting=false;
      if (!signal.aborted && form.isConnected) toggle();
    }
  }},
  el("p",{},t("Destination project","פרויקט יעד")," · ",el("bdi",{},project)),
  field(t("Local record type","סוג רשומה מקומית"),type),
  el("div",{},el("p",{class:"muted"},t("Local project","פרויקט מקומי")," · ",el("bdi",{},localProject)),noteField),
  runField,preview,field(t("Approve sharing this record for review.","אישור שיתוף הרשומה לבדיקה."),confirm),
  actions(submit),status);
  const details=el("details",{class:"note",ontoggle:async event=>{
    if (loaded || !event.currentTarget.open) return;
    loaded=true;
    try {
      const records=await api("projects/"+encodeURIComponent(localProject)+"/knowledge?limit=100","GET",undefined,signal,{localErrors:true});
      if (signal.aborted || !form.isConnected) return;
      const eligible=records.filter(note=>note.scope==="shared" && note.kind==="note");
      for (const note of eligible) notes.set(note.id,note);
      selector.replaceChildren(...eligible.map(note=>el("option",{value:note.id},note.title)));
      if (!eligible.length) status.textContent=t("This local project has no shared notes.","בפרויקט המקומי אין הערות משותפות.");
      toggle();
    } catch {
      if (!signal.aborted && form.isConnected) status.textContent=t("Local notes could not be loaded.","לא ניתן לטעון את ההערות המקומיות.");
    }
  }},el("summary",{},t("Share a local record","שיתוף רשומה מקומית")),form);
  type.addEventListener("change",toggle);
  selector.addEventListener("change",renderPreview);
  toggle();
  return panel(t("Local records","רשומות מקומיות"),details);
}
