import { api, safe, t } from "./app.js";
import { el, field } from "./dom.js";

export function messageMemory(project, conversation, message, signal) {
  const title = el("input", { maxlength: 256, required: true, dir: "auto" });
  const category = el("select", {}, [
    ["decision", t("Decision", "החלטה")], ["requirement", t("Requirement", "דרישה")],
    ["constraint", t("Constraint", "אילוץ")], ["issue", t("Known issue", "בעיה ידועה")],
  ].map(([value, label]) => el("option", { value }, label)));
  const context = el("input", { type: "checkbox" });
  const submit = el("button", { type: "submit" }, t("Save selected message", "שמירת ההודעה שנבחרה"));
  const status = el("div", { role: "status" });
  const form = el("form", { class: "form", onsubmit: safe(async () => {
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      if (!crypto.subtle) throw Error(t("Use HTTPS or loopback to verify this message.", "יש להשתמש ב־HTTPS או בחיבור מקומי כדי לאמת את ההודעה."));
      const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(message.content)));
      const digest = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
      const saved = await api("projects/" + encodeURIComponent(project) + "/memory/from-conversation", "POST", {
        conversation, message_id: message.id, expected_sha256: digest, title: title.value, category: category.value,
        model_context: context.checked,
      }, signal);
      form.hidden = true;
      status.textContent = t("Saved to project memory", "נשמר בזיכרון הפרויקט") + " · " + saved.title;
    } finally { submit.disabled = false; }
  }) }, field(t("Memory title", "כותרת לרשומת הזיכרון"), title), field(t("Memory category", "סוג רשומת הזיכרון"), category),
  field(t("Allow this message in future model context", "לאפשר גישה להודעה בהקשר של הרצות מודל עתידיות"), context), submit);
  return el("details", {}, el("summary", {}, t("Save message to project memory", "שמירת הודעה בזיכרון הפרויקט")), form, status);
}
