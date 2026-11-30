import { el } from "./dom.js";
import { t } from "./app.js";

function localLink(raw, type, label) {
  if (typeof raw !== "string") return null;
  try {
    const url = new URL(raw);
    if (
      url.protocol !== "http:" || url.hostname !== "127.0.0.1" || !url.port ||
      url.username || url.password || url.search || url.hash ||
      !new RegExp("^/" + type + "/[a-zA-Z0-9_-]{43}/(?:project\\.zip|preview\\.png)?$").test(url.pathname)
    ) return null;
    return el("a", { href: url.href, target: "_blank", rel: "noopener noreferrer" }, label);
  } catch {
    return null;
  }
}

export function engineeringDelivery(result) {
  const delivery = result?.delivery;
  const evidence = result?.engineering;
  if (!delivery || !evidence) return null;
  const links = [
    localLink(delivery.preview_url, "p", t("Open local preview", "פתיחת תצוגה מקומית")),
    localLink(delivery.download_url, "d", t("Download project ZIP", "הורדת הפרויקט כ־ZIP")),
    localLink(delivery.screenshot?.screenshot_url, "s", t("Open test screenshot", "פתיחת צילום מסך מהבדיקה")),
  ];
  const viewports = evidence.browser?.viewports?.map((row) =>
    el("li", { dir: "auto" }, `${row.width} × ${row.height} · `,
      t("passed browser checks", "בדיקות דפדפן שעברו"), ` ${row.checks.filter((check) => check.passed).length}`),
  );
  const commands = evidence.commands?.map((record) =>
    el("li", {},
      el("code", { dir: "ltr" }, record.argv.join(" ")),
      el("span", { dir: "auto" }, ` · ${t("exit", "קוד יציאה")} ${record.exit_code} · ${record.duration_ms} ms`),
      record.stdout || record.stderr
        ? el("pre", { dir: "auto" }, [record.stdout, record.stderr].filter(Boolean).join("\n"))
        : null,
    ),
  );
  return el("section", { class: "plan-criteria" },
    el("h3", {}, t("Engineering delivery", "מסירת הפרויקט")),
    el("div", { class: "row" }, links),
    el("small", { class: "muted" }, t(
      "Links are available on the broker’s machine until they expire.",
      "הקישורים זמינים במחשב שמריץ את מתווך הביצוע עד שפג תוקפם.",
    )),
    el("details", { class: "plan-evidence" },
      el("summary", {}, t("Sandbox execution evidence", "תיעוד הביצוע בסביבה המבודדת")),
      el("ul", {}, commands, viewports),
      el("p", { dir: "ltr" }, delivery.source_sha256),
    ),
  );
}

export function engineeringFailure(events) {
  const failed = events.findLast((event) => event.kind === "engineering.checked" && !event.detail.ok)?.detail;
  if (!failed) return null;
  const commands = failed.commands.filter((command) => command.exit_code !== 0);
  return el("details", { class: "plan-evidence" },
    el("summary", {}, t("Last failed sandbox check", "בדיקת הסביבה האחרונה שנכשלה")),
    commands.map((command) => el("div", {},
      el("code", { dir: "ltr" }, command.argv.join(" ")),
      el("pre", { dir: "auto" }, command.error_excerpt),
    )),
    el("p", { dir: "auto" }, failed.error || failed.browser?.error),
    failed.browser?.backend_log_excerpt ? el("pre", { dir: "auto" }, failed.browser.backend_log_excerpt) : null,
  );
}
