import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";

const pathFor = id => "cluster/users/"+encodeURIComponent(id);
const permissionNames = {
  read:["Read","קריאה"],submit:["Submit tasks","שליחת משימות"],share:["Share for review","שיתוף לבדיקה"],
};
const permissionName = value => Object.hasOwn(permissionNames,value) ? t(...permissionNames[value]) : value;

function grantFields(projects,permissions=[]) {
  const projectIds=el("input",{required:true,value:projects.join(", "),maxlength:800,dir:"ltr",autocomplete:"off"});
  const controls=["submit","share"].map(value=>[value,el("input",{type:"checkbox",checked:permissions.includes(value)})]);
  return {
    fields:[
      field(t("Project identifiers, separated by commas","מזהי פרויקטים מופרדים בפסיקים"),projectIds),
      el("fieldset",{},el("legend",{},t("Additional permissions","הרשאות נוספות")),
        controls.map(([name,control])=>field(permissionName(name),control))),
    ],
    values:()=>({
      projects:[...new Set(projectIds.value.split(",").map(value=>value.trim()).filter(Boolean))],
      permissions:controls.filter(([,control])=>control.checked).map(([value])=>value),
    }),
  };
}

export function clusterUsers(project,signal) {
  const list=el("div",{class:"stack"});
  const secret=el("div",{class:"stack"});
  const status=el("p",{role:"status"});
  const request=(path,method="GET",data)=>api(path,method,data,signal,{localErrors:true});
  const refresh=button(t("Refresh browser users","רענון משתמשי האתר"),load);
  const userId=el("input",{required:true,dir:"ltr",maxlength:64,pattern:"[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}",
    autocomplete:"off",spellcheck:"false"});
  const grants=grantFields([project]);
  const create=el("button",{type:"submit",class:"primary"},t("Create browser user","יצירת משתמש באתר"));

  function showToken(user) {
    const key=el("input",{type:"password",readonly:true,dir:"ltr",value:user.token,autocomplete:"off",spellcheck:"false"});
    const clipboard=el("span",{role:"status"});
    const reveal=button(t("Show key","הצגת מפתח"),()=>{
      key.type=key.type==="password" ? "text" : "password";
      reveal.textContent=key.type==="password" ? t("Show key","הצגת מפתח") : t("Mask key","מיסוך המפתח");
    });
    secret.replaceChildren(el("p",{},el("bdi",{},user.id)," · ",t("This key is shown once.","המפתח מוצג פעם אחת.")),
      field(t("Browser sign-in key","מפתח כניסה לאתר"),key),
      actions(reveal,button(t("Copy key","העתקת מפתח"),async()=>{
        try {
          await navigator.clipboard.writeText(key.value);
          clipboard.textContent=t("Copied","הועתק");
        } catch {
          if (key.type==="password") reveal.click();
          key.select();
        }
      }),button(t("Hide key","הסתרת מפתח"),()=>secret.replaceChildren()),clipboard));
    secret.scrollIntoView({block:"nearest"});
  }

  async function modify(control,path,method,body,onSuccess) {
    if (control.disabled || signal.aborted) return;
    control.disabled=true;
    status.textContent="";
    try {
      const result=await request(path,method,body);
      if (signal.aborted) return;
      onSuccess(result);
      await load();
    } catch (error) {
      if (!signal.aborted) status.textContent=error.status===409 ?
        t("The user or project configuration conflicts with an existing record.",
          "הגדרת המשתמש או הפרויקט מתנגשת עם רשומה קיימת.") :
        t("The coordinator rejected the user change.","המתאם דחה את שינוי המשתמש.");
    } finally { if (!signal.aborted) control.disabled=false; }
  }

  function userCard(row) {
    const revoked=Boolean(row.revoked_at);
    const grants=grantFields(row.projects,row.permissions);
    const save=el("button",{type:"submit"},t("Save browser grants","שמירת הרשאות האתר"));
    const command=(label,confirmation,endpoint,done)=>{
      const confirmed=el("input",{type:"checkbox",required:true});
      const submit=el("button",{type:"submit"},label);
      return el("form",{class:"form stack",onsubmit:event=>{
        event.preventDefault();
        modify(submit,pathFor(row.id)+endpoint,"POST",{},done);
      }},field(confirmation,confirmed),actions(submit));
    };
    return el("details",{class:"note","data-user":row.id},el("summary",{},el("bdi",{},row.id)," · ",
      revoked ? t("Revoked","הגישה בוטלה") : t("Active","פעיל")),
    facts([[t("Projects","פרויקטים"),row.projects.join(", ")],
      [t("Permissions","הרשאות"),row.permissions.map(permissionName).join(" · ")]]),
    !revoked && el("div",{class:"stack"},
      el("form",{class:"form stack",onsubmit:event=>{
        event.preventDefault();
        modify(save,pathFor(row.id)+"/grants","PATCH",grants.values(),()=>{
          status.textContent=t("Browser grants saved.","הרשאות האתר נשמרו.");
        });
      }},grants.fields,actions(save)),
      command(t("Rotate browser key","החלפת מפתח כניסה"),t("Replace the current browser key.","החלפת מפתח הכניסה הקיים."),
        "/rotate",user=>{
          status.textContent=t("Browser key rotated.","מפתח הכניסה הוחלף.");
          showToken(user);
        }),
      command(t("Revoke browser access","ביטול גישה לאתר"),t("Revoke this user's access to the website.","ביטול גישת המשתמש לאתר."),
        "/revoke",()=>{
          secret.replaceChildren();
          status.textContent=t("Browser access revoked.","הגישה לאתר בוטלה.");
        })));
  }

  async function load() {
    if (refresh.disabled) return;
    refresh.disabled=true;
    try {
      const {users}=await request("cluster/users");
      if (signal.aborted) return;
      const opened=new Set([...list.querySelectorAll("details[open]")].map(node=>node.dataset.user));
      list.replaceChildren(...(users.length ? users.map(row=>{
        const card=userCard(row);
        card.open=opened.has(row.id);
        return card;
      }) : [el("p",{class:"muted"},t("No browser accounts.","אין משתמשים באתר."))]));
    } catch {
      if (!signal.aborted) status.textContent=t("Browser users could not be loaded.","טעינת משתמשי האתר נכשלה.");
    } finally { if (!signal.aborted) refresh.disabled=false; }
  }

  const form=el("form",{class:"form stack",onsubmit:event=>{
    event.preventDefault();
    modify(create,"cluster/users","POST",{user_id:userId.value.trim(),...grants.values()},user=>{
      form.reset();
      status.textContent=t("Browser user created.","משתמש האתר נוצר.");
      showToken(user);
    });
  }},field(t("Browser user identifier","מזהה משתמש באתר"),userId),grants.fields,actions(create));
  load();
  signal.addEventListener("abort",()=>secret.replaceChildren(),{once:true});
  return panel(t("Browser users and permissions","משתמשי האתר והרשאות"),status,
    el("details",{class:"note"},el("summary",{},t("Create browser user","יצירת משתמש באתר")),form),
    secret,list,actions(refresh));
}
