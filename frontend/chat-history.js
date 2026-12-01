// The server sorts by creation time. Titles can repeat, including multiple
// identical opening prompts created within the same minute.
export function historyEntries(records, language) {
  const date = new Intl.DateTimeFormat(language, {
    year: "numeric", month:"short", day:"numeric", hour:"2-digit", minute:"2-digit",
  });
  const titles = new Map();
  const timestamps = new Map();
  for (const record of records) titles.set(record.title, (titles.get(record.title) ?? 0) + 1);
  const entries = records.map(({id, title, created_at}) => {
    const stamp = Date.parse(created_at);
    const duplicateLabel = titles.get(title) > 1 && Number.isFinite(stamp) ? date.format(stamp) : "";
    if (duplicateLabel) {
      const key = JSON.stringify([title, duplicateLabel]);
      timestamps.set(key, (timestamps.get(key) ?? 0) + 1);
    }
    return {id, title, created_at, duplicateLabel};
  });
  const ordinals = new Map();
  for (const entry of entries) {
    const key = JSON.stringify([entry.title, entry.duplicateLabel]);
    const total = timestamps.get(key);
    if (total > 1) {
      const position = (ordinals.get(key) ?? 0) + 1;
      ordinals.set(key, position);
      entry.duplicateLabel += ` · ${position}/${total}`;
    }
  }
  return entries;
}
