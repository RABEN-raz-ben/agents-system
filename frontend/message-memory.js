import { api, notify, safe, t } from "./app.js";
import { el } from "./dom.js";

export function messageMemory(project, conversation, message, signal, icon) {
  const label = t("Save to memory", "שמירה בזיכרון");
  const savedLabel = t("Saved to project memory", "נשמר בזיכרון");
  const save = el("button", { type: "button", class:"message-action message-memory", "aria-label":label, title: t(
    "Save this message for future chats in this project",
    "שמירת ההודעה לשימוש בשיחות הבאות בפרויקט הזה",
  ), onclick: safe(async () => {
    if (save.disabled) return;
    save.disabled = true;
    try {
      await api("projects/" + encodeURIComponent(project) + "/memory/quick-save", "POST", {
        conversation, message_id: message.id,
      }, signal);
      markSaved();
      notify(savedLabel);
    } finally {
      save.disabled = Boolean(message.memory_saved);
    }
  }) }, icon);

  function markSaved() {
    message.memory_saved = true;
    save.disabled = true;
    save.dataset.saved = "true";
    save.setAttribute("aria-label", savedLabel);
    save.title = savedLabel;
  }
  if (message.memory_saved) markSaved();
  return save;
}
