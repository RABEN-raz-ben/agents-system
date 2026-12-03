import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";

const identifier = () => el("input", {
  required:true, maxlength:64, pattern:"[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}", autocomplete:"off",
});
const permissionsText = value => {
  const labels = {
    read:t("Read shared records","קריאת רשומות משותפות"),
    submit:t("Submit tasks","שליחת משימות"),
    share:t("Share records","שיתוף רשומות"),
  };
  return ["read",...value.filter(permission=>permission!=="read")]
    .map(permission=>labels[permission]).filter(Boolean).join(" · ");
};
const moment = value => value ? new Date(value).toLocaleString(document.documentElement.lang) : "—";

export function clusterInvitations(project, signal, refreshCluster, {hosted=false}={}) {
  const member = identifier();
  const worker = identifier();
  const projectIds = el("input",{required:true,value:project,maxlength:800,autocomplete:"off"});
  const submitTasks = el("input",{type:"checkbox"});
  const share = el("input",{type:"checkbox"});
  const prompt = el("input",{type:"checkbox",checked:true});
  const evaluation = el("input",{type:"checkbox",checked:true});
  const workflow = el("input",{type:"checkbox"});
  const learning = el("input",{type:"checkbox"});
  const submit = el("button",{type:"submit",class:"primary"},t("Create invitation","יצירת הזמנה"));
  const invitation = el("div",{class:"stack"});
  const members = el("div",{class:"stack"});
  const status = el("p",{role:"status","aria-live":"polite"});
  let expiryTimer;
  let revision = 0;

  const request = (path,method="GET",body) => api("cluster/"+path,method,body,signal,{localErrors:true});
  function hideInvitation() {
    clearTimeout(expiryTimer);
    invitation.replaceChildren();
  }

  function showInvitation(value) {
    const secret = el("input",{type:"password",value:value.code,readonly:true,autocomplete:"off",spellcheck:"false",
      "aria-label":t("Invitation code","קוד הזמנה")});
    const actionStatus = el("span",{role:"status"});
    const reveal = button(t("Show invitation code","הצגת קוד ההזמנה"),()=>{
      const showing = secret.type==="password";
      secret.type=showing ? "text" : "password";
      reveal.textContent=showing ? t("Mask invitation code","מיסוך קוד ההזמנה") : t("Show invitation code","הצגת קוד ההזמנה");
    });
    invitation.replaceChildren(
      facts([[t("Coordinator URL","כתובת המתאם"),window.location.origin],
        [t("Cluster identifier","מזהה האשכול"),value.cluster_id],
        [t("Expires","תוקף ההזמנה"),moment(value.expires_at)]]),
      ["127.0.0.1","localhost","[::1]"].includes(window.location.hostname) &&
        el("p",{class:"muted"},t("On another computer, use the coordinator’s configured HTTPS URL.",
          "במחשב אחר יש להשתמש בכתובת ה־HTTPS שהוגדרה למתאם.")),
      field(t("Invitation code","קוד הזמנה"),secret),
      actions(reveal,button(t("Copy invitation code","העתקת קוד ההזמנה"),async()=>{
        try {
          await navigator.clipboard.writeText(secret.value);
          actionStatus.textContent=t("Invitation copied.","ההזמנה הועתקה.");
        } catch {
          if (secret.type==="password") reveal.click();
          secret.focus();
          secret.select();
        }
      }),button(t("Hide invitation","הסתרת ההזמנה"),hideInvitation),actionStatus),
    );
    const expiry = Date.parse(value.expires_at);
    if (Number.isFinite(expiry)) {
      expiryTimer=setTimeout(()=>{
        hideInvitation();
        status.textContent=t("The invitation expired.","תוקף ההזמנה פג.");
      },Math.max(0,Math.min(2147483647,expiry-Date.now())));
    }
    invitation.scrollIntoView({block:"nearest"});
  }

  const invitationForm = el("form",{class:"form stack",onsubmit:async event=>{
    event.preventDefault();
    const projects = [...new Set(projectIds.value.split(",").map(value=>value.trim()).filter(Boolean))];
    const kinds = [prompt.checked && "prompt",evaluation.checked && "evaluation",hosted && workflow.checked && "workflow",
      learning.checked && "learning"].filter(Boolean);
    if (!projects.length || !kinds.length) {
      status.textContent=t("Choose a project and a worker task type.","יש לבחור פרויקט וסוג משימה למחשב.");
      return;
    }
    if (submit.disabled) return;
    submit.disabled=true;
    hideInvitation();
    const permissions=[submitTasks.checked && "submit",share.checked && "share"].filter(Boolean);
    try {
      const issued=await request("invitations","POST",{
        member_id:member.value.trim(),worker_id:worker.value.trim(),projects,permissions,kinds,max_parallel:1,max_tokens:12000,
      });
      if (signal.aborted) return;
      event.target.reset();
      status.textContent=t("Invitation created.","ההזמנה נוצרה.");
      showInvitation(issued);
      loadMembers();
    } catch {
      if (!signal.aborted) status.textContent=t("The invitation could not be created. Check the identifiers and project grants.",
        "יצירת ההזמנה נכשלה. יש לבדוק את המזהים ואת הרשאות הפרויקט.");
    } finally {
      if (!signal.aborted) submit.disabled=false;
    }
  }},
  field(t("Member identifier","מזהה משתמש"),member),field(t("Invited computer identifier","מזהה המחשב המוזמן"),worker),
  field(t("Project identifiers, separated by commas","מזהי פרויקטים מופרדים בפסיקים"),projectIds),
  el("fieldset",{},el("legend",{},t("Member permissions","הרשאות המשתמש")),
    field(t("Submit tasks","שליחת משימות"),submitTasks),field(t("Share records for review","שיתוף רשומות לבדיקה"),share)),
  el("fieldset",{},el("legend",{},t("Worker capabilities","יכולות המחשב")),
    field(t("Model tasks","משימות מודל"),prompt),field(t("Evaluations","הערכות"),evaluation),
    hosted && field(t("Relay workflows","תהליכי עבודה של Relay"),workflow),
    field(t("Learning experiments","ניסויי למידה"),learning)),
  actions(submit));

  async function loadMembers() {
    const current = ++revision;
    try {
      const data = await request("members");
      if (signal.aborted || current!==revision) return;
      const rows=data.members || [];
      members.replaceChildren(...(rows.length ? rows.map(memberCard)
        : [el("p",{class:"muted"},t("No joined members.","אין משתמשים שהצטרפו."))]));
    } catch {
      if (!signal.aborted && current===revision) members.replaceChildren(el("p",{class:"muted"},
        t("Members could not be loaded.","לא ניתן לטעון את המשתמשים.")));
    }
  }

  function memberCard(row) {
    const id=row.member_id || row.id;
    const revoked=row.active===false || Boolean(row.revoked_at);
    const confirm=el("input",{type:"checkbox",required:true});
    const revoke=el("button",{type:"submit"},t("Revoke member","ביטול גישת משתמש"));
    return el("details",{class:"note"},el("summary",{},el("bdi",{},id)," · ",
      revoked ? t("Revoked","הגישה בוטלה") : t("Joined","הצטרף")),
      facts([[t("Worker","מחשב"),row.worker_id],[t("Projects","פרויקטים"),(row.projects || []).join(", ")],
        [t("Permissions","הרשאות"),permissionsText(row.permissions || [])]]),
      !revoked && el("form",{class:"form stack",onsubmit:async event=>{
        event.preventDefault();
        if (revoke.disabled) return;
        revoke.disabled=true;
        try {
          await request("members/"+encodeURIComponent(id)+"/revoke","POST");
          if (signal.aborted) return;
          status.textContent=t("Member access revoked.","גישת המשתמש בוטלה.");
          loadMembers();
          refreshCluster({quiet:true});
        } catch {
          if (!signal.aborted) status.textContent=t("Member access could not be revoked.","לא ניתן לבטל את גישת המשתמש.");
        } finally {
          if (!signal.aborted) revoke.disabled=false;
        }
      }},field(t("Revoke this member and their worker.","ביטול הגישה למשתמש ולמחשב שלו."),confirm),actions(revoke)));
  }

  signal.addEventListener("abort",hideInvitation,{once:true});
  loadMembers();
  return panel(t("Join the shared cluster","הצטרפות לאשכול המשותף"),
    el("details",{class:"note"},el("summary",{},t("Invite a member and computer","הזמנת משתמש ומחשב")),
      invitationForm,invitation),status,
    el("details",{class:"note"},el("summary",{},t("Members","משתמשים")),members,
      actions(button(t("Refresh members","רענון משתמשים"),loadMembers))));
}
