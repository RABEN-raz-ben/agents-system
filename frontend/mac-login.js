// A local launcher pairs one browser profile on the canonical loopback origin.
const localPage = location.href.split("#")[0] === "http://127.0.0.1:8780/" && window.top === window;

async function withCredentials(mode, operation) {
  if (!localPage) throw new Error("Pairing unavailable");
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open("relay-mac-login", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("credentials");
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const transaction = db.transaction("credentials", mode);
      const request = operation(transaction.objectStore("credentials"));
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = () => reject(transaction.error || new Error("Storage unavailable"));
    });
  } finally {
    db.close();
  }
}

async function pairFromFragment() {
  if (!location.hash.startsWith("#relay-pair=")) return null;
  const match = /^#relay-pair=([A-Za-z0-9_-]{43})$/.exec(location.hash);
  history.replaceState(history.state, "", location.pathname + location.search);
  if (!localPage || !match) return "failed";
  try {
    const response = await fetch("/mac-login/pair", {
      method: "POST",
      headers: {"Content-Type": "text/plain", "X-Relay-Pair": "1"},
      body: match[1], redirect: "error", credentials: "omit", cache: "no-store",
    });
    if (!response.ok) return "failed";
    const {secret} = await response.json();
    if (typeof secret !== "string" || secret.length !== 64 || !/^[0-9a-f]+$/.test(secret)) return "failed";
    const bytes = Uint8Array.from(secret.match(/../g), pair => parseInt(pair, 16));
    const key = await crypto.subtle.importKey("raw", bytes, {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
    bytes.fill(0);
    const record = {key, id: crypto.randomUUID()};
    await withCredentials("readwrite", store => store.put(record, "mac"));
    return "paired";
  } catch {
    return "failed";
  }
}

export const pairing = pairFromFragment();

function readCredential() {
  return withCredentials("readonly", store => store.get("mac"));
}

export async function hasMacLogin() {
  if (!localPage) return false;
  try {
    return Boolean(await readCredential());
  } catch {
    return false;
  }
}

export async function macLoginProof() {
  const record = await readCredential();
  if (!record) return null;
  const time = Math.floor(Date.now() / 1000);
  const message = new TextEncoder().encode("relay-mac-login-v1:" + time);
  const signature = new Uint8Array(await crypto.subtle.sign("HMAC", record.key, message));
  const hex = Array.from(signature, byte => byte.toString(16).padStart(2, "0")).join("");
  return {id: record.id, token: "mac." + time + "." + hex};
}

export async function forgetMacLogin(id) {
  await withCredentials("readwrite", store => {
    if (!id) return store.delete("mac");
    // A failed request from an old tab must not erase a newer pairing.
    const read = store.get("mac");
    read.onsuccess = () => {
      if (read.result?.id === id) store.delete("mac");
    };
    return read;
  });
}
