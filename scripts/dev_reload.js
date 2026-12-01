// A changed console asset or restarted backend changes the revision embedded in the page.
const initialRevision = new URL(document.currentScript.src).searchParams.get("revision");

async function checkRevision() {
  try {
    const response = await fetch("/__dev/revision", { cache: "no-store" });
    if (response.ok && (await response.text()) !== initialRevision) {
      window.location.reload();
      return;
    }
  } catch {
    // A backend edit can briefly take the server offline while Python restarts.
  }
  window.setTimeout(checkRevision, 1000);
}

window.setTimeout(checkRevision, 1000);
