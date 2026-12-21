import type { Job, JobOptions, MusicMood, MusicTrack, Transcript } from "./types";

// On Vercel Services (and under `vercel dev`) the browser talks to the backend through the
// same domain: the /api/(.*) rewrite sends /api/* to the backend service (see vercel.json).
// So an empty base means same-origin requests.
// Native local dev (next dev on :3100, API on :8000) keeps the local API URL unless VERCEL is set.
const configuredApiBase = process.env.NEXT_PUBLIC_API_BASE;
const defaultApiBase =
  process.env.NODE_ENV === "development" && !process.env.VERCEL ? "http://127.0.0.1:8000" : "";
export const API_BASE = (configuredApiBase ?? defaultApiBase).replace(/\/+$/, "");

export type ApiHealth = {
  status: string;
  version: string;
  stages: string[];
  whisper_model: string;
  llm_configured: boolean;
  music_demo: boolean;
  remote_storage: boolean;
  storage_backend?: string;
  database?: string;
  redis_configured?: boolean;
};

export async function getHealth(): Promise<ApiHealth> {
  const res = await fetch(`${API_BASE}/api/health`, { cache: "no-store" });
  return parseResponse<ApiHealth>(res);
}

// Upload a file from the browser straight to Vercel Blob (via the /blob-upload token route).
// Vercel Functions reject bodies over 4.5 MB, so this is used when the API runs on Vercel.
async function uploadToBlob(file: File, kind: "video" | "music", multipart: boolean): Promise<{ url: string }> {
  const { upload } = await import("@vercel/blob/client");
  return upload(file.name, file, {
    access: "public",
    handleUploadUrl: "/blob-upload",
    clientPayload: JSON.stringify({ kind }),
    multipart,
  });
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function detailToMessage(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: string; loc?: unknown[] } | undefined;
    if (first?.msg) {
      const loc = Array.isArray(first.loc) ? first.loc.filter((x) => x !== "body").join(".") : "";
      return loc ? `${loc}: ${first.msg}` : first.msg;
    }
  }
  return "Something went wrong. Try again.";
}

async function parseResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Request failed (${res.status}).`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (body && "detail" in body) message = detailToMessage(body.detail);
    } catch {
      // keep the generic message
    }
    throw new ApiError(message, res.status);
  }
  return (await res.json()) as T;
}

export async function createJob(input: {
  url: string;
  rights_confirmed: boolean;
  options: JobOptions;
}): Promise<Job> {
  const res = await fetch(`${API_BASE}/api/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(input),
  });
  return parseResponse<Job>(res);
}

export async function createUploadJob(input: {
  file: File;
  rights_confirmed: boolean;
  options: JobOptions;
}): Promise<Job> {
  const form = new FormData();
  form.append("file", input.file);
  form.append("rights_confirmed", String(input.rights_confirmed));
  form.append("options", JSON.stringify(input.options));
  const res = await fetch(`${API_BASE}/api/jobs/upload`, { method: "POST", body: form });
  return parseResponse<Job>(res);
}

export async function createBlobUploadJob(input: {
  file: File;
  rights_confirmed: boolean;
  options: JobOptions;
}): Promise<Job> {
  const blob = await uploadToBlob(input.file, "video", true);
  const res = await fetch(`${API_BASE}/api/jobs/upload-blob`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      blob_url: blob.url,
      filename: input.file.name,
      rights_confirmed: input.rights_confirmed,
      options: input.options,
    }),
  });
  return parseResponse<Job>(res);
}

export async function reprocessJob(jobId: string, options?: JobOptions): Promise<Job> {
  const res = await fetch(`${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/reprocess`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options ? { options } : {}),
  });
  return parseResponse<Job>(res);
}

export async function getJob(jobId: string): Promise<Job> {
  const res = await fetch(`${API_BASE}/api/jobs/${encodeURIComponent(jobId)}`, { cache: "no-store" });
  return parseResponse<Job>(res);
}

export async function getTranscript(jobId: string): Promise<Transcript | null> {
  const res = await fetch(`${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/transcript`, {
    cache: "no-store",
  });
  if (res.status === 404) return null;
  return parseResponse<Transcript>(res);
}

export function jobEventsUrl(jobId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/events`;
}

export function jobSourceUrl(jobId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/source`;
}

export function jobTranscriptDownloadUrl(jobId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/transcript`;
}

export function clipVideoUrl(jobId: string, clipId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}/video`;
}

export function clipDownloadUrl(jobId: string, clipId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}/video?download=1`;
}

export function clipThumbUrl(jobId: string, clipId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}/thumbnail`;
}

export function jobZipUrl(jobId: string): string {
  return `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/zip`;
}

// ---------------------------------------------------------------------------
// Music library
// ---------------------------------------------------------------------------

export async function listMusic(): Promise<MusicTrack[]> {
  const res = await fetch(`${API_BASE}/api/music`, { cache: "no-store" });
  return parseResponse<MusicTrack[]>(res);
}

export function trackAudioUrl(trackId: string): string {
  return `${API_BASE}/api/music/${encodeURIComponent(trackId)}/audio`;
}

export async function uploadMusic(
  input: { file: File; title: string; artist: string; mood: MusicMood; energy: number; bpm: number | null },
  adminToken: string,
  remoteStorage = false,
): Promise<MusicTrack> {
  if (remoteStorage) {
    const blob = await uploadToBlob(input.file, "music", false);
    const res = await fetch(`${API_BASE}/api/music/blob`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
      body: JSON.stringify({
        blob_url: blob.url,
        filename: input.file.name,
        title: input.title,
        artist: input.artist,
        mood: input.mood,
        energy: input.energy,
        bpm: input.bpm,
      }),
    });
    return parseResponse<MusicTrack>(res);
  }
  const form = new FormData();
  form.append("file", input.file);
  form.append("title", input.title);
  form.append("artist", input.artist);
  form.append("mood", input.mood);
  form.append("energy", String(input.energy));
  if (input.bpm != null) form.append("bpm", String(input.bpm));
  const res = await fetch(`${API_BASE}/api/music`, {
    method: "POST",
    headers: { "X-Admin-Token": adminToken },
    body: form,
  });
  return parseResponse<MusicTrack>(res);
}


export async function updateMusic(
  trackId: string,
  patch: Partial<{ title: string; artist: string; mood: MusicMood; energy: number; bpm: number | null }>,
  adminToken: string,
): Promise<MusicTrack> {
  const res = await fetch(`${API_BASE}/api/music/${encodeURIComponent(trackId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
    body: JSON.stringify(patch),
  });
  return parseResponse<MusicTrack>(res);
}

export async function deleteMusic(trackId: string, adminToken: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/music/${encodeURIComponent(trackId)}`, {
    method: "DELETE",
    headers: { "X-Admin-Token": adminToken },
  });
  if (!res.ok && res.status !== 204) {
    let message = `Request failed (${res.status}).`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (body && "detail" in body) message = detailToMessage(body.detail);
    } catch {
      // keep generic
    }
    throw new ApiError(message, res.status);
  }
}
