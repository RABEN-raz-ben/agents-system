import {el} from "./dom.js";

export function depthLabel(t, value) {
  return {weak:t("Light", "קל"), medium:t("Medium", "בינוני"), strong:t("High", "גבוה")}[value];
}

export function strengthLabel(t, value) {
  return {weak:t("Weak", "חלש"), medium:t("Medium", "בינוני"), strong:t("Strong", "חזק")}[value];
}

export function strengthPicker(t, policy, attrs = {}, maxWorkers = Infinity) {
  const picker = el("select", {"aria-label":t("Execution strength", "עוצמת ביצוע"), ...attrs},
    Object.entries(policy.caps).map(([value, ceiling]) => {
      const cap = Math.min(ceiling, maxWorkers);
      const limit = cap === 1 ? t("Up to 1 sub-agent", "עד תת־סוכן אחד")
        : t(`Up to ${cap} sub-agents`, `עד ${cap} תתי־סוכנים`);
      return el("option", {value}, strengthLabel(t, value), " · ", limit);
    }));
  picker.value = policy.default;
  return picker;
}

export function plannedTeam(t, run, caps) {
  const cap = caps?.[run.strength];
  if (!cap || !run.plan?.nodes) return null;
  const agents = run.plan.nodes.filter(node => node.agent !== "manager" && node.kind !== "skill");
  const assigned = new Set(agents.map(node => node.agent)).size;
  const label = strengthLabel(t, run.strength);
  const size = cap === 1
    ? t(`${assigned} of 1 sub-agent`, `${assigned} מתוך תת־סוכן אחד`)
    : t(`${assigned} of ${cap} sub-agents`, `${assigned} מתוך ${cap} תתי־סוכנים`);
  return el("p", {class:"plan-team"}, t("Team size", "גודל הצוות"), " · ", size, " · ", label);
}
