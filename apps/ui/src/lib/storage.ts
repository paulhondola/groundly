/** The browser's storage, which may be refused: nothing here throws, and the page works without. */
type Area = "local" | "session";

// Inside each try: reaching for the storage object can itself throw.
const storage = (area: Area) => (area === "local" ? localStorage : sessionStorage);

export function read(key: string, area: Area = "local"): string | null {
  try {
    return storage(area).getItem(key);
  } catch {
    return null;
  }
}

export function write(key: string, value: string, area: Area = "local"): void {
  try {
    storage(area).setItem(key, value);
  } catch {
    // Refused or full: the value lasts in memory only.
  }
}

export function remove(key: string, area: Area = "local"): void {
  try {
    storage(area).removeItem(key);
  } catch {
    // Nothing stored that could be removed.
  }
}
