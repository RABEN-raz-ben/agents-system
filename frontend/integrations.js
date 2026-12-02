import { actions, button, el, facts, field, panel } from "./dom.js";
import { notify, safe, t } from "./app.js";
import { approvalCard, browserResult, researchResult } from "./integration-approvals.js";
import { effectLabel, guarded, jsonInput, jsonView, missingProject, muted, objectValue, projectIntegrations, submit } from "./integration-view.js";

const route = (part) => "/" + encodeURIComponent(part);
const examples = {
  web: { search_provider: "duckduckgo", discover_sources: true, allowed_hosts: [] },
  http: { origin: "https://example.com", operations: { read: { method: "GET", path: "/", effect: "read", format: "text" } } },
  github: { repository: "owner/repository", write: false },
  infrastructure: { origin: "https://status.example.com", operations: { health: { method: "GET", path: "/health", effect: "read", format: "json" } } },
  mcp: { endpoint: "https://example.com/mcp", protocol: "2025-11-25", tools: [] },
};

function providerLabel(kind) {
  return ({
    web: t("Web search and retrieval", "חיפוש באינטרנט ואחזור דפים"),
    http: t("HTTP API", "ממשק HTTP"),
    github: "GitHub",
    infrastructure: t("Infrastructure", "תשתיות"),
    mcp: "MCP",
  })[kind] || kind;
}

function configHelp(kind) {
  const basic = muted(
    "Use the provider’s JSON configuration. Store credentials in the separate credential field.",
    "יש להזין הגדרות JSON של הספק ולשמור את פרטי הגישה בשדה הנפרד.",
  );
  const discovery = muted(
    "Enable the server and request MCP discovery. Review the returned schemas before adding a tool grant.",
    "יש להפעיל את השרת ולבקש גילוי כלי MCP. יש לבדוק את הסכימות שהתקבלו לפני מתן הרשאה לכלי.",
  );
  return el("div", {}, basic, kind === "mcp" ? discovery : null);
}

function installForm(providers, install) {
  const kind = el("select", { required: true },
    providers.map((name) => el("option", { value: name }, providerLabel(name))));
  const id = el("input", { required: true, maxlength: 48, pattern: "[a-z][a-z0-9_\\-]{0,47}", dir: "ltr" });
  const config = jsonInput(t("Provider configuration", "הגדרות ספק"));
  const help = el("div", {});
  let example;
  function selectExample() {
    const next = JSON.stringify(examples[kind.value] || {}, null, 2);
    if (!config.value.trim() || config.value === example) config.value = next;
    example = next;
    help.replaceChildren(configHelp(kind.value));
  }
  selectExample();
  kind.onchange = selectExample;
  const save = submit("Install disabled", "התקנה במצב כבוי");
  return el("details", { class: "integration-details tool-action" },
    el("summary", {}, t("Install an integration", "התקנת אינטגרציה")),
    el("form", {
      class: "form",
      onsubmit: guarded(save, () => install({ id: id.value.trim(), kind: kind.value, config: objectValue(config) })),
    },
    field(t("Provider", "ספק"), kind),
    field(t("Integration ID", "מזהה אינטגרציה"), id),
    field(t("Provider configuration", "הגדרות ספק"), config),
    help,
    save),
  );
}

function credentialForm(entry, update) {
  const secret = el("input", { type: "password", required: true, maxlength: 4096, autocomplete: "off", spellcheck: "false" });
  const save = submit(entry.has_credential ? "Rotate credential" : "Store credential",
    entry.has_credential ? "החלפת פרטי גישה" : "שמירת פרטי גישה");
  return el("details", { class: "integration-details" }, el("summary", {}, t("Credential", "פרטי גישה")),
    el("form", {
      class: "form",
      onsubmit: guarded(save, async () => {
        const value = secret.value;
        secret.value = "";
        try {
          await update(value);
        } catch (error) {
          if (error.name === "AbortError") throw error;
          throw Error(t("Could not update the credential.", "לא ניתן לעדכן את פרטי הגישה."));
        }
      }),
    },
    field(t("New secret", "סוד חדש"), secret),
    actions(save, entry.has_credential ? button(t("Remove credential", "הסרת פרטי גישה"), safe(async () => {
      if (window.confirm(t("Remove this integration’s stored credential?", "להסיר את פרטי הגישה השמורים של האינטגרציה?")))
        await update(null);
    }), "danger") : null)),
  );
}

function integrationCard(entry, admin, change) {
  const title = el("div", { class: "row" },
    el("bdi", { class: "code break" }, entry.id),
    el("span", { class: "badge " + (entry.enabled ? "completed" : "") },
      entry.enabled ? t("Enabled", "פעילה") : t("Disabled", "כבויה")));
  const details = [
    title,
    facts([
      [t("Provider", "ספק"), providerLabel(entry.kind)],
      [t("Revision", "גרסה"), entry.revision],
      [t("Credential", "פרטי גישה"), entry.has_credential ? t("Stored", "שמורים") : t("Not set", "טרם הוגדרו")],
    ]),
  ];
  if (admin) {
    const config = jsonInput(t("Edit configuration", "עריכת הגדרות"));
    config.value = JSON.stringify(entry.config, null, 2);
    const save = submit("Save configuration", "שמירת הגדרות");
    const path = route(entry.id);
    const toggle = button(entry.enabled ? t("Disable", "השבתה") : t("Enable", "הפעלה"), null);
    toggle.onclick = guarded(toggle, () => change(path + "/state", "POST", { enabled: !entry.enabled }));
    const confirmRemoval = button(t("Confirm removal", "אישור ההסרה"), null, "danger");
    confirmRemoval.onclick = guarded(confirmRemoval, () => change(path, "DELETE", { confirm: entry.id }));
    const cancelRemoval = button(t("Cancel removal", "ביטול ההסרה"), null);
    const removal = el("div", { hidden: true, class: "integration-request" },
      el("p", {}, t("Remove the integration and its stored credential?", "להסיר את האינטגרציה ואת פרטי הגישה השמורים שלה?"),
        " ", el("bdi", {}, entry.id)),
      actions(cancelRemoval, confirmRemoval));
    const remove = button(t("Remove integration", "הסרת אינטגרציה"), () => {
      removal.hidden = false;
      remove.setAttribute("aria-expanded", "true");
      cancelRemoval.focus();
    }, "danger");
    remove.setAttribute("aria-expanded", "false");
    cancelRemoval.onclick = () => {
      removal.hidden = true;
      remove.setAttribute("aria-expanded", "false");
      remove.focus();
    };
    details.push(
      actions(toggle, remove), removal,
      el("details", { class: "integration-details" }, el("summary", {}, t("Configuration", "הגדרות")),
        el("form", { class: "form", onsubmit: guarded(save, () => change(path, "PUT", { config: objectValue(config) })) },
          field(t("Edit configuration", "עריכת הגדרות"), config), configHelp(entry.kind),
          entry.enabled || entry.has_credential ? muted(
            "Saving disables the integration and clears its stored credential.",
            "השמירה משביתה את האינטגרציה ומסירה את פרטי הגישה השמורים.",
          ) : null,
          save)),
      credentialForm(entry, (secret) => change(path + "/credential", "PUT", { secret })),
    );
  }
  return el("article", { class: "integration-item", "data-integration": entry.id }, details);
}

function invokeForm(entries, invoke, browser) {
  const options = entries.flatMap((integration) => integration.enabled
    ? integration.capabilities.filter((cap) => integration.kind !== "github" || !cap.name.startsWith("delivery.")).map((capability) => ({ integration, capability }))
    : []);
  if (!options.length) return muted("No enabled capabilities in this project.", "אין יכולות פעילות בפרויקט.");
  const select = el("select", { required: true },
    options.map(({ integration, capability }, i) => el("option", { value: i }, integration.id + " · " + (capability.title || capability.name))));
  const args = jsonInput(t("Action arguments", "ארגומנטים לפעולה"));
  args.value = "{}";
  const documentation = el("div", { class: "integration-capability" });
  const review = submit("Request review", "בקשת אישור");

  function describe() {
    const { capability: cap } = options[Number(select.value)];
    documentation.replaceChildren(
      el("p", { class: "break", dir: "auto" }, cap.description),
      facts([
        [t("Effect", "השפעה"), effectLabel(cap.effect)],
        [t("Capability version", "גרסת יכולת"), cap.version],
        [t("Permission", "הרשאה"), cap.permission === "project_integration" ? t("Project integration", "אינטגרציה של הפרויקט") : cap.permission],
        [t("Approval", "אישור"), cap.requires_approval ? t("Administrator review", "בדיקת מנהל") : t("Within project grant", "במסגרת הרשאת הפרויקט")],
        [t("Destinations", "יעדים"), cap.destinations?.join(", ") || "—"],
        [t("Timeout", "מגבלת זמן"), cap.timeout == null ? "—" : cap.timeout + " s"],
        [t("Maximum output", "פלט מרבי"), cap.max_bytes == null ? "—" : cap.max_bytes + " B"],
      ]),
      el("details", { class: "integration-details" }, el("summary", {}, t("Input and output schemas", "סכימות קלט ופלט")),
        el("h4", {}, t("Input", "קלט")), jsonView(cap.input_schema),
        el("h4", {}, t("Output", "פלט")), jsonView(cap.output_schema)),
    );
    if (cap.name === "browser.snapshot" && !browser)
      documentation.append(muted("Browser broker unavailable.", "מתווך הדפדפן אינו זמין."));
  }
  select.onchange = () => {
    args.value = "{}";
    describe();
  };
  describe();

  return el("form", { class: "form", onsubmit: guarded(review, async () => {
    const { integration, capability } = options[Number(select.value)];
    const receipt = await invoke({ integration: integration.id, capability: capability.name, arguments: objectValue(args) });
    if (receipt) args.value = "{}";
  }) },
  field(t("Capability", "יכולת"), select),
  documentation,
  field(t("Action arguments", "ארגומנטים לפעולה"), args),
  review);
}

function pullRequestForm(profile, approvals, prepare) {
  const records = approvals.filter((item) => item.integration === profile.id && item.revision === profile.revision
    && item.status === "completed" && item.effect === "read" && item.result);
  const options = (cap, predicate, label) => records.filter((item) => item.capability === cap && predicate(item.result))
    .map((item) => el("option", { value: item.id }, label(item.result)));
  const baseBranch = profile.config.base_branch || "main";
  const branchLabel = (branch) => branch.name + " · " + branch.sha.slice(0, 12);
  const issue = el("select", { required: true }, options("issue.inspect", (v) => v.state === "open", (v) => "#" + v.number + " " + v.title));
  const base = el("select", { required: true }, options("branch.inspect", (v) => v.name === baseBranch, branchLabel));
  const head = el("select", { required: true }, options("branch.inspect", (v) => v.name.startsWith("relay/"), branchLabel));
  const comparison = el("select", { required: true });
  const submitDraft = submit("Prepare draft for review", "הכנת טיוטה לבדיקה");
  function matchBranches() {
    const source = (control) => records.find((item) => item.id === control.value)?.result.sha;
    comparison.replaceChildren(...options("compare.inspect", (v) => v.base === source(base) && v.head === source(head),
      (v) => v.base.slice(0, 12) + " → " + v.head.slice(0, 12) + " · " + v.files.length + " " + t("files", "קבצים")));
    submitDraft.disabled = !issue.value || !comparison.value;
  }
  base.onchange = head.onchange = matchBranches;
  matchBranches();
  return el("details", { class: "integration-details" },
    el("summary", {}, t("Prepare a draft pull request", "הכנת בקשת משיכה כטיוטה") + " · " + profile.config.repository),
    el("form", { class: "form", onsubmit: guarded(submitDraft, () => prepare({
      integration: profile.id, issue: issue.value, base: base.value, head: head.value, comparison: comparison.value,
    })) },
    muted("Use completed issue, branch and comparison reads from this integration. An administrator reviews the exact draft before sending.",
      "יש לבחור קריאות שהושלמו עבור סוגיה, ענפים והשוואה באינטגרציה זו. מנהל יבדוק את הטיוטה לפני שליחתה."),
    field(t("Open issue", "סוגיה פתוחה"), issue), field(t("Base branch", "ענף בסיס"), base),
    field(t("Feature branch", "ענף פיתוח"), head), field(t("Commit comparison", "השוואת גרסאות"), comparison), submitDraft));
}

function deliveryForm(profile, approvals, prepare) {
  const fields = [
    ["commit", "Checkout commit", "גרסת Git של המקור", 40],
    ["candidate_id", "Adopted candidate ID", "מזהה המועמד שאומץ", 32],
    ["base_revision", "Verified base revision", "גרסת הבסיס של הבדיקה", 64],
    ["candidate_revision", "Verified candidate revision", "גרסת המועמד שנבדק", 64],
  ].map(([name, en, he, length]) => {
    const input = el("input", { required: true, dir: "ltr", minlength: length, maxlength: length, pattern: "[0-9a-f]{" + length + "}" });
    return { name, input, field: field(t(en, he), input) };
  });
  const branch = el("input", { required: true, dir: "ltr", maxlength: 48, pattern: "[A-Za-z0-9][A-Za-z0-9_\\-]{0,47}" });
  const request = submit("Review branch delivery", "בדיקת מסירה לענף");
  const records = approvals.filter((r) => r.integration === profile.id && r.revision === profile.revision);
  const branches = records.filter((r) => r.status === "completed" && ["delivery.publish", "delivery.inspect_branch"].includes(r.capability));
  const selected = el("select", { required: true }, branches.map((r) =>
    el("option", { value: r.id }, "relay/" + r.result.branch + " · " + r.result.head_sha.slice(0, 12))));
  const title = el("input", { required: true, maxlength: 240 });
  const body = el("textarea", { maxlength: 3000 });
  const draft = submit("Review draft PR", "בדיקת טיוטת PR");
  const uncertain = records.filter((r) => ["uncertain", "interrupted"].includes(r.status)
    && ["delivery.publish", "pull.create_pinned"].includes(r.capability));
  return el("details", { class: "integration-details" },
    el("summary", {}, t("Deliver adopted code to GitHub", "מסירת קוד שאומץ ל־GitHub") + " · " + profile.config.repository),
    el("form", { class: "form", onsubmit: guarded(request, () => prepare("/prepare-delivery", {
      integration: profile.id, branch: branch.value, ...Object.fromEntries(fields.map((f) => [f.name, f.input.value])),
    })) }, ...fields.map((f) => f.field), field(t("New branch under relay/", "שם ענף חדש תחת relay/"), branch), request),
    branches.length ? el("form", { class: "form", onsubmit: guarded(draft, () => prepare("/prepare-delivery-draft", {
      integration: profile.id, receipt: selected.value, title: title.value, body: body.value,
    })) }, field(t("Confirmed branch", "ענף מאומת"), selected), field(t("Draft title", "כותרת הטיוטה"), title),
    field(t("Draft body", "תוכן הטיוטה"), body), draft) : null,
    ...uncertain.map((r) => {
      const check = button(t("Check remote state", "בדיקת המצב ב־GitHub") + " · " + r.capability + " · relay/" + r.arguments.branch, null);
      check.onclick = guarded(check, () => prepare("/reconcile-delivery", { integration: profile.id, receipt: r.id }));
      return check;
    }));
}

export function integrationsPage(view, { project, session, openConversations }) {
  if (session.role === "viewer") {
    view.append(muted("Integrations require an operator or administrator key.", "לאינטגרציות נדרש מפתח מפעיל או מנהל."));
    return;
  }
  const { request, dispose, signal } = projectIntegrations(project);
  const isAdmin = session.role === "admin";
  const configuration = el("div", { class: "stack" });
  const capabilities = el("div", {});
  const drafts = el("div", {});
  let profiles = [];
  const inbox = el("div", { "aria-live": "polite" });
  const refresh = button(t("Refresh approvals", "רענון אישורים"), null);
  refresh.onclick = guarded(refresh, async () => renderApprovals((await request()).approvals));
  view.append(el("div", { class: "integration-layout" },
    el("div", { class: "stack" },
      panel(t("Approval inbox", "תיבת אישורים"), refresh, inbox),
      panel(t("Available capabilities", "יכולות זמינות"), capabilities, drafts),
    ),
    panel(t("Project integrations", "אינטגרציות בפרויקט"), configuration),
  ));
  capabilities.append(muted("Loading integrations…", "האינטגרציות נטענות…"));

  async function change(path, method, body) {
    await request(path, method, body);
    if (signal.aborted) return;
    await load();
    notify(t("Integration updated", "האינטגרציה עודכנה"));
  }
  async function decide(id, approve, acknowledgeBranchRace) {
    try {
      const decision = acknowledgeBranchRace ? { approve, acknowledge_branch_race: true } : { approve };
      await request("/approvals" + route(id) + "/decision", "POST", decision);
    } finally {
      if (!signal.aborted) renderApprovals((await request()).approvals, id);
    }
  }
  function renderApprovals(approvals, current) {
    if (signal.aborted) return;
    async function prepare(path, args) {
      const entry = await request(path, "POST", args);
      renderApprovals((await request()).approvals, entry.id);
    }
    drafts.replaceChildren(...profiles.flatMap((profile) => {
      const existing = pullRequestForm(profile, approvals, (args) => prepare("/prepare-pull-request", args));
      return profile.config.checkout_source ? [deliveryForm(profile, approvals, prepare), existing] : [existing];
    }));
    const opened = new Set([...inbox.querySelectorAll("details[open]")].map((entry) => entry.dataset.approval));
    if (current) opened.add(current);
    inbox.replaceChildren(...approvals.map((entry) => approvalCard(
      entry, isAdmin, decide, resultRenderers.get(entry.capability), opened.has(entry.id),
    )));
    if (!approvals.length) inbox.append(muted("No approval requests.", "אין בקשות אישור."));
  }
  async function invoke(args) {
    const entry = await request("/actions", "POST", args);
    renderApprovals((await request()).approvals, entry.id);
    return entry;
  }
  async function load() {
    const data = await request();
    if (signal.aborted) return;
    profiles = data.integrations.filter((item) => item.kind === "github" && item.enabled && item.config.write
      && item.capabilities.some((cap) => cap.name === "compare.inspect"));
    const installations = data.integrations.map((item) => integrationCard(item, isAdmin, change));
    const search = el("input", { type: "checkbox", checked: data.features.automatic_chat_search, disabled: !isAdmin });
    const followLinks = el("input", { type: "checkbox", checked: data.features.follow_links, disabled: !isAdmin });
    const adaptive = el("input", { type: "checkbox", checked: data.features.adaptive_research, disabled: !isAdmin });
    const secondary = el("input", { type: "checkbox", checked: data.features.secondary_search, disabled: !isAdmin });
    async function changePolicy(control, value) {
      search.disabled = followLinks.disabled = adaptive.disabled = secondary.disabled = true;
      try {
        await change("/chat-search/policy", "POST", value);
      } catch (error) {
        control.checked = !control.checked;
        throw error;
      } finally {
        search.disabled = followLinks.disabled = adaptive.disabled = secondary.disabled = !isAdmin;
      }
    }
    search.onchange = safe(() => {
      const enabled = search.checked;
      return changePolicy(search, { enabled, expanded_discovery: enabled, follow_links: enabled, adaptive_research: enabled, secondary_search: enabled });
    });
    followLinks.onchange = safe(() => changePolicy(followLinks, {
      enabled: true, expanded_discovery: data.features.expanded_discovery, follow_links: followLinks.checked,
      adaptive_research: Boolean(data.features.adaptive_research), secondary_search: Boolean(data.features.secondary_search),
    }));
    adaptive.onchange = safe(() => changePolicy(adaptive, {
      enabled: true, expanded_discovery: data.features.expanded_discovery,
      follow_links: data.features.follow_links, adaptive_research: adaptive.checked, secondary_search: Boolean(data.features.secondary_search),
    }));
    secondary.onchange = safe(() => changePolicy(secondary, {
      enabled: true, expanded_discovery: data.features.expanded_discovery, follow_links: data.features.follow_links,
      adaptive_research: data.features.adaptive_research, secondary_search: secondary.checked,
    }));
    configuration.replaceChildren(
      field(t("Search automatically when needed", "חיפוש אוטומטי כשצריך"), search),
      muted("Relay can read official product pages, send public queries to DuckDuckGo and Mwmbl, and use Wikipedia to find publisher references. With link following enabled, Relay may read these references within the eight-page research budget. If a publisher is unavailable, up to four replacement requests can check other cited publishers. Weather and match questions can also use Open-Meteo or ESPN. Custom providers and pasted links require review.",
        "Relay יכול לקרוא דפי מוצר רשמיים, לחפש ב־DuckDuckGo וב־Mwmbl ולהיעזר בהפניות מוויקיפדיה כדי לאתר פרסומים נוספים. כשמעקב הקישורים פעיל, ניתן לקרוא את הפרסומים במסגרת שמונת עמודי המחקר. אם פרסום אינו זמין, אפשר לבצע עד ארבע בקשות חלופיות למקורות מצוטטים אחרים. בשאלות מזג אוויר וספורט אפשר לבדוק גם ב־Open-Meteo וב־ESPN. ספקים אחרים וקישורים שהודבקו דורשים אישור."),
      ...(data.features.automatic_chat_search ? [
        field(t("Search Mwmbl for independent publishers", "חיפוש מקורות עצמאיים ב־Mwmbl"), secondary),
        field(t("Adaptive research depth", "עומק מחקר לפי השאלה"), adaptive),
        field(t("Follow links from search results", "מעקב אחרי קישורים מתוצאות החיפוש"), followLinks),
      ] : []),
      muted("Enabling automatic search allows Relay to refine the public search query and read up to eight pages per question for verification. You can turn adaptive research off separately.",
        "הפעלת חיפוש אוטומטי מאפשרת ל־Relay לנסח מחדש את שאילתת החיפוש הציבורית ולקרוא עד שמונה עמודים לשאלה לצורך אימות. אפשר לכבות בנפרד את התאמת עומק המחקר."),
      muted("Enabling automatic search also allows up to four extra reads across two link levels, including a longer read of one Wikipedia result if needed. You can turn link following off separately.",
        "הפעלת חיפוש אוטומטי מאפשרת גם עד ארבע קריאות נוספות דרך שתי רמות של קישורים, כולל קריאה מורחבת של ערך ויקיפדיה אחד לפי הצורך. אפשר לכבות את המעקב אחרי קישורים בנפרד."),
      ...(data.features.automatic_chat_search && data.features.expanded_discovery === false ? [
        muted("This project currently allows the earlier search scope. Official product pages require review and Wikipedia fallback is off.",
          "בפרויקט פעילה הרשאת החיפוש הקודמת. קריאת דפי מוצר רשמיים דורשת אישור בכל בקשה והחיפוש החלופי בוויקיפדיה כבוי."),
        ...(isAdmin ? [button(t("Allow the additional sources", "אישור המקורות הנוספים"),
          safe(() => change("/chat-search/policy", "POST", {
            enabled: true, expanded_discovery: true, follow_links: data.features.follow_links,
            adaptive_research: Boolean(data.features.adaptive_research), secondary_search: Boolean(data.features.secondary_search),
          })))] : []),
      ] : []),
      ...(isAdmin ? [installForm(data.providers, (value) => change("", "POST", value))] : []),
      ...(installations.length ? installations : [isAdmin
        ? muted("Choose “Install an integration” to connect a service to this project.", "לחיבור שירות לפרויקט, בחרו ב״התקנת אינטגרציה״.")
        : muted("An administrator can connect a service to this project.", "מנהל יכול לחבר שירות לפרויקט הזה.")]),
    );
    capabilities.replaceChildren(invokeForm(data.integrations, invoke, data.features?.browser));
    renderApprovals(data.approvals);
  }
  void safe(async () => {
    try {
      await load();
    } catch (error) {
      if (error.status !== 404) {
        if (!signal.aborted) capabilities.replaceChildren(muted("Could not load integrations.", "לא ניתן לטעון את האינטגרציות."));
        throw error;
      }
      if (!signal.aborted) capabilities.replaceChildren(missingProject(openConversations));
    }
  })();
  return dispose;
}

const resultRenderers = new Map([["browser.snapshot", browserResult], ["research.run", researchResult]]);
