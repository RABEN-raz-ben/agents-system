import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";
import { personalLearning } from "./cluster-personal-learning.js";
import { adaptiveLabel, proposalPanel, researchDetails, runtimePanel } from "./cluster-adaptive.js";

const stateLabels = {
  paused: ["Paused", "מושהית"], waiting: ["Waiting", "ממתינה"], running: ["Running", "פעילה"],
  failed: ["Failed", "נכשל"], rejected: ["Rejected", "נדחה"], inconclusive: ["Inconclusive", "ללא הכרעה"],
  reviewable: ["Ready for review", "ממתין לאישור"], promoted: ["Selected for research", "נבחר למחקר"],
  rolled_back: ["Rolled back", "בוטלה הבחירה"],
  retired: ["Retired", "הופסק"],
  queued: ["Queued", "בתור"], leased: ["Assigned", "הוקצה"], succeeded: ["Completed", "הושלם"],
  cancelled: ["Cancelled", "בוטל"], pending: ["Pending", "ממתין"],
};
const stages = {
  diagnostic: ["Adaptive diagnostic", "אבחון מסתגל"], reference: ["Fixed reference", "קבוצת ייחוס קבועה"],
  development: ["Development", "פיתוח"], fresh: ["Fresh evaluation", "הערכה חדשה"],
  regressions: ["Regression checks", "בדיקות רגרסיה"],
};
const arms = { baseline: ["Baseline", "גרסת בסיס"], candidate: ["Candidate", "מועמד"] };
const profiles = { light: ["Light", "קל"], balanced: ["Balanced", "מאוזן"], dedicated: ["Dedicated", "ייעודי"] };
const areas = {
  reasoning_planning: ["Reasoning and planning", "חשיבה ותכנון"], dynamic_agents: ["Dynamic agents", "סוכנים דינמיים"],
  model_routing: ["Model routing", "בחירת מודלים"],
  strategy: ["Execution strategy", "אסטרטגיית ביצוע"],
};
const readiness = {
  dirty_checkout: ["Uncommitted worker revision", "גרסת מחשב עם שינויים שלא נשמרו ב־Git"],
  no_local_model: ["No local model", "אין מודל מקומי"], thermal: ["Thermal pressure", "עומס חום"],
  memory_pressure: ["Memory pressure", "עומס זיכרון"], battery: ["Battery power", "המחשב פועל על סוללה"],
  memory_headroom: ["Insufficient available memory", "אין די זיכרון פנוי"], host_busy: ["Computer under load", "המחשב תחת עומס"],
  context_limit: ["Context window too small", "חלון ההקשר קטן מדי"],
};
const reasons = {
  regression: ["Regression detected", "זוהתה רגרסיה"],
  required_controls_failed: ["Required checks failed", "בדיקות חובה נכשלו"],
  incomplete_measurements: ["Measurements incomplete", "מדידות חסרות"],
  dynamic_execution_not_observed: ["Dynamic execution was not observed", "לא נצפתה הרצה דינמית"],
  repeatable_quality_gain: ["Quality gain repeated across cohorts", "שיפור איכות שחזר בשתי קבוצות מבחנים"],
  benefit_not_established: ["Benefit still unproven", "טרם הוכחה תועלת"],
  experiment_expired: ["Experiment expired", "תוקף הניסוי פג"],
  protocol_changed: ["Evaluation protocol changed", "פרוטוקול ההערכה השתנה"],
  batch_failed: ["An evaluation batch failed", "קבוצת מבחנים נכשלה"],
  champion_rolled_back: ["The research selection was reverted", "גרסת המחקר הוחזרה לאחור"],
  operator_rollback: ["Restored by the operator", "שוחזר על ידי המפעיל"],
  operator_retired: ["Closed by the operator", "הופסק על ידי המפעיל"],
  screen_security_loss: ["Security loss in the preliminary comparison", "נסיגה באבטחה בהשוואה המקדימה"],
  screen_regression: ["Regression in the preliminary comparison", "נסיגה בהשוואה המקדימה"],
  screen_incomplete: ["Incomplete preliminary comparison", "ההשוואה המקדימה לא הושלמה"],
  screen_no_signal: ["No gain in the preliminary comparison", "לא נמצא שיפור בהשוואה המקדימה"],
};
const evidence = {coordinator_graded_worker:["Worker responses graded by the coordinator", "תשובות המחשבים נבדקו במתאם"]};
const variants = {
  model: ["Model only", "מודל יחיד"], direct: ["Direct", "ישיר"],
  single_agent: ["Single agent", "סוכן אחד"], specialist: ["Specialist", "מומחה"],
  dynamic: ["Dynamic", "דינמי"], multi_agent: ["Multi-agent", "ריבוי סוכנים"],
};
const label = (names, key) => Object.hasOwn(names, key) ? t(...names[key]) : key;
const pair = (en, he, value) => [t(en, he), value];
const date = value => value && new Date(value).toLocaleString(document.documentElement.lang);
const named = value => typeof value === "string" ? value : value?.name ?? value?.mode;
const short = value => typeof value === "string" ? value.slice(0, 12) : null;
const format = value => new Intl.NumberFormat(document.documentElement.lang).format(value);
const quantitative = (value, unit) => Number.isFinite(value) ? format(value) + (unit ? " " + unit : "") : null;
const empty = (en, he) => el("p", {class:"muted"}, t(en, he));

function strategyFacts(en, he, strategy) {
  const settings = strategy?.settings;
  return [pair(en, he, label(variants, named(strategy))), ...(settings ? [
    pair("Agent limit", "מגבלת סוכנים", quantitative(settings.max_agents)),
    pair("Parallel limit", "מגבלת מקביליות", quantitative(settings.max_parallel)),
    pair("Replanning limit", "מגבלת תכנון מחדש", quantitative(settings.max_replans)),
    pair("Independent review", "ביקורת עצמאית", settings.independent_review ? t("On", "פעילה") : t("Off", "כבויה")),
  ] : [])];
}

function hypothesis(row) {
  if (row.research) return adaptiveLabel(row.hypothesis);
  if (row.area === "model_routing" && row.candidate?.mode === "model") {
    return t(row.hypothesis, "קריאה ישירה למודל עשויה לשמור על הדיוק ולחסוך תיאום בין סוכנים.");
  }
  if (row.area === "dynamic_agents" && row.candidate?.mode === "single_agent") {
    return t(row.hypothesis, "סוכן יחיד עשוי להשלים את אותן משימות בפחות קריאות.");
  }
  const agents = row.candidate?.settings?.max_agents;
  if (row.area === "reasoning_planning" && Number.isInteger(agents)) {
    return t(row.hypothesis, `ביקורת עם עד ${format(agents)} סוכנים עשויה לתקן כשלים שהתגלו בבדיקות.`);
  }
  return row.hypothesis;
}

function statusTag(state) {
  const style = {
    running:"running", promoted:"completed", succeeded:"completed", failed:"failed",
    rejected:"failed", reviewable:"queued", queued:"queued", leased:"running",
  };
  return el("span", {class:"badge " + (Object.hasOwn(style, state) ? style[state] : "")},
    label(stateLabels, state));
}

function score(arm, passed, paired) {
  const width = Math.min(100, Math.max(0, (passed / paired) * 100));
  const caption = label(arms, arm);
  const fill = el("span", {class:"learning-score-fill " + arm});
  fill.style.inlineSize = `${width}%`;
  return el("div", {class:"learning-score"}, el("span",{}, caption),
    el("span", {class:"learning-score-track", "aria-hidden":"true"}, fill),
    el("bdi", {dir:"ltr"}, format(passed) + " / " + format(paired)));
}

function learningHistoryChart(history) {
  const scored = history.filter(row => {
    const fresh = row.metrics?.fresh;
    return fresh?.paired > 0 && Number.isFinite(fresh.baseline_passed) && Number.isFinite(fresh.candidate_passed);
  }).slice(0, 6).reverse();
  if (scored.length < 2) return null;
  return el("figure", {class:"learning-comparisons learning-timeline"},
    el("figcaption", {}, t("Recent paired results on fresh cases", "תוצאות מזווגות אחרונות במבחנים חדשים")),
    scored.map(row => {
      const {paired, baseline_passed, candidate_passed} = row.metrics.fresh;
      const started = row.created_at || row.updated_at;
      return el("div", {class:"learning-cohort"}, el("time", {datetime:started}, date(started)),
        el("span", {class:"muted"}, named(row.model)),
        score("baseline", baseline_passed, paired), score("candidate", candidate_passed, paired));
    }));
}

function measuredCohort(stage, result, experimentId) {
  const {paired, baseline_passed, candidate_passed} = result;
  const pairedScores = paired > 0 && Number.isFinite(baseline_passed) && Number.isFinite(candidate_passed);
  return el("section", {class:"learning-cohort"}, el("h4",{}, label(stages, stage)),
    pairedScores ? el("div", {class:"learning-scores"}, score("baseline", baseline_passed, paired),
      score("candidate", candidate_passed, paired)) : empty("No paired scores.", "אין ציונים מזווגים."),
    facts([
      pair("Cases improved", "מקרים שהשתפרו", quantitative(result.gains)),
      pair("Cases regressed", "מקרים עם נסיגה", quantitative(result.regressions)),
      ...(paired > 0 && Number.isFinite(result.exact_mcnemar_p) ? [pair("Paired p-value", "ערך p בהשוואה מזווגת",
        new Intl.NumberFormat(document.documentElement.lang, {maximumSignificantDigits:3}).format(result.exact_mcnemar_p))] : []),
      pair("Baseline tokens", "טוקנים לגרסת הבסיס", quantitative(result.baseline_tokens)),
      pair("Candidate tokens", "טוקנים למועמד", quantitative(result.candidate_tokens)),
      pair("Baseline time", "זמן גרסת הבסיס", quantitative(result.baseline_ms, t("ms", "מ״ש"))),
      pair("Candidate time", "זמן המועמד", quantitative(result.candidate_ms, t("ms", "מ״ש"))),
    ]),
    result.strata?.length ? el("details", {class:"note", "data-learning-detail":experimentId+"-strata-"+stage},
      el("summary",{},t("Pairs by difficulty and language","זוגות לפי רמת קושי ושפה")),
      result.strata.map(row => el("div",{class:"learning-stratum"},
        el("strong",{},t("Family ","משפחה ")+format(row.family)+" · "+adaptiveLabel(row.difficulty)+" · "+adaptiveLabel(row.language)),
        score("baseline",row.baseline_passed,row.paired), score("candidate",row.candidate_passed,row.paired)))) : null);
}

function experimentCard(row, opened, controls) {
  const phaseName = phase => label(stages, phase.stage) + " · " + label(arms, phase.arm);
  const cohorts = Object.keys(stages).filter(stage => row.metrics?.[stage]);
  return el("details", {class:"note learning-experiment", "data-experiment":row.id, open:opened},
    el("summary", {}, el("span", {class:"learning-experiment-label"},
      statusTag(row.reason === "operator_retired" ? "retired" : row.state),
      el("strong", {}, hypothesis(row)), el("time", {datetime:row.updated_at}, date(row.updated_at)))),
    el("div", {class:"stack learning-experiment-body"},
      facts([
        pair("Research area", "תחום מחקר", label(areas, row.area)),
        pair("Model", "מודל", named(row.model)), pair("Revision", "גרסה", short(row.revision)),
        ...(row.model_digest ? [pair("Model identifier", "מזהה גרסת המודל", row.model_digest)] : []),
        ...(cohorts.length && row.evidence ? [pair("Evidence", "מקור הנתונים", label(evidence, row.evidence))] : []),
        ...(row.reason ? [pair("Decision reason", "סיבת ההחלטה", label(reasons, row.reason))] : []),
      ]),
      researchDetails(row),
      el("div", {class:"learning-comparisons"},
        el("div", {class:"learning-cohort"}, facts(strategyFacts("Baseline", "גרסת בסיס", row.baseline))),
        el("div", {class:"learning-cohort"}, facts(strategyFacts("Candidate", "מועמד", row.candidate)))),
      row.phases?.length ? el("ul", {class:"learning-phases", "aria-label":t("Experiment phases", "שלבי הניסוי")},
        row.phases.map(phase => el("li", {}, phaseName(phase), el("span", {class:"actions"},
          Number.isFinite(phase.total) && Number.isFinite(phase.completed) ?
            el("bdi", {dir:"ltr", class:"muted"}, format(phase.completed) + " / " + format(phase.total)) : null,
          statusTag(phase.status))))) : null,
      cohorts.length ? el("div", {class:"learning-comparisons"}, cohorts.map(stage => measuredCohort(stage, row.metrics[stage], row.id))) : null,
      controls));
}

function learningWorker(worker) {
  const hardware = worker.hardware || {};
  const policy = hardware.learning;
  return el("details", {class:"note", "data-learning-worker":worker.id},
    el("summary", {}, el("bdi", {}, worker.id), " · ",
      worker.online ? t("Online", "מחובר") : t("Offline", "מנותק")),
    facts([
      pair("Policy", "מדיניות", label(profiles, policy?.profile)),
      pair("Host readiness", "מוכנות המחשב", !policy ? t("Off on this worker", "הלמידה כבויה במחשב") :
        policy.ready ? t("Ready", "מוכן") : t("Waiting", "ממתין")),
      ...(policy?.reason ? [pair("Readiness reason", "סיבת המתנה", label(readiness, policy.reason))] : []),
      ...(typeof worker.eligible === "boolean" ? [pair("Experiment eligibility", "התאמה לניסוי", worker.eligible ?
        t("Eligible", "מתאים") : t("Requirements unmet", "טרם עומד בדרישות"))] : []),
      pair("Token ceiling", "תקרת טוקנים", quantitative(policy?.max_tokens)),
      pair("Time ceiling", "תקרת זמן", quantitative(policy?.max_seconds, t("s", "שנ׳"))),
      pair("CPU cores", "ליבות מעבד", quantitative(hardware.cpu_cores)),
      pair("Available RAM", "זיכרון פנוי", quantitative(hardware.available_ram_mib, "MiB")),
      ...(hardware.vram_mib > 0 ? [pair("GPU memory", "זיכרון גרפי", quantitative(hardware.vram_mib, "MiB"))] : []),
      pair("Current load", "עומס נוכחי", quantitative(hardware.load_percent, "%")),
      pair("Models", "מודלים", (worker.models || []).map(named).filter(Boolean).join(", ") || null),
    ]));
}

export function clusterLearning(projectPath, signal) {
  const path = "cluster/" + projectPath + "/learning";
  const content = el("div", {class:"stack"}, empty("Loading learning status…", "מצב הלמידה בטעינה…"));
  const feedback = el("p", {class:"muted learning-feedback", role:"status"});
  const section = panel(t("Continuous learning", "למידה רציפה"), feedback, content);
  section.classList.add("learning-dashboard");
  let timer;
  let available = false;
  let request;
  let fingerprint;
  let mutating = false;

  signal.addEventListener("abort", () => clearTimeout(timer), {once:true});

  function showNotice(en, he) {
    fingerprint = undefined;
    content.replaceChildren(empty(en, he));
  }

  function unavailable() {
    available = false;
    clearTimeout(timer);
    feedback.textContent = "";
    showNotice("Learning status could not be loaded.", "טעינת מצב הלמידה נכשלה.");
  }

  function focusAction(action) {
    if (action) [...content.querySelectorAll("[data-learning-action]")].find(node =>
      node.dataset.learningAction === action)?.focus({preventScroll:true});
  }

  function refresh(registered = available) {
    available = registered;
    clearTimeout(timer);
    if (!available) {
      feedback.textContent = "";
      showNotice("Select a registered shared project.", "יש לבחור פרויקט משותף רשום.");
      return;
    }
    if (request || mutating || signal.aborted) return request;
    const read = suffix => api(path + suffix, "GET", undefined, signal, {allowMissing:true, localErrors:true});
    request = read("").then(async data => {
      if (typeof data.policy.adaptive_enabled !== "boolean") return data;
      const [proposals, runtime] = await Promise.all([read("/proposals").catch(() => null),
        read("/runtime-policies").catch(() => null)]);
      return {...data, proposals:proposals?.proposals, runtimePolicies:runtime?.policies};
    })
      .then(data => {
        if (signal.aborted || !available || mutating) return;
        const current = JSON.stringify(data);
        if (current !== fingerprint) {
          const focused = content.contains(document.activeElement) ? document.activeElement.dataset.learningAction : null;
          render(data);
          fingerprint = current;
          focusAction(focused);
        }
      })
      .catch(error => {
        if (signal.aborted || !available || mutating) return;
        if (error.status === 404) showNotice("Learning status is unavailable on this coordinator.", "מצב הלמידה אינו זמין במתאם הזה.");
        else showNotice("Learning status could not be loaded.", "טעינת מצב הלמידה נכשלה.");
      })
      .finally(() => {
        request = undefined;
        if (available && !signal.aborted && !mutating) timer = setTimeout(refresh, 15_000);
      });
    return request;
  }

  async function update(control, method, body, action = "") {
    if (mutating || control.disabled) return;
    const pending = request;
    mutating = true;
    content.querySelectorAll("button").forEach(node => { node.disabled = true; });
    feedback.textContent = t("Saving…", "שומר…");
    try {
      await api(path + action, method, body, signal, {localErrors:true});
      if (!signal.aborted) feedback.textContent = t("Learning state updated.", "מצב הלמידה עודכן.");
    } catch (error) {
      if (!signal.aborted) feedback.textContent = error.status === 409
        ? t("The learning state changed. Review the current settings before trying again.", "מצב הלמידה השתנה. יש לבדוק את ההגדרות העדכניות לפני ניסיון נוסף.")
        : t("The coordinator rejected the action.", "המתאם דחה את הפעולה.");
    } finally {
      await pending;
      mutating = false;
      if (!signal.aborted) {
        fingerprint = undefined;
        await refresh();
        if (document.activeElement === document.body) focusAction(control.dataset.learningAction);
      }
    }
  }

  function confirmAction(description, caption, id, path, body, style) {
    const submit = el("button", {type:"submit", class:style, "data-learning-action":id}, caption);
    return el("form", {class:"form learning-confirm", onsubmit:event => {
      event.preventDefault();
      update(submit, "POST", body, path);
    }}, field(description, el("input", {type:"checkbox", required:true})), actions(submit));
  }

  function render(data) {
    const {policy, status, champion, experiments, workers, budget} = data;
    const active = experiments.filter(row => row.state === "running");
    const history = experiments.filter(row => row.state !== "running");
    const ready = history.filter(row => row.state === "reviewable").length;
    const hasAdaptive = typeof policy.adaptive_enabled === "boolean";
    const scheduling = data.adaptive_wait ? adaptiveLabel(data.adaptive_wait) : policy.adaptive_enabled &&
      (!policy.enabled ? t("Resume learning to schedule a study.","יש לחדש את הלמידה כדי לתזמן מחקר.") :
        !active.length && !workers.some(worker => worker.eligible) ? t("Waiting for an eligible worker.","בהמתנה למחשב שעומד בדרישות.") : null);
    const managed = Boolean(data.personal_control);
    const quotaOpen = Boolean(content.querySelector("[data-personal-quota-reset][open]"));
    const openDetails = new Set([...content.querySelectorAll("[data-learning-detail][open]")].map(row => row.dataset.learningDetail));
    const opened = new Set([...content.querySelectorAll("details[open][data-experiment]")].map(row => row.dataset.experiment));
    const openWorkers = new Set([...content.querySelectorAll("details[open][data-learning-worker]")].map(row => row.dataset.learningWorker));
    const openRetire = new Set([...content.querySelectorAll("details[open][data-learning-retire]")].map(row => row.dataset.learningRetire));
    const pause = button(policy.enabled ? t("Pause learning", "השהיית למידה") : t("Resume learning", "חידוש למידה"),
      event => update(event.currentTarget, "PATCH", {enabled:!policy.enabled, generation:policy.generation}), policy.enabled ? "" : "primary");
    pause.dataset.learningAction = "state";
    const selection = button(policy.auto_promote ? t("Require review", "דרישת אישור") : t("Enable automatic selection", "הפעלת בחירה אוטומטית"),
      event => update(event.currentTarget,"PATCH", {enabled:policy.enabled, generation:policy.generation, auto_promote:!policy.auto_promote}));
    selection.dataset.learningAction = "policy";
    const adaptive = hasAdaptive && button(policy.adaptive_enabled ? t("Turn off adaptive research","כיבוי מחקר מסתגל") :
      t("Enable adaptive research","הפעלת מחקר מסתגל"), event => update(event.currentTarget,"PATCH",
      {enabled:policy.enabled, generation:policy.generation, adaptive_enabled:!policy.adaptive_enabled}));
    if (adaptive) adaptive.dataset.learningAction = "adaptive";
    function experiment(row) {
      const body = {generation:policy.generation, experiment_id:row.id};
      const promote = row.state === "reviewable" && confirmAction(
        t("Use this candidate in subsequent research experiments.", "שימוש במועמד הזה בניסויי מחקר עתידיים."),
        t("Select for research", "בחירה למחקר"), "promote-" + row.id, "/promote", body);
      const retire = ["running", "reviewable"].includes(row.state) && el("details", {class:"note", "data-learning-retire":row.id,
        open:openRetire.has(row.id)},
        el("summary", {}, t("Close this experiment", "סגירת הניסוי")), confirmAction(
          t("End this experiment and continue with other hypotheses.", "סיום הניסוי ומעבר להשערות אחרות."),
          t("Retire experiment", "הפסקת ניסוי"), "retire-" + row.id, "/retire", body, "danger"));
      return experimentCard(row, opened.has(row.id), [promote, retire]);
    }
    const rollback = champion && el("details", {class:"note", "data-learning-rollback":"", open:Boolean(content.querySelector("[data-learning-rollback][open]"))},
      el("summary", {}, t("Research rollback", "שחזור גרסת מחקר")),
      confirmAction(t("Restore the previous research selection.", "שחזור הבחירה הקודמת ששימשה למחקר."),
        t("Restore prior research selection", "שחזור בחירת המחקר הקודמת"), "restore", "/rollback",
        {generation:policy.generation}, "danger"));
    const workerRows = workers.map(worker => {
      const row = learningWorker(worker);
      row.open = openWorkers.has(worker.id);
      return row;
    });
    content.replaceChildren(
      managed && personalLearning(data, update, confirmAction, quotaOpen),
      managed && rollback,
      !managed && el("div", {class:"learning-overview"},
        el("div", {class:"learning-heading"}, statusTag(status), el("bdi", {}, projectPath.split("/").at(-1))),
        facts([
          pair("Research selection", "אסטרטגיית המחקר שנבחרה", champion ? label(variants, named(champion.variant)) : t("Default baseline", "גרסת בסיס כברירת מחדל")),
          ...(champion ? [pair("Selected model", "המודל שנבחר", named(champion.model)),
            pair("Selection revision", "גרסת הבחירה", short(champion.revision))] : []),
          pair("Research selection policy", "מדיניות בחירה למחקר", policy.auto_promote ? t("Automatic after evaluation", "אוטומטית לאחר הערכה") : t("Review required", "נדרש אישור")),
          pair("Results awaiting review", "תוצאות הממתינות לאישור", format(ready)),
          ...(hasAdaptive ? [pair("Adaptive research","מחקר מסתגל", policy.adaptive_enabled ? t("On","פעיל") : t("Off","כבוי"))] : []),
          ...(hasAdaptive && scheduling ? [pair("Scheduling status","מצב התזמון",scheduling)] : []),
          ...(budget?.project ? [pair("Daily project tokens reserved (UTC)", "טוקנים ששוריינו היום לפרויקט (UTC)",
            `\u2066${format(budget.project.reserved)} / ${format(budget.project.limit)}\u2069`)] : []),
        ]), actions(pause, selection, adaptive), rollback),
      el("div", {class:"schedule-dashboard"},
        el("section", {class:"learning-section"}, el("h3", {}, t("Active experiments", "ניסויים פעילים")),
          active.length ? active.map(experiment) : empty("No active experiments.", "אין ניסויים פעילים.")),
        el("section", {class:"learning-section"}, el("h3", {}, t("Learning workers", "מחשבים ללמידה")),
          workerRows.length ? workerRows : empty("No workers assigned to this project.", "אין מחשבים המשויכים לפרויקט הזה."))),
      hasAdaptive && el("div", {class:"schedule-dashboard"},
        proposalPanel(data.proposals, confirmAction, policy.enabled && policy.adaptive_enabled), runtimePanel(data.runtimePolicies)),
      el("section", {class:"learning-section"}, el("h3", {}, t("Learning history", "היסטוריית למידה")),
        learningHistoryChart(history),
        history.length ? history.map(experiment) :
          empty("No experiment decisions yet.", "טרם נרשמו החלטות על ניסויים.")));
    content.querySelectorAll("[data-learning-detail]").forEach(detail => {
      detail.open = openDetails.has(detail.dataset.learningDetail);
    });
  }

  return {section, refresh, unavailable};
}
