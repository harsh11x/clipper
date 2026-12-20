const KEY = "clipforge:lastJob";

export interface LastJob {
  id: string;
  title: string | null;
  savedAt: number;
}

let cachedRaw: string | null = null;
let cachedValue: LastJob | null = null;

function parse(raw: string | null): LastJob | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<LastJob>;
    if (typeof parsed.id !== "string" || typeof parsed.savedAt !== "number") return null;
    return { id: parsed.id, title: typeof parsed.title === "string" ? parsed.title : null, savedAt: parsed.savedAt };
  } catch {
    return null;
  }
}

export function saveLastJob(job: { id: string; title: string | null }): void {
  try {
    const value: LastJob = { id: job.id, title: job.title, savedAt: Date.now() };
    const raw = JSON.stringify(value);
    window.localStorage.setItem(KEY, raw);
    cachedRaw = raw;
    cachedValue = value;
  } catch {
    // storage can be disabled; resume is a convenience only
  }
}

/** Cached snapshot for useSyncExternalStore. Returns the same object while storage is unchanged. */
export function readLastJob(): LastJob | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw !== cachedRaw) {
      cachedRaw = raw;
      cachedValue = parse(raw);
    }
    return cachedValue;
  } catch {
    return null;
  }
}

/** The "last job" link does not need live updates, so the subscription is empty. */
export function subscribeLastJob(): () => void {
  return () => {};
}

export function clearLastJob(): void {
  try {
    window.localStorage.removeItem(KEY);
    cachedRaw = null;
    cachedValue = null;
  } catch {
    // ignore
  }
}
