import { el } from "./dom.js";

const hebrewLabels = {
  manager: "מנהל",
  workflow: "מיומנות מקומית",
  research: "מחקר",
  software_engineer: "הנדסת תוכנה",
  quality_assurance: "אבטחת איכות",
  devops: "תשתיות",
  data_analyst: "ניתוח נתונים",
  security_reviewer: "סקירת אבטחה",
  memory: "זיכרון",
  automation: "אוטומציה",
};

export function agentName(id, agents, t) {
  const name = agents.find((agent) => agent.id === id)?.label || id;
  return t(name, hebrewLabels[id] || name);
}

export function executionTree(events, agents, t, taskStatus) {
  const nodes = new Map();
  for (const e of events) {
    if (!e.kind.startsWith("node.") || !e.detail.node_id) continue;
    if (e.kind === "node.retry") continue;
    nodes.set(e.detail.node_id, { ...e.detail, status: e.kind.slice(5) });
  }
  if (["interrupted", "failed", "cancelled"].includes(taskStatus)) {
    for (const node of nodes.values())
      if (node.status === "started") node.status = taskStatus;
  }
  if (!nodes.size) return null;
  const status = {
    interrupted: t("Interrupted", "נקטע"),
    started: t("Running", "בביצוע"),
    completed: t("Complete", "הסתיים"),
    failed: t("Failed", "נכשל"),
    cancelled: t("Stopped", "נעצר"),
  };
  function branch(node) {
    const children = [...nodes.values()].filter(
      (n) => n.parent_id === node.node_id,
    );
    return el(
      "li",
      {},
      el(
        "div",
        { class: "agent-node" },
        el("span", { class: "dot " + node.status, "aria-hidden": "true" }),
        el("strong", { dir: "auto" }, node.assigned_role || agentName(node.agent, agents, t)),
        el("small", {}, status[node.status] || node.status),
      ),
      children.length ? el("ul", {}, children.map(branch)) : null,
    );
  }
  const root = [...nodes.values()].filter((n) => !n.parent_id);
  return el(
    "ul",
    { class: "execution", "aria-label": t("Agent hierarchy", "עץ הסוכנים") },
    root.map(branch),
  );
}
