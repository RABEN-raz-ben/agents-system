import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";

const stateLabels = {
  paused: ["Paused", "מושהית"], waiting: ["Waiting", "ממתינה"], running: ["Running", "פעילה"],
  failed: ["Failed", "נכשל"], rejected: ["Rejected", "נדחה"], inconclusive: ["Inconclusive", "ללא הכרעה"],
  reviewable: ["Ready for review", "ממתין לאישור"], promoted: ["Selected for research", "נבחר למחקר"],
  rolled_back: ["Rolled back", "בוטלה הבחירה"],
  retired: ["Retired", "הופסק"],
  queued: ["Queued", "בתור"], leased: ["Assigned", "הוקצה"], succeeded: ["Completed", "הושלם"],
  cancelled: ["Cancelled", "בוטל"], pending: ["Pending", "ממתין"],
  stopped: ["Stopped", "הסתיימה ביוזמת המפעיל"], complete: ["Finished", "הסתיים"],
  expired: ["Expired", "תוקף המחזור פג"], active: ["Active", "פעילה"], superseded: ["Replaced", "הוחלפה"],
  restore_hold: ["Held after recovery", "מושהית לאחר שחזור"],
};
const stages = {
  exploratory: ["Exploratory screening", "סינון ראשוני"],
  development: ["Development", "פיתוח"], fresh: ["Fresh evaluation", "הערכה חדשה"],
  regressions: ["Regression checks", "בדיקות רגרסיה"],
};
const arms = { baseline: ["Baseline", "גרסת בסיס"], candidate: ["Candidate", "מועמד"] };
const profiles = { light: ["Eco", "חסכוני"], balanced: ["Balanced", "מאוזן"], dedicated: ["Performance", "ביצועים"] };
const areas = {
  strategy: ["Execution strategy", "אסטרטגיית ביצוע"],
  reasoning_planning: ["Reasoning and planning", "חשיבה ותכנון"], dynamic_agents: ["Dynamic agents", "סוכנים דינמיים"],
  model_routing: ["Model routing", "בחירת מודלים"],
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
};
const sessionReasons = {
  operator_paused: ["Paused by the operator", "הושהתה על ידי המפעיל"],
  operator_stopped: ["Stopped by the operator", "הופסקה על ידי המפעיל"],
  session_expired: ["The 24-hour window ended", "חלון 24 השעות הסתיים"],
  study_catalog_complete: ["All available checks for this model were completed.",
    "הושלמו הבדיקות הזמינות עבור המודל הזה."],
  active_budget_limit: ["The next batch exceeds the remaining time", "אין די זמן פנוי לביצוע המנה הבאה"],
  waiting_for_work: ["Waiting for an eligible batch", "ממתינה למנת עבודה מתאימה"],
  waiting_for_selected_worker: ["Waiting for the selected computer", "ממתינה למחשב המשויך"],
  no_online_worker: ["No enrolled computer is online", "אין מחשב מורשה שמחובר כעת"],
  worker_upgrade_required: ["The worker needs an update", "נדרש עדכון למחשב המבצע"],
  worker_profile_limit: ["The worker allows a lower performance profile", "המחשב מאפשר פרופיל ביצועים נמוך יותר"],
  user_active: ["The computer is in use", "המחשב נמצא בשימוש"],
  idle_unavailable: ["Idle status is unavailable", "מצב חוסר הפעילות אינו זמין"],
  idle_unknown: ["The operating system did not report idle status", "מערכת ההפעלה לא דיווחה על פעילות המשתמש"],
  cooldown: ["Waiting for the computer to stabilize", "ממתינה להתייצבות המחשב"],
  learning_rest: ["Short break between checks to reduce computer load", "הפסקה קצרה בין בדיקות כדי להפחית עומס על המחשב"],
  swap_pressure: ["Swap activity is high", "עומס על זיכרון ההחלפה"],
  gpu_memory: ["Insufficient graphics memory", "אין די זיכרון גרפי פנוי"],
  gpu_busy: ["The graphics processor is busy", "המעבד הגרפי עסוק"],
  foreground_work: ["A regular task is waiting", "משימה רגילה ממתינה לביצוע"],
  worker_unavailable: ["Computer unavailable", "המחשב אינו זמין"],
  paused_after_restore: ["Paused after database recovery", "הושהתה לאחר שחזור מסד הנתונים"],
  waiting_for_budget: ["Waiting for daily quota", "ממתינה לחידוש המכסה היומית"],
  incompatible_experiment: ["Resume with the experiment’s profile and idle settings", "להמשך הניסוי נדרשים הפרופיל והגדרות חוסר הפעילות המקוריים"],
  pinned_worker_unavailable: ["Waiting for the computer running this comparison", "ממתינה למחשב שאליו שויכה ההשוואה"],
  waiting_for_review: ["An experiment is awaiting review", "ניסוי ממתין לסקירה"],
  no_compatible_model: ["No compatible approved model is available", "אין מודל מאושר ותואם זמין"],
  no_new_hypotheses: ["No new eligible hypothesis", "לא נמצאה השערה חדשה שמתאימה לתנאים"],
};

function duration(seconds) {
  const minutes = Math.floor(seconds / 60);
  return [minutes, seconds % 60].map(value => String(value).padStart(2, "0")).join(":");
}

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
const ratio = (first, second) => "\u2066" + first + " / " + second + "\u2069";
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

function measuredCohort(stage, result) {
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
    ]));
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
      el("div", {class:"learning-comparisons"},
        el("div", {class:"learning-cohort"}, facts(strategyFacts("Baseline", "גרסת בסיס", row.baseline))),
        el("div", {class:"learning-cohort"}, facts(strategyFacts("Candidate", "מועמד", row.candidate)))),
      row.phases?.length ? el("ul", {class:"learning-phases", "aria-label":t("Experiment phases", "שלבי הניסוי")},
        row.phases.map(phase => el("li", {}, phaseName(phase), el("span", {class:"actions"},
          Number.isFinite(phase.total) && Number.isFinite(phase.completed) ?
            el("bdi", {dir:"ltr", class:"muted"}, format(phase.completed) + " / " + format(phase.total)) : null,
          statusTag(phase.status))))) : null,
      cohorts.length ? el("div", {class:"learning-comparisons"}, cohorts.map(stage => measuredCohort(stage, row.metrics[stage]))) : null,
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

export function clusterLearning(projectPath, signal, {quick = false} = {}) {
  const path = "cluster/" + projectPath + "/learning";
  const content = el("div", {class:"stack"}, empty("Loading learning status…", "מצב הלמידה בטעינה…"));
  const feedback = el("p", {class:"muted learning-feedback", role:"status"});
  const section = panel(t("Continuous learning", "למידה רציפה"), feedback, content);
  section.classList.add("learning-dashboard");
  if (quick) section.classList.add("learning-quick");
  let timer;
  let available = false;
  let request;
  let fingerprint;
  let mutating = false;
  let defaultsLoaded = false;
  let optionsOpen = false;
  const draft = {duration:"15", custom:15, profile:"balanced", worker:"", idle_only:false, auto_resume:true};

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
    request = api(path, "GET", undefined, signal, {allowMissing:true, localErrors:true})
      .then(async data => {
        if (!quick && Array.isArray(data.sessions)) {
          try {
            const runtime = await api(path + "/runtime-policies", "GET", undefined, signal, {allowMissing:true, localErrors:true});
            data.runtimePolicies = runtime.policies;
          } catch {
            data.runtimePolicies = null;
          }
        }
        return data;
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

  function sessionCard(rows, workers, policy, experiments) {
    const current = rows[0];
    const open = current && ["running", "waiting", "paused"].includes(current.state);
    const summary = row => facts([
      pair("Profile", "פרופיל", label(profiles, row.profile)),
      pair("Active time used / allocated", "זמן עבודה שנוצל / הוקצה", ratio(duration(row.active_seconds), duration(row.duration_seconds))),
      pair("Time available for new work", "זמן זמין לעבודה נוספת", duration(row.remaining_seconds)),
      pair("Waiting time", "זמן המתנה", duration(row.waiting_seconds)),
      pair("Worker compute time", "זמן מחשוב מצטבר", duration(row.compute_seconds)),
      pair("Current computer", "מחשב נוכחי", row.active_worker || row.worker),
      pair("Current model", "מודל נוכחי", row.active_model),
      pair("Hypothesis", "השערה", row.active_hypothesis),
      pair("Batches graded", "מנות שנבדקו", format(row.completed)),
      pair("Passed / failed", "הצלחות / כישלונות", ratio(format(row.passed), format(row.failed))),
      pair("Tokens reported / reserved", "טוקנים שדווחו / שוריינו", ratio(format(row.reported_tokens), format(row.reserved_tokens))),
      pair("Attempts without a token report", "ניסיונות ללא דיווח טוקנים", format(row.unknown_tokens)),
      pair("Available until", "בתוקף עד", date(row.expires_at)),
    ]);
    const command = (action, en, he, style) => el("button", {type:"button", class:style,
      "data-learning-action":"session-" + action, onclick:event =>
        update(event.currentTarget, "POST", {action}, "/sessions/" + current.id)}, t(en, he));
    const choice = (name, options) => {
      const select = el("select", {name, "data-learning-action":"session-" + name}, options.map(([value, title]) =>
        el("option", {value}, title)));
      select.value = draft[name];
      select.addEventListener("change", () => { draft[name] = select.value; });
      return select;
    };
    const check = name => el("input", {name, type:"checkbox", checked:draft[name], "data-learning-action":"session-" + name,
      onchange:event => { draft[name] = event.currentTarget.checked; }});
    function levels() {
      const descriptions = {
        light: t("Uses less computing power", "משתמש פחות במשאבי המחשב"),
        balanced: t("Recommended for most computers", "מומלץ לרוב המחשבים"),
        dedicated: t("For a dedicated computer", "מתאים למחשב ייעודי"),
      };
      return el("fieldset", {class:"learning-levels"}, el("legend", {}, t("Learning level", "רמת למידה")),
        Object.keys(profiles).map(value => el("label", {class:"learning-level"},
          el("input", {type:"radio", name:"learning-profile", value, checked:draft.profile === value,
            "data-learning-action":"session-profile-" + value, onchange:event => { draft.profile = event.currentTarget.value; }}),
          el("span", {class:"learning-level-copy"}, el("strong", {}, label(profiles, value)),
            el("span", {}, descriptions[value])))));
    }
    function startForm() {
      const minutes = choice("duration", [["15", t("15 minutes", "15 דקות")], ["30", t("30 minutes", "30 דקות")],
        ["60", t("1 hour", "שעה")], ["180", t("3 hours", "3 שעות")], ["custom", t("Custom", "מותאם אישית")]]);
      const custom = el("input", {name:"custom", type:"number", min:1, max:480, step:1, value:draft.custom,
        "data-learning-action":"session-custom", oninput:event => { draft.custom = event.currentTarget.value; }});
      const customField = field(t("Custom minutes", "מספר דקות"), custom);
      const toggleCustom = () => {
        customField.hidden = minutes.value !== "custom";
        custom.disabled = customField.hidden;
        custom.required = !custom.disabled;
      };
      minutes.addEventListener("change", toggleCustom);
      toggleCustom();
      const submit = el("button", {type:"submit", class:"primary", "data-learning-action":"session-start"}, quick ? t("Start learning", "התחלת למידה") : t("Start", "התחלה"));
      const roster = workers.map(worker => [worker.id, worker.id]);
      if (draft.worker && !roster.some(([id]) => id === draft.worker)) draft.worker = "";
      const settings = [
        field(t("Active learning time", "משך למידה פעיל"), minutes), customField,
        field(t("Computer", "מחשב"), choice("worker", [["", t("Automatic", "בחירה אוטומטית")], ...roster])),
        el("label", {class:"learning-check"}, check("idle_only"), t("Only when idle", "רק כשהמחשב פנוי")),
        el("label", {class:"learning-check"}, check("auto_resume"), t("Resume automatically", "חידוש אוטומטי")),
      ];
      const options = el("details", {class:"learning-options", open:optionsOpen},
        el("summary", {}, t("More options", "אפשרויות נוספות")), el("div", {class:"stack"}, settings));
      options.addEventListener("toggle", () => { optionsOpen = options.open; });
      const selectedTime = () => {
        const value = draft.duration === "custom" ? draft.custom : draft.duration;
        const time = t(`${value} min of active learning`, `${value} דקות למידה בפועל`);
        return time + " · " + (draft.idle_only ? t("Only when idle", "רק כשהמחשב פנוי") :
          t("May run while the computer is in use", "יכול לפעול גם כשהמחשב בשימוש"));
      };
      const summary = el("p", {class:"muted", "data-learning-defaults":""}, selectedTime());
      for (const control of [minutes, custom]) control.addEventListener("input", () => { summary.textContent = selectedTime(); });
      options.addEventListener("change", () => { summary.textContent = selectedTime(); });
      return el("form", {class:"form", "data-learning-session":"setup", onsubmit:event => {
        event.preventDefault();
        const duration_seconds = 60 * Number(draft.duration === "custom" ? draft.custom : draft.duration);
        update(submit, "POST", {generation:policy.generation, duration_seconds, profile:draft.profile,
          worker:draft.worker || null, idle_only:draft.idle_only, auto_resume:draft.auto_resume}, "/sessions");
      }},
      quick ? levels() : field(t("Performance profile", "פרופיל ביצועים"),
        choice("profile", Object.keys(profiles).map(key => [key, label(profiles, key)]))),
      quick ? el("div", {class:"learning-start-actions"}, submit, summary) : null,
      quick ? options : settings,
      quick ? null : el("p", {class:"muted"}, t("Approved local models · External AI cost $0", "מודלים מקומיים מאושרים · עלות AI חיצוני 0 דולר")),
      quick ? null : actions(submit));
    }
    function sessionMessage(row) {
      if (!quick || row.reason !== "waiting_for_budget") return label({...readiness, ...sessionReasons}, row.reason);
      const renewal = new Date();
      renewal.setUTCHours(24, 0, 0, 0);
      const time = new Intl.DateTimeFormat(document.documentElement.lang, {dateStyle:"short", timeStyle:"short"}).format(renewal);
      if (renewal >= new Date(row.expires_at)) {
        return t(`Your results are saved. Start a new session after the daily allowance renews at ${time}.`,
          `התוצאות נשמרו. אפשר להתחיל מחזור חדש אחרי חידוש המכסה ב־${time}.`);
      }
      return t(`Your results are saved. The daily allowance renews at ${time}.`,
        `התוצאות נשמרו. המכסה היומית תתחדש ב־${time}.`);
    }
    const decisions = current && experiments.filter(item => current.experiments?.includes(item.id));
    return el("section", {class:"learning-section stack", "data-learning-session":"card"},
      quick ? null : el("h3", {}, t("Learning session", "מחזור למידה")),
      quick && !open ? startForm() : null,
      current ? el("div", {class:"note stack"},
        statusTag(current.state), current.reason ? el("p", {class:"muted"}, sessionMessage(current)) : null,
        current.draining ? el("p", {class:"muted"}, t(
          `Waiting for the active batch to finish. Lease time left ${duration(current.drain_seconds)}.`,
          `ממתינה לסיום מנת העבודה הפעילה. נותרו לחכירה ${duration(current.drain_seconds)}.`)) : null,
        quick ? el("div", {class:"learning-quick-stats"}, facts([
          pair("Checks completed", "בדיקות שהושלמו", format(current.completed)),
          pair("Passed checks", "בדיקות שעברו", format(current.passed)),
          pair("Active time", "זמן למידה בפועל", ratio(duration(current.active_seconds), duration(current.duration_seconds))),
        ])) : summary(current),
        open ? actions(current.state === "paused" ? command("resume", "Resume", "חידוש", "primary") :
          command("pause", "Pause", "השהיה", ""), command("stop", "Stop", "סיום", "danger")) :
          !quick && el("div", {class:"stack"}, el("strong", {}, t("Session summary", "סיכום המחזור")),
            decisions.length ? el("ul", {}, decisions.map(item => el("li", {}, hypothesis(item), " · ",
              label(stateLabels, item.state), item.reason ? " · " + label(reasons, item.reason) : ""))) :
              empty("No experiment batch was recorded in this session.", "לא נרשמה מנת ניסוי במחזור זה."),
            el("p", {class:"muted"}, t("Start a new session to continue a compatible partial experiment.",
              "אפשר להתחיל מחזור חדש כדי להמשיך ניסוי חלקי בתנאים תואמים.")))) : null,
      !quick && !open ? startForm() : null,
      rows.length > 1 ? el("details", {class:"note"}, el("summary", {}, t("Session history", "היסטוריית מחזורים")),
        el("ul", {}, rows.slice(1).map(row => el("li", {}, date(row.created_at), " · ", label(stateLabels, row.state),
          " · ", duration(row.active_seconds), " · ", t(`${format(row.completed)} graded batches`, `${format(row.completed)} מנות שנבדקו`))))) : null);
  }

  function runtimeCard(policies) {
    if (policies === undefined) return null;
    const rows = policies?.filter(row => ["active", "pending"].includes(row.state));
    return el("section", {class:"learning-section stack"}, el("h3", {}, t("Policies for regular tasks", "מדיניות למשימות רגילות")),
      rows?.length ? rows.map(row => el("div", {class:"note stack"},
        statusTag(row.state), facts([
          pair("Model", "מודל", row.scope.model),
          pair("Task family", "משפחת משימות", format(row.scope.family)),
          pair("Execution path", "מסלול ביצוע", row.scope.path === "worker" ? t("Distributed workflow", "תהליך מבוזר") :
            t("Local conversation", "שיחה מקומית")),
          pair("Task language", "שפת משימה", row.scope.language === "he" ? t("Hebrew", "עברית") : t("English", "אנגלית")),
          pair("Protected validation pairs / gains", "זוגות אימות מוגנים / שיפורים",
            ratio(format(row.evidence.pairs), format(row.evidence.gains))),
          pair("Context tokens", "טוקנים בהקשר", format(row.scope.context_tokens)),
          pair("Revision", "גרסה", short(row.scope.revision)),
        ]),
        el("details", {class:"note"}, el("summary", {}, t("Scope and compared settings", "תחום התאימות וההגדרות שהושוו")),
          el("div", {class:"learning-comparisons"},
            facts(strategyFacts("Baseline", "גרסת בסיס", {mode:"dynamic", settings:row.baseline})),
            facts(strategyFacts("Candidate", "מועמד", {mode:"dynamic", settings:row.candidate}))),
          facts([pair("Model digest", "מזהה תוכן המודל", short(row.scope.model_digest)),
            pair("Protected dataset digest", "מזהה תוכן מדגם האימות", short(row.evidence.dataset_digest)),
            pair("Review digest", "מזהה תוכן הסקירה", short(row.review_digest))])),
        confirmAction(
          row.state === "pending" ? t("I reviewed the evidence for this scope.", "בדקתי את הראיות עבור תחום זה.") :
            t("Restore the previous settings for new tasks.", "שחזור ההגדרות הקודמות למשימות חדשות."),
          row.state === "pending" ? t("Approve for matching tagged tasks", "אישור למשימות מסווגות תואמות") : t("Roll back", "שחזור"),
          "runtime-" + row.id, "/runtime-policies/" + row.id + (row.state === "pending" ? "/approve" : "/rollback"),
          {review_digest:row.review_digest}, row.state === "pending" ? "primary" : "danger"))) :
        policies ? empty("No active or pending runtime policy.", "אין מדיניות פעילה או ממתינה לאישור עבור משימות רגילות.") :
          empty("Runtime policies are unavailable.", "מדיניות למשימות רגילות אינה זמינה כרגע."));
  }

  function render(data) {
    const {policy, status, champion, experiments, workers, budget} = data;
    if (quick) {
      if (!Array.isArray(data.sessions)) {
        content.replaceChildren(empty("This coordinator does not support learning sessions.",
          "נדרש עדכון של המתאם כדי להפעיל מחזור למידה."));
        return;
      }
      if (!defaultsLoaded) {
        defaultsLoaded = true;
        const last = data.sessions[0];
        if (last && experiments.some(row => row.state === "running" && last.experiments?.includes(row.id))) {
          draft.profile = last.profile;
          draft.idle_only = last.idle_only;
          draft.auto_resume = last.auto_resume;
        }
      }
      content.replaceChildren(sessionCard(data.sessions, workers, policy, experiments));
      return;
    }
    const active = experiments.filter(row => row.state === "running");
    const history = experiments.filter(row => row.state !== "running");
    const ready = history.filter(row => row.state === "reviewable").length;
    const opened = new Set([...content.querySelectorAll("details[open][data-experiment]")].map(row => row.dataset.experiment));
    const openWorkers = new Set([...content.querySelectorAll("details[open][data-learning-worker]")].map(row => row.dataset.learningWorker));
    const openRetire = new Set([...content.querySelectorAll("details[open][data-learning-retire]")].map(row => row.dataset.learningRetire));
    const pause = button(policy.enabled ? t("Pause learning", "השהיית למידה") : t("Resume learning", "חידוש למידה"),
      event => update(event.currentTarget, "PATCH", {enabled:!policy.enabled, generation:policy.generation}), policy.enabled ? "" : "primary");
    pause.dataset.learningAction = "state";
    const selection = button(policy.auto_promote ? t("Require review", "דרישת אישור") : t("Enable automatic selection", "הפעלת בחירה אוטומטית"),
      event => update(event.currentTarget,"PATCH", {enabled:policy.enabled, generation:policy.generation, auto_promote:!policy.auto_promote}));
    selection.dataset.learningAction = "policy";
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
      Array.isArray(data.sessions) ? sessionCard(data.sessions, workers, policy, experiments) : null,
      el("div", {class:"learning-overview"},
        el("div", {class:"learning-heading"}, statusTag(status), el("bdi", {}, projectPath.split("/").at(-1))),
        facts([
          pair("Research selection", "אסטרטגיית המחקר שנבחרה", champion ? label(variants, named(champion.variant)) : t("Default baseline", "גרסת בסיס כברירת מחדל")),
          ...(champion ? [pair("Selected model", "המודל שנבחר", named(champion.model)),
            pair("Selection revision", "גרסת הבחירה", short(champion.revision))] : []),
          pair("Research selection policy", "מדיניות בחירה למחקר", policy.auto_promote ? t("Automatic after evaluation", "אוטומטית לאחר הערכה") : t("Review required", "נדרש אישור")),
          pair("Results awaiting review", "תוצאות הממתינות לאישור", format(ready)),
          ...(budget?.project ? [pair("Daily project tokens reserved (UTC)", "טוקנים ששוריינו היום לפרויקט (UTC)",
            ratio(format(budget.project.reserved), format(budget.project.limit)))] : []),
        ]), actions(!Array.isArray(data.sessions) || policy.enabled && !policy.session_managed ? pause : null, selection), rollback),
      runtimeCard(data.runtimePolicies),
      el("div", {class:"schedule-dashboard"},
        el("section", {class:"learning-section"}, el("h3", {}, t("Active experiments", "ניסויים פעילים")),
          active.length ? active.map(experiment) : empty("No active experiments.", "אין ניסויים פעילים.")),
        el("section", {class:"learning-section"}, el("h3", {}, t("Learning workers", "מחשבים ללמידה")),
          workerRows.length ? workerRows : empty("No workers assigned to this project.", "אין מחשבים המשויכים לפרויקט הזה."))),
      el("section", {class:"learning-section"}, el("h3", {}, t("Learning history", "היסטוריית למידה")),
        learningHistoryChart(history),
        history.length ? history.map(experiment) :
          empty("No experiment decisions yet.", "טרם נרשמו החלטות על ניסויים.")));
  }

  return {section, refresh, unavailable};
}
