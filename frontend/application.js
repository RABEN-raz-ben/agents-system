import { reportError } from "./error-report.js";
import { actions, brokerLink, button, el, facts } from "./dom.js";
import { t } from "./app.js";
import { engineeringRequest } from "./engineering.js";

function applicationLink(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (url.protocol === "http:" && url.hostname === "127.0.0.1" && url.port &&
        !url.username && !url.password && !url.search && !url.hash &&
        /^\/[a-zA-Z0-9_-]{22,64}\/$/.test(url.pathname))
      return el("a", { href:url.href, target:"_blank", rel:"noopener noreferrer", referrerpolicy:"no-referrer" },
        t("Open private application", "פתיחת היישום הפרטי"));
  } catch {}
  return null;
}

export function managedApplication(project, admin, signal) {
  const detail = el("div", { class:"stack" }), review = el("div", { class:"stack" });
  const outcome = el("div", { class:"stack" }), notice = el("p", { role:"status" });
  const call = (endpoint, op, args = {}, token) =>
    engineeringRequest(project, endpoint, "application." + op, args, signal, token);
  let busy = false;
  function control(text, fn, cls) {
    return button(text, async () => {
      if (busy || signal.aborted) return;
      busy = true; notice.textContent = t("Working…", "הפעולה מתבצעת…");
      try { await fn(); notice.textContent = ""; }
      catch (e) { if (!signal.aborted) { reportError(e, "Application control"); notice.textContent = e.message; } }
      finally { busy = false; }
    }, cls);
  }
  const names = {
    adopt:t("Adopt candidate", "החלת ההצעה"), start:t("Start application", "הפעלת היישום"),
    stop:t("Stop application", "עצירת היישום"), restart:t("Restart application", "הפעלה מחדש"),
    access:t("Show application access", "הצגת פרטי גישה ליישום"),
  };
  async function prepare(op, args, snapshot) {
    outcome.replaceChildren();
    const challenge = await call("approval", op, args);
    if (challenge.project !== project || challenge.operation !== "application." + op ||
        Object.keys(challenge.arguments ?? {}).length !== Object.keys(args).length ||
        Object.keys(args).some(key => args[key] !== challenge.arguments[key]) ||
        !/^[0-9a-f]{64}$/.test(challenge.approval)) throw Error(t("Approval scope changed.", "היקף האישור השתנה."));
    const current = challenge.review;
    const matches = op === "adopt"
      ? current?.candidate_revision === args.candidate_revision && current?.base_revision === args.base_revision
      : current?.revision === snapshot.revision && current?.instance_id === snapshot.instance_id && current?.status === snapshot.status;
    if (!matches) throw Error(t("The application changed. Inspect it again.", "מצב היישום השתנה. יש לבדוק אותו שוב."));
    const revision = op === "adopt" ? current.candidate_revision : current.revision;
    const confirm = control(t("Confirm", "אישור") + " · " + names[op], async () => {
      const token = challenge.approval;
      confirm.disabled = true;
      const result = await call("actions", op, args, token);
      await refresh();
      if (op === "access") {
        const privateView = el("section", { class:"stack" }, applicationLink(result.url));
        const passwords = [];
        for (const role of ["editor", "reader"]) {
          const input = el("input", { type:"password", readonly:true, autocomplete:"off", dir:"ltr" });
          input.value = result.credentials[role];
          passwords.push(input);
          privateView.append(el("label",{},role === "editor" ? t("Editor password","סיסמת עורך") : t("Reader password","סיסמת קורא"),input));
        }
        const reveal = el("input",{type:"checkbox",onchange:event=>{
          for (const input of passwords) input.type = event.target.checked ? "text" : "password";
        }});
        privateView.append(el("label",{},reveal,t("Reveal passwords","הצגת הסיסמאות")));
        privateView.append(control(t("Hide access details", "הסתרת פרטי הגישה"), () => outcome.replaceChildren()));
        outcome.replaceChildren(privateView);
      } else if (result.url) {
        const link = applicationLink(result.url); if (link) outcome.append(link);
      }
    },"primary");
    review.replaceChildren(facts([[t("Operation","פעולה"),names[op]], [t("Project","פרויקט"),project],
      [t("Revision","גרסה"),revision ?? "—"]]), actions(confirm,control(t("Cancel","ביטול"),()=>review.replaceChildren())));
  }
  async function refresh() {
    review.replaceChildren(); outcome.replaceChildren(); detail.replaceChildren();
    const state = await call("actions","inspect");
    const running = state.status === "running";
    detail.append(facts([[t("Application","יישום"),state.spec?.title], [t("Revision","גרסה"),state.revision],
      [t("Service","שירות"),running ? t("Running","פועל") : t("Stopped","עצור")]]));
    for (const candidate of state.candidates ?? []) {
      const {base_revision,candidate_revision} = candidate;
      const args = {base_revision,candidate_revision};
      detail.append(el("section",{class:"note"},
        facts([[t("Candidate revision","גרסת ההצעה"),candidate_revision],[t("Base revision","גרסת בסיס"),base_revision]]),
        control(t("Review application candidate","סקירת הצעת היישום"),async()=>{
          const checked = await call("actions","review",args);
          if (checked.candidate_revision !== candidate_revision || checked.base_revision !== base_revision)
            throw Error(t("The candidate revision changed.","גרסת ההצעה השתנתה."));
          outcome.replaceChildren();
          review.replaceChildren(el("h4",{dir:"auto"},checked.spec.title),
            el("pre",{class:"report",dir:"auto"},JSON.stringify(checked.spec,null,2)),
            el("h4",{},t("Verification receipt","תוצאת האימות")),
            el("pre",{class:"report",dir:"ltr"},JSON.stringify(checked.tests,null,2)));
          if (admin && base_revision === state.revision) {
            if (running) review.append(el("p",{},t("Stop the application to adopt this revision.","יש לעצור את היישום כדי להחיל את הגרסה.")));
            else review.append(control(names.adopt,()=>prepare("adopt",args,state)));
          }
        })));
    }
    const buttons = [];
    if (state.revision && admin) {
      const ops = running ? ["stop","restart","access"] : ["start"];
      for (const op of ops) buttons.push(control(names[op], () =>
        prepare(op,["start","restart"].includes(op) ? {revision:state.revision} : {},state)));
    }
    if (state.revision) {
      buttons.push(control(t("Check service health", "בדיקת תקינות השירות"), async () => {
        const result = await call("actions","status");
        outcome.replaceChildren(facts([[t("Service health","תקינות השירות"),result.health],
          [t("Revision","גרסה"),result.revision]]));
      }));
      buttons.push(control(t("Export application", "ייצוא היישום"), async () => {
        const result = await call("actions","export",{revision:state.revision});
        const link = brokerLink(result.delivery?.download_url,"d",t("Download application ZIP","הורדת היישום כ־ZIP"));
        if (link) outcome.replaceChildren(facts([[t("Release ID","מזהה מהדורה"),result.release_id],
          [t("ZIP SHA-256","חתימת ZIP SHA-256"),result.delivery.sha256]]), link);
      }));
      buttons.push(control(t("View lifecycle log","הצגת יומן השירות"),async()=>{
        const data = await call("actions","logs");
        outcome.replaceChildren(el("ul",{},data.events.map(item => el("li",{dir:"auto"},item.at," · ",item.event," · ",item.revision))));
      }));
    }
    detail.append(actions(...buttons));
  }
  return el("details",{class:"panel conversation-create"},el("summary",{},t("Managed application","יישום מנוהל")),
    actions(control(t("Inspect application","בדיקת היישום"),refresh)), notice, detail, review, outcome);
}
