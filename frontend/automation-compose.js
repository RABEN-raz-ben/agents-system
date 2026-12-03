import { actions, button, el, facts, field, panel } from "./dom.js";
import { notify, safe, t } from "./app.js";

const WEEKDAYS = [
  ["Monday", "יום שני"], ["Tuesday", "יום שלישי"], ["Wednesday", "יום רביעי"],
  ["Thursday", "יום חמישי"], ["Friday", "יום שישי"], ["Saturday", "שבת"], ["Sunday", "יום ראשון"],
];
const LABELS = {
  "project.summary": ["Project summary", "סיכום הפרויקט"],
  "host.health": ["Local service health", "תקינות השירות המקומי"],
  "models.catalog": ["Local model catalog", "קטלוג מודלים מקומי"],
  "project.source_status": ["Managed source status", "מצב קוד המקור המנוהל"],
  "project.changes": ["Review managed file changes", "סקירת שינויים בקובצי הפרויקט"],
  "project.test_failures": ["Inspect failed tests and propose fixes", "בדיקת כשלים והצעת תיקונים"],
  "github.new_issues": ["New issues in an approved repository", "סוגיות חדשות במאגר מאושר"],
  "research.topic": ["Research an approved topic and source", "מחקר ממוקד בנושא ובמקור מאושרים"],
  "skill.run": ["Run a pinned read-only skill", "הרצת גרסה מאושרת של מיומנות לקריאה בלבד"],
  "integration.read": ["Read approved integration", "קריאה מאינטגרציה מאושרת"],
  "integration.review": ["Request integration approval", "בקשת אישור לאינטגרציה"],
  "conversation.resume": ["Resume saved conversation run", "המשך ריצה שמורה בשיחה"],
  "model.summarize": ["Summarize with a local model", "סיכום במודל מקומי"],
  "lab.enqueue": ["Queue a reviewed lab experiment", "שליחת ניסוי מאושר למעבדה"],
};
const TEMPLATES = {
  "host-check": ["Host health and project activity", "תקינות השרת ופעילות בפרויקט"],
  "project-digest": ["Project digest", "תקציר הפרויקט"],
  "model-catalog": ["Local model catalog", "קטלוג מודלים מקומי"],
  "source-review": ["Managed source status", "מצב קוד המקור המנוהל"],
  "project-changes": ["Review project changes", "סקירת שינויים בפרויקט"],
  "test-failures": ["Suggest fixes for failed tests", "הצעת תיקונים לבדיקות שנכשלו"],
  "new-issues": ["Check for new GitHub issues", "בדיקת סוגיות חדשות ב־GitHub"],
  "weekly-research": ["Research an approved topic", "מחקר בנושא מאושר"],
  "run-skill": ["Run a reviewed skill version", "הרצת גרסה מאושרת של מיומנות"],
  "lab-controlled-improvement": ["Investigate a project failure", "חקירת כשל בפרויקט"],
  "lab-tool-discovery": ["Review tool releases", "סקירת עדכונים לכלים"],
  "lab-improvement": ["Controlled improvement experiment", "ניסוי שיפור מבוקר"],
  "lab-model-evaluation": ["Lab model evaluation", "הערכת מודלים במעבדה"],
  "lab-model-discovery": ["Model release monitoring", "מעקב אחר השקות מודלים"],
  "lab-dependency-advisories": ["Dependency advisories", "התראות אבטחה על תלויות"],
  "lab-dynamic-standard": ["Dynamic evaluation · Standard", "הערכה דינמית · רגילה"],
  "lab-dynamic-deep": ["Dynamic evaluation · Deep", "הערכה דינמית · מעמיקה"],
  "lab-code-quality": ["Independent code quality checks", "בדיקות איכות קוד עצמאיות"],
};
const ARGUMENT_EXAMPLES = {
  "github.new_issues": { integration: "github", confirm_no_cost: false },
  "research.topic": { integration: "public-sources", topic: "SQLite indexing", url: "https://sqlite.org/queryplanner.html", confirm_no_cost: false },
  "skill.run": { scope: "project", slug: "project-brief", version: 1, inputs: {} },
  "integration.read": { integration: "servers", capability: "health", arguments: {}, confirm_no_cost: false },
  "integration.review": { integration: "github", capability: "repo.info", arguments: {} },
  "conversation.resume": { conversation: "<conversation ID>", run_id: "<run ID>" },
  "model.summarize": { instruction: "Summarize the verified activity.", include: ["summary"] },
  "lab.enqueue": { profile: "improvement" },
};
const DEFAULT_BUDGET = {
  max_tokens: 4000,
  timeout_seconds: 45,
  max_steps: 6,
  max_cost_usd: 0,
  max_attempts: 2,
};

export function scheduleDate(value) {
  if (value == null || value === "") return "—";
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? date.toLocaleString(t("en", "he")) : String(value);
}

export function triggerSummary(trigger) {
  if (!trigger) return "—";
  const { kind, at, anchor, seconds, time, timezone, weekdays, day, event } = trigger;
  if (kind === "once") return t("Once", "פעם אחת") + " · " + scheduleDate(at);
  if (kind === "interval") {
    const units = [[3600, "hr", "שע׳"], [60, "min", "דק׳"], [1, "sec", "שנ׳"]];
    const [factor, en, he] = units.find(([factor]) => seconds % factor === 0);
    const interval = t("Every", "כל") + " " + seconds / factor + " " + t(en, he);
    return interval + " · " + t("from", "החל מ־") + " " + scheduleDate(anchor);
  }
  if (kind === "calendar") {
    const cadence = day
      ? t("Monthly on day", "בכל חודש ביום") + " " + day
      : weekdays?.length && weekdays.length < 7
        ? weekdays.map((index) => WEEKDAYS[index] ? t(...WEEKDAYS[index]) : String(index)).join(", ")
        : t("Daily", "מדי יום");
    return cadence + " · " + time + " · " + timezone;
  }
  if (kind === "event") return t("On event", "בעת אירוע") + " · " + event;
  return String(kind);
}

export function automationAction(name, catalog = []) {
  const labels = LABELS[name];
  return labels ? t(...labels) : catalog.find((value) => value.action === name)?.title || name;
}

export function automationBusy(element, run) {
  return safe(async () => {
    if (element.disabled) return;
    element.disabled = true;
    try {
      await run();
    } finally {
      element.disabled = false;
    }
  });
}

export function automationJson(value) {
  return el("pre", { class: "report schedule-json", dir: "auto" },
    typeof value === "string" ? value : JSON.stringify(value, null, 2));
}

const option = (value, label) => el("option", { value }, label);
const input = (value = "", attrs = {}) => el("input", { ...attrs, value, dir: attrs.dir ?? "ltr" });
const submit = (label) => el("button", { type: "submit", class: "primary" }, label);
const mute = (label) => el("p", { class: "muted" }, label);

function select(entries, current) {
  const control = el("select", {}, entries.map(([key, title]) => option(key, title)));
  control.value = current;
  return control;
}

function triggerFields(initial, defaultZone, edited) {
  const kind = select([
    ["once", t("One time", "פעם אחת")], ["interval", t("Fixed interval", "מרווח קבוע")],
    ["calendar", t("Calendar", "לוח שנה")], ["event", t("Event", "אירוע")],
  ], initial.kind);
  const detail = el("div", { class: "schedule-fields" });
  const at = input(initial.at || "", { required: true, maxlength: 35, placeholder: "2026-12-01T08:00:00+02:00" });
  const anchor = input(initial.anchor || new Date().toISOString(), { required: true, maxlength: 35 });
  const seconds = input(initial.seconds || 3600, { required: true, type: "number", min: 30, max: 31622400, step: 1 });
  const time = input(initial.time || "08:00", { required: true, type: "time" });
  const zone = input(initial.timezone || defaultZone, { required: true, maxlength: 64 });
  const monthDay = input(initial.day || 1, { required: true, type: "number", min: 1, max: 31, step: 1 });
  const topic = input(initial.event || "", { required: true, maxlength: 80, placeholder: "service.failed" });
  const cadence = select([
    ["daily", t("Daily", "יומי")], ["weekly", t("Weekly", "שבועי")],
    ["monthly", t("Monthly", "חודשי")],
  ], initial.day ? "monthly" : initial.weekdays?.length && initial.weekdays.length < 7 ? "weekly" : "daily");
  const weekdays = WEEKDAYS.map((_, index) => el("input", {
    type: "checkbox", checked: initial.weekdays?.includes(index) ?? index === 0,
  }));

  function draw() {
    const cadenceFields = cadence.value === "monthly" ? field(t("Day of month", "יום בחודש"), monthDay)
      : cadence.value === "weekly" ? el("fieldset", { class: "schedule-days" },
        el("legend", {}, t("Weekdays", "ימי השבוע")),
        WEEKDAYS.map(([en, he], index) => el("label", {}, weekdays[index], t(en, he))))
        : null;

    const states = {
      once: [field(t("Run time and UTC offset", "שעת הרצה והיסט מ־UTC"), at)],
      interval: [
        field(t("Interval in seconds", "מרווח בשניות"), seconds),
        field(t("Anchor time and UTC offset", "שעת התחלה והיסט מ־UTC"), anchor),
      ],
      calendar: [field(t("Repeat", "חזרה"), cadence), field(t("Wall-clock time", "שעה מקומית"), time),
        field(t("IANA time zone", "אזור זמן IANA"), zone), cadenceFields],
      event: [field(t("Event name", "שם האירוע"), topic)],
    };
    detail.replaceChildren(...states[kind.value].filter(Boolean));
  }
  kind.onchange = cadence.onchange = () => { draw(); edited(); };
  draw();
  return {
    node: el("div", { class: "schedule-trigger" }, field(t("Trigger", "גורם הפעלה"), kind), detail),
    read() {
      if (kind.value === "once") return { kind: "once", at: at.value.trim() };
      if (kind.value === "interval") return { kind: "interval", seconds: Number(seconds.value), anchor: anchor.value.trim() };
      if (kind.value === "event") return { kind: "event", event: topic.value.trim() };
      const result = { kind: "calendar", time: time.value, timezone: zone.value.trim() };
      if (cadence.value === "monthly") result.day = Number(monthDay.value);
      if (cadence.value === "weekly") {
        result.weekdays = weekdays.flatMap((box, index) => box.checked ? [index] : []);
        if (!result.weekdays.length) throw Error(t("Select one or more weekdays.", "יש לבחור יום אחד לפחות."));
      }
      return result;
    },
  };
}

function parseObject(raw, label) {
  let value;
  try {
    value = JSON.parse(raw);
  } catch {
    throw Error(t("Invalid JSON for", "JSON שגוי עבור") + " " + label);
  }
  if (!value || Array.isArray(value) || typeof value !== "object") {
    throw Error(t("Use a JSON object for", "יש להזין אובייקט JSON עבור") + " " + label);
  }
  return value;
}

function stepEditor(initial, catalog, invalidate) {
  const area = el("div", { class: "schedule-steps" });
  let steps = [];
  const names = catalog.map((entry) => entry.action);
  const add = button(t("Add step", "הוספת שלב"), () => {
    const existing = new Set(steps.map((step) => step.id.value));
    let count = 1;
    while (existing.has("step_" + count)) count++;
    addStep({ id: "step_" + count, action: names[0] || "project.summary", arguments: {} });
  });

  function addStep(step) {
    const id = input(step.id || "", { required: true, maxlength: 40 });
    const allNames = [...new Set([...names, ...(step.action ? [step.action] : [])])];
    const action = select(allNames.map((name) => [name, automationAction(name, catalog)]), step.action);
    const argumentsInput = el("textarea", { rows: 3, maxlength: 8000, spellcheck: "false", dir: "ltr" });
    argumentsInput.value = JSON.stringify(step.arguments || {}, null, 2);
    const condition = el("textarea", {
      rows: 2, maxlength: 2000, dir: "ltr", spellcheck: "false",
      placeholder: '{"step":"health","field":"healthy","equals":false}',
    });
    condition.value = step.when ? JSON.stringify(step.when) : "";
    const schema = el("div", {});
    function describe() {
      const entry = catalog.find((value) => value.action === action.value);
      const specification = entry?.input_schema || ARGUMENT_EXAMPLES[action.value];
      schema.replaceChildren(...(specification ? [el("details", {}, el("summary", {},
        t("Argument example", "דוגמה לארגומנטים")), automationJson(specification))] : []));
    }
    action.onchange = () => { describe(); invalidate(); };
    describe();
    const remove = button(t("Remove step", "הסרת שלב"), () => {
      steps = steps.filter((entry) => entry.node !== node);
      node.remove();
      add.disabled = false;
      invalidate();
    });
    const node = el("fieldset", { class: "schedule-step" },
      el("legend", {}, t("Workflow step", "שלב בתהליך")),
      el("div", { class: "schedule-fields" },
        field(t("Step ID", "מזהה השלב"), id), field(t("Allowed action", "פעולה מותרת"), action)),
      field(t("Exact arguments (JSON)", "ארגומנטים מדויקים (JSON)"), argumentsInput),
      schema,
      field(t("Run condition (optional JSON)", "תנאי הפעלה (JSON לא חובה)"), condition),
      actions(remove));
    steps.push({
      node, id,
      read() {
        return {
          id: id.value.trim(),
          action: action.value,
          arguments: parseObject(argumentsInput.value, id.value),
          ...(condition.value.trim() ? { when: parseObject(condition.value, t("condition", "תנאי")) } : {}),
        };
      },
    });
    area.append(node);
    add.disabled = steps.length >= 8;
    invalidate();
  }
  function reset(list) {
    area.replaceChildren();
    steps = [];
    add.disabled = false;
    for (const step of list) addStep(step);
    invalidate();
  }
  reset(initial);
  return {
    node: el("div", { class: "stack" }, area, actions(add)),
    reset,
    read() {
      if (!steps.length) throw Error(t("Add at least one action.", "יש להוסיף פעולה אחת לפחות."));
      return steps.map((step) => step.read());
    },
  };
}

function friendlyReview(data, admin, request, active, done) {
  const definition = data.definition;
  const hasGrant = Array.isArray(data.grants) && data.grants.length > 0;
  const activate = admin ? button(t("Activate reviewed workflow", "הפעלת התהליך שנבדק"), null, "primary") : null;
  if (activate) activate.onclick = automationBusy(activate, async () => {
    await request("", "POST", { definition, approval: data.approval });
    if (active()) {
      notify(t("Workflow activated.", "התהליך הופעל."));
      await done();
    }
  });

  return el("section", { class: "schedule-review", "aria-label": t("Review schedule", "בדיקת תזמון") },
    el("h3", {}, t("Review schedule", "בדיקת תזמון")),
    el("p", { dir: "auto" }, triggerSummary(definition.trigger)),
    definition.trigger.kind === "calendar" ? mute(t(
      "A missing local time during daylight saving is skipped. A repeated local time uses its first occurrence.",
      "שעה מקומית שאינה קיימת במעבר לשעון קיץ תידלג. שעה מקומית שחוזרת תופעל במועד הראשון שלה.",
    )) : null,
    facts([
      [t("Title", "כותרת"), definition.title],
      [t("Missed runs", "הרצות שהוחמצו"), definition.misfire === "skip" ? t("Skip", "דילוג") : t("Latest eligible slot", "המועד הזכאי האחרון")],
      [t("Expires", "פג תוקף"), scheduleDate(definition.expires_at)],
      [t("Limits for each run", "מגבלות לכל הרצה"),
        definition.budget.max_tokens + " " + t("tokens", "אסימונים") + " · " + definition.budget.timeout_seconds + " " + t("seconds", "שניות") + " · $0"],
    ]),
    el("ol", { class: "schedule-plan" }, definition.steps.map((step) => el("li", {},
      el("strong", { dir: "auto" }, automationAction(step.action)),
      step.when ? mute(t("Conditional", "מותנה")) : null,
      Object.keys(step.arguments || {}).length ? automationJson(step.arguments) : null,
    ))),
    el("details", {}, el("summary", {}, t("Exact schedule and approved scope", "התזמון המדויק וההרשאות")),
      automationJson(definition),
      hasGrant ? automationJson(data.grants) : null),
    activate || mute(t("An administrator can activate this reviewed workflow.", "מנהל יכול להפעיל את התהליך שנבדק.")),
  );
}

function buildEditor(draft, zone, catalog, templates, admin, request, active, activated) {
  const review = el("div", { class: "schedule-review-area", "aria-live": "polite" });
  let revision = 0;
  function invalidate() {
    revision++;
    review.replaceChildren();
  }
  const name = input(draft.title || "", { required: true, maxlength: 120, dir: "auto" });
  const trigger = triggerFields(draft.trigger, zone, invalidate);
  const misfire = select([
    ["skip", t("Skip missed runs", "דילוג על הרצות שהוחמצו")],
    ["latest", t("Run the latest eligible occurrence", "הפעלת המועד הזכאי האחרון")],
  ], draft.misfire || "skip");
  const expires = input(draft.expires_at || "", { maxlength: 35, placeholder: "2026-12-01T14:00:00Z" });
  const stepList = stepEditor(draft.steps || [], catalog, invalidate);
  const templateOptions = templates.map((item) => [
    item.id, TEMPLATES[item.id] ? t(...TEMPLATES[item.id]) : item.title || item.id,
  ]);
  const template = select([["", t("Use the steps below", "שימוש בשלבים שלמטה")], ...templateOptions], "");
  template.onchange = () => {
    const item = templates.find((value) => value.id === template.value);
    if (item?.steps) stepList.reset(item.steps);
  };
  const limits = [
    ["max_tokens", t("Maximum model tokens", "מספר אסימוני מודל מרבי"), 0, 58000],
    ["timeout_seconds", t("Time limit in seconds", "מגבלת זמן בשניות"), 1, 240],
    ["max_steps", t("Maximum steps", "מספר שלבים מרבי"), 1, 8],
    ["max_attempts", t("Maximum attempts per safe step", "מספר ניסיונות מרבי לשלב בטוח"), 1, 3],
  ];
  const budgets = limits.map(([key, label, min, max]) => [key, label, input(
    draft.budget?.[key] ?? DEFAULT_BUDGET[key], { type: "number", required: true, min, max, step: 1 },
  )]);
  const showReview = submit(t("Review exact workflow", "בדיקת התהליך המדויק"));
  return el("div", { class: "stack" },
    el("p", { dir: "auto" }, triggerSummary(draft.trigger)),
    el("form", { class: "form schedule-definition", oninput: invalidate, onsubmit: automationBusy(showReview, async () => {
      const requestRevision = ++revision;
      review.replaceChildren();
      const definition = {
        title: name.value.trim(), trigger: trigger.read(), steps: stepList.read(), misfire: misfire.value,
        expires_at: expires.value.trim() || null,
        budget: {
          ...Object.fromEntries(budgets.map(([key, , control]) => [key, Number(control.value)])),
          max_cost_usd: 0,
        },
      };
      const response = await request("/review", "POST", definition);
      if (!active() || requestRevision !== revision) return;
      review.replaceChildren(friendlyReview(response, admin, request, active, activated));
    }) },
    field(t("Workflow title", "שם התהליך"), name),
    trigger.node,
    el("div", { class: "schedule-fields" },
      field(t("Missed runs", "הרצות שהוחמצו"), misfire),
      field(t("Expiration with UTC offset (optional)", "תפוגה עם היסט מ־UTC (לא חובה)"), expires)),
    templateOptions.length ? field(t("Workflow template", "תבנית תהליך"), template) : null,
    el("details", { class: "schedule-config" },
      el("summary", {}, t("Steps and permissions", "שלבים והרשאות")), stepList.node),
    el("details", { class: "schedule-config" },
      el("summary", {}, t("Run budgets", "תקציבי הרצה")),
      el("div", { class: "schedule-fields" }, budgets.map(([, label, control]) => field(label, control)))),
    showReview),
    review,
  );
}

export function reuseWorkflow({run, request, catalog, templates, active, refresh}) {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const area = el("div", {class:"stack"}), title = input("", {required:true,maxlength:120,dir:"auto"});
  let revision = 0;
  const invalidate = () => { revision++; area.replaceChildren(); };
  const trigger = triggerFields({kind:"calendar",timezone:zone,time:"08:00"},zone,invalidate);
  const create = submit(t("Prepare reusable workflow","הכנת תהליך לשימוש חוזר"));
  const form = el("form", {class:"form",oninput:invalidate,onsubmit:automationBusy(create,async()=>{
    const current = ++revision;
    const data = await request("/runs/"+encodeURIComponent(run.id)+"/reuse","POST",{title:title.value.trim(),trigger:trigger.read()});
    if (!active() || current !== revision) return;
    if (data.status !== "draft" || data.source?.run_id !== run.id || data.source.schedule_id !== run.schedule_id ||
        !/^[0-9a-f]{64}$/.test(data.source.plan_sha256))
      throw Error(t("The source run changed.","הרצת המקור השתנתה."));
    area.replaceChildren(facts([[t("Source run","הרצת מקור"),run.id],[t("Source plan digest","גיבוב תוכנית המקור"),data.source.plan_sha256]]),
      buildEditor(data.definition,zone,catalog,templates,true,request,active,async()=>{
        area.replaceChildren(); await refresh();
      }));
  })},field(t("New workflow title","שם התהליך החדש"),title),trigger.node,create);
  return el("details",{class:"schedule-config"},el("summary",{},t("Reuse this completed workflow","שימוש חוזר בתהליך שהושלם")),
    form,area);
}

export function automationComposer({ admin, request, catalog, templates, active, refresh }) {
  const languageZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const zone = input(languageZone, { required: true, maxlength: 64 });
  const instruction = el("textarea", {
    required: true, maxlength: 1600, rows: 3, dir: "auto",
    placeholder: t("Every morning, summarize the changes in this project.", "כל בוקר, סכם את השינויים בפרויקט הזה."),
  });
  const editor = el("div", {});
  const interpret = submit(t("Interpret schedule", "פענוח התזמון"));
  let requestVersion = 0;
  function edit(draft) {
    editor.replaceChildren(buildEditor(draft, zone.value.trim(), catalog, templates, admin, request, active, async () => {
      editor.replaceChildren();
      instruction.value = "";
      await refresh();
    }));
  }
  const manual = button(t("Set up manually", "הגדרה ידנית"), () => {
    requestVersion++;
    edit({ trigger: { kind: "calendar", timezone: zone.value.trim(), time: "08:00" },
      steps: [{ id: "summary", action: "project.summary", arguments: {} }] });
  });
  return panel(t("Create a workflow", "יצירת תהליך"),
    el("form", { class: "form", onsubmit: automationBusy(interpret, async () => {
      const version = ++requestVersion;
      editor.replaceChildren();
      const response = await request("/interpret", "POST", { instruction: instruction.value.trim(), timezone: zone.value.trim() });
      if (active() && version === requestVersion) edit(response);
    }) },
    field(t("Schedule instruction", "הוראת תזמון"), instruction),
    field(t("IANA time zone", "אזור זמן IANA"), zone),
    actions(interpret, manual)),
    editor);
}
