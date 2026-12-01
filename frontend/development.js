import { reportError } from "./error-report.js";
import { actions, brokerLink, button, el, facts } from "./dom.js";
import { t } from "./app.js";
import { engineeringRequest } from "./engineering.js";

function actionLabels() {
  return {
    build: t("Build", "בנייה"), test: t("Test", "בדיקה"),
    lint: t("Lint", "בדיקת קוד"), serve: t("Check service", "בדיקת השירות"),
  };
}

function packagesView(packages) {
  if (!packages?.length) return null;
  return el("section", {}, el("h4", {}, t("Locked dependencies", "תלויות נעולות")),
    packages.map(pkg => el("div", { class: "note" },
      el("strong", { dir: "ltr" }, pkg.name + " " + pkg.version),
      facts([[t("File", "קובץ"), pkg.filename], [t("Registry URL", "כתובת המאגר"), pkg.url],
        [t("Bytes", "בתים"), pkg.size], ["SHA-256", pkg.sha256]]))));
}

function diagnostic(code) {
  const messages = {
    authorization_required: t("An administrator must approve the package lock.", "נדרש אישור מנהל לקובץ הנעילה."),
    digest_mismatch: t("The locked digest differs from the reviewed release.", "טביעת הקובץ בנעילה אינה תואמת לגרסה שנבדקה."),
    invalid_lock: t("Check the exact versions and SHA-256 pins in requirements.lock.", "יש לבדוק את הגרסאות וטביעות SHA-256 בקובץ הנעילה."),
    unapproved_dependency: t("A dependency is outside the reviewed package catalog.", "אחת התלויות אינה כלולה בקטלוג שנבדק."),
    unsupported_manifest: t("This package manifest has no supported adapter.", "לקובץ הגדרת החבילות הזה אין מתאם נתמך."),
    unsupported_project_layout: t("No registered adapter matches this project layout.", "מבנה הפרויקט אינו תואם למתאם רשום."),
    undeclared_dependency: t("The program imports a dependency missing from the lock.", "התוכנית מייבאת תלות שאינה נמצאת בנעילה."),
    review_declared_dependency: t("Check the declared dependency and its installation.", "יש לבדוק את התלות שהוצהרה ואת התקנתה."),
    incomplete_tests: t("The runner did not report a complete test result.", "מריץ הבדיקות לא החזיר תוצאה מלאה."),
    command_failed: t("The command failed.", "הפקודה נכשלה."),
  };
  return messages[code] ?? code;
}

function runReceipt(info) {
  const artifact = info.artifact;
  const browser = info.browser;
  return el("section", { class: "plan-criteria" },
    el("h4", {}, t("Run receipt", "תוצאת הרצה")),
    facts([
      [t("Action", "פעולה"), actionLabels()[info.action]], [t("Result", "תוצאה"), info.ok ? t("Passed", "עבר") : t("Failed", "נכשל")],
      [t("Revision", "גרסה"), info.revision], [t("Lock", "נעילה"), info.lock_id], [t("Image", "תמונה"), info.image_id],
    ]),
    el("ol", {}, (info.steps ?? []).map(step => el("li", {},
      el("code", { dir: "ltr" }, step.argv.join(" ")), " · ", t("Exit", "קוד יציאה"), " ", String(step.exit_code),
      " · ", String(step.duration_ms), " ms",
      step.diagnostic ? el("p", { dir: "auto" }, diagnostic(step.diagnostic)) : null))),
    artifact ? facts([[t("Artifact SHA-256", "טביעת הארטיפקט"), artifact.sha256],
      [t("Files in archive", "קבצים בארכיון"), artifact.files], [t("Archive bytes", "גודל הארכיון בבתים"), artifact.bytes]]) : null,
    info.delivery ? brokerLink(info.delivery.download_url, "d", t("Download build ZIP", "הורדת הארכיון שנבנה")) : null,
    info.tests ? facts([
      [t("Tests run", "בדיקות שהורצו"), info.tests.run], [t("Failures", "כישלונות"), info.tests.failures],
      [t("Errors", "שגיאות"), info.tests.errors], [t("Skipped", "בדיקות שדולגו"), info.tests.skipped],
    ]) : null,
    browser ? el("p", {}, browser.passed ? t("Browser check passed", "בדיקת הדפדפן עברה") : t("Browser check failed", "בדיקת הדפדפן נכשלה"),
      browser.error ? [" · ", el("bdi", {}, browser.error)] : null) : null);
}

export function developmentEnvironment(project, admin, signal) {
  const detail = el("div", { class: "stack" });
  const feedback = el("p", { role: "status", class: "muted" });
  const history = el("div", {});
  const controls = el("div", { class: "actions" });
  const request = (endpoint, operation, args, approval) =>
    engineeringRequest(project, endpoint, "environment." + operation, args, signal, approval);
  let busy = false;
  function control(label, work, style = "") {
    return button(label, async () => {
      if (busy || signal.aborted) return;
      busy = true;
      const buttons = [inspect, ...controls.querySelectorAll("button")];
      buttons.forEach(item => { item.disabled = true; });
      feedback.textContent = t("Working…", "הפעולה מתבצעת…");
      try {
        await work();
        feedback.textContent = "";
      } catch (error) {
        if (!signal.aborted) {
          reportError(error, "Development action");
          feedback.textContent = error.message;
          controls.replaceChildren();
        }
      } finally {
        busy = false;
        buttons.forEach(item => { item.disabled = false; });
      }
    }, style);
  }
  async function inspectProject() {
    controls.replaceChildren();
    detail.replaceChildren();
    history.replaceChildren();
    show(await request("actions", "inspect", {}));
  }
  const inspect = control(t("Inspect environment", "בדיקת הסביבה"), inspectProject);

  function show(info, reviewedToken) {
    const args = { revision: info.revision, lock_id: info.lock_id };
    const supported = info.status === "supported";
    detail.replaceChildren(facts([
      [t("Project", "פרויקט"), project], [t("Profile", "פרופיל"), info.profile],
      [t("Languages", "שפות"), info.languages?.join(", ")], [t("Frameworks", "סביבות פיתוח"), info.frameworks?.join(", ")],
      [t("Status", "מצב"), supported ? t("Supported", "נתמך") : t("Unsupported", "אינו נתמך")],
      [t("Revision", "גרסה"), args.revision], [t("Lock", "נעילה"), args.lock_id], [t("Image", "תמונה"), info.image_id],
    ]));
    const packages = packagesView(info.packages);
    if (packages) detail.append(packages);
    if (info.diagnostics?.length) detail.append(el("section", {},
      el("h4", {}, t("Diagnostics", "אבחון")), el("ul", {}, info.diagnostics.map(code => el("li", { dir: "auto" }, diagnostic(code))))));
    controls.replaceChildren();
    if (!supported) return;
    const allowed = (info.actions ?? []).filter(action => Object.hasOwn(actionLabels(), action));
    if (!info.approved && info.packages?.length) {
      if (!admin) {
        detail.append(el("p", {}, t("Administrator approval is required for these dependencies.", "נדרש אישור מנהל לתלויות האלה.")));
        return;
      }
      if (!reviewedToken) {
        controls.append(control(t("Review dependency acquisition", "סקירת הורדת התלויות"), async () => {
          const challenge = await request("approval", "acquire", args);
          if (challenge.project !== project || challenge.operation !== "environment.acquire" ||
              challenge.arguments?.revision !== args.revision || challenge.arguments?.lock_id !== args.lock_id ||
              challenge.review?.revision !== args.revision || challenge.review?.lock_id !== args.lock_id ||
              !/^[0-9a-f]{64}$/.test(challenge.approval))
            throw Error(t("The reviewed environment changed. Inspect it again.", "הסביבה שנבדקה השתנתה. יש לבדוק אותה שוב."));
          show(challenge.review, challenge.approval);
        }));
      } else {
        controls.append(control(t("Approve and acquire dependencies", "אישור והורדת התלויות"), async () => {
          const acquired = await request("actions", "acquire", args, reviewedToken);
          if (!acquired.approved || acquired.revision !== args.revision || acquired.lock_id !== args.lock_id)
            throw Error(t("The acquisition receipt does not match the reviewed lock.", "תוצאת ההורדה אינה תואמת לנעילה שנבדקה."));
          await inspectProject();
          history.replaceChildren(el("section", {}, el("h4", {}, t("Acquisition receipt", "תוצאת הורדת התלויות")),
            el("ul", {}, acquired.packages.map(pkg => el("li", {}, el("bdi", {}, pkg.filename),
              " · ", String(pkg.size), " B · ", pkg.cached ? t("Cache hit", "נמצא במטמון") : t("Acquired", "התקבל"))))));
        }, "primary"), control(t("Cancel review", "ביטול הסקירה"), inspectProject));
      }
      return;
    }
    if (!info.image_id) {
      detail.append(el("p", {}, t("A pinned execution image is required to run this profile.", "להרצת הפרופיל נדרשת תמונת ביצוע מוצמדת.")));
      return;
    }
    for (const action of allowed) {
      controls.append(control(actionLabels()[action], async () => {
        const receipt = await request("actions", "run", { ...args, action });
        if (receipt.action !== action || receipt.revision !== args.revision || receipt.lock_id !== args.lock_id ||
            receipt.image_id !== info.image_id || typeof receipt.ok !== "boolean")
          throw Error(t("The receipt does not match the selected environment.", "התוצאה אינה תואמת לסביבה שנבחרה."));
        history.replaceChildren(runReceipt(receipt));
      }));
    }
  }
  return el("details", { class: "panel conversation-create" },
    el("summary", {}, t("Development environment", "סביבת פיתוח")),
    actions(inspect), feedback, detail, controls, history);
}
