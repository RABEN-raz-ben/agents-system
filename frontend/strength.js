import {el} from "./dom.js";

export function depthLabel(t, value) {
  return {instant:t("Quick", "מהיר"), weak:t("Light", "קל"), medium:t("Medium", "בינוני"),
    deep:t("Deep", "מעמיק"), strong:t("High", "גבוה")}[value];
}

export function depthSlider(t, policy, saved) {
  const levels = ["instant", "weak", "medium", "deep", "strong"].filter(key => key in policy.caps);
  const control = el("input", {type:"range", min:0, max:levels.length - 1, step:1,
    "aria-label":t("Depth level", "רמת העמקה")});
  control.value = String(levels.indexOf(levels.includes(saved) ? saved : policy.default));
  const value = () => levels[control.valueAsNumber];
  const current = el("strong");
  function render() {
    const label = depthLabel(t, value());
    current.textContent = label;
    control.setAttribute("aria-valuetext", label);
  }
  render();
  control.addEventListener("input", render);
  let wheelDistance = 0;
  let lastWheel = 0;
  control.addEventListener("wheel", event => {
    if (event.ctrlKey || !event.deltaY) return;
    event.preventDefault();
    if (event.timeStamp - lastWheel > 180 || Math.sign(wheelDistance) !== Math.sign(event.deltaY)) wheelDistance = 0;
    lastWheel = event.timeStamp;
    wheelDistance += event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 100 : 1);
    if (Math.abs(wheelDistance) < 45) return;
    control.valueAsNumber -= Math.sign(wheelDistance);
    wheelDistance = 0;
    control.dispatchEvent(new Event("input", {bubbles:true}));
  }, {passive:false});
  const ticks = el("div", {class:"depth-ticks", "aria-hidden":true}, levels.map(() => el("i")));
  const element = el("div", {class:"depth-picker"}, el("div", {class:"depth-heading"},
    el("span", {}, t("Depth", "העמקה")), current), control, ticks);
  return {element, control, value};
}

export function strengthLabel(t, value) {
  return {weak:t("Weak", "חלש"), medium:t("Medium", "בינוני"), strong:t("Strong", "חזק")}[value] ?? depthLabel(t, value);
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
