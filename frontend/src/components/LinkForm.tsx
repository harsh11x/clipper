"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, useSyncExternalStore, type DragEvent, type FormEvent } from "react";
import AdvancedDrawer from "@/components/AdvancedDrawer";
import { ApiError, createBlobUploadJob, createJob, createUploadJob, getHealth } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { readLastJob, saveLastJob, subscribeLastJob, type LastJob } from "@/lib/lastJob";
import { DEFAULT_OPTIONS, type JobOptions } from "@/lib/types";

type Mode = "url" | "upload";

const UPLOAD_EXTS = [".mp4", ".mov", ".mkv", ".webm", ".m4v"];

export default function LinkForm() {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("url");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [rights, setRights] = useState(false);
  const [options, setOptions] = useState<JobOptions>({ ...DEFAULT_OPTIONS });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const lastJob: LastJob | null = useSyncExternalStore(subscribeLastJob, readLastJob, () => null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const urlInputRef = useRef<HTMLInputElement>(null);

  function pickFile(next: File | null) {
    setError(null);
    if (!next) {
      setFile(null);
      return;
    }
    const lower = next.name.toLowerCase();
    if (!UPLOAD_EXTS.some((ext) => lower.endsWith(ext))) {
      setError("Unsupported file type. Upload one of: " + UPLOAD_EXTS.join(", "));
      return;
    }
    setFile(next);
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragOver(false);
    if (submitting) return;
    pickFile(e.dataTransfer.files?.[0] ?? null);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (mode === "url" && !url.trim()) {
      setError("Paste a video link first.");
      urlInputRef.current?.focus();
      return;
    }
    if (mode === "upload" && !file) {
      setError("Choose a video file first.");
      return;
    }
    if (!rights) {
      setError("Confirm that you have the rights to use this content before you continue.");
      return;
    }
    if (options.min_clip_sec >= options.max_clip_sec) {
      setError("Minimum clip length must be smaller than maximum clip length.");
      return;
    }
    setSubmitting(true);
    try {
      let job;
      if (mode === "url") {
        job = await createJob({ url: url.trim(), rights_confirmed: rights, options });
      } else {
        // On Vercel the file goes straight from the browser to Vercel Blob (no 4.5 MB limit).
        let remoteStorage = false;
        try {
          remoteStorage = (await getHealth()).remote_storage;
        } catch {
          remoteStorage = false;
        }
        job = remoteStorage
          ? await createBlobUploadJob({ file: file as File, rights_confirmed: rights, options })
          : await createUploadJob({ file: file as File, rights_confirmed: rights, options });
      }
      saveLastJob(job);
      router.push(`/jobs/${job.id}`);
    } catch (err) {
      if (err instanceof ApiError || (err instanceof Error && !(err instanceof TypeError))) {
        setError(err.message);
      } else {
        setError("Could not reach the ClipForge server. Is the backend running?");
      }
      setSubmitting(false);
    }
  }

  return (
    <div className="w-full max-w-2xl">
      <form
        onSubmit={onSubmit}
        className="rounded-3xl border border-white/10 bg-zinc-950/60 p-5 shadow-2xl shadow-black/40 backdrop-blur-xl sm:p-6"
      >
        {/* Mode switch */}
        <div className="mb-5 flex w-fit rounded-xl border border-white/10 bg-white/[0.03] p-1 text-sm">
          {(
            [
              { value: "url", label: "Paste a link" },
              { value: "upload", label: "Upload a file" },
            ] as { value: Mode; label: string }[]
          ).map((tab) => (
            <button
              key={tab.value}
              type="button"
              disabled={submitting}
              onClick={() => {
                setMode(tab.value);
                setError(null);
              }}
              className={`rounded-lg px-3.5 py-1.5 font-medium transition ${
                mode === tab.value
                  ? "bg-white/10 text-zinc-50 shadow-inner shadow-white/5"
                  : "text-zinc-400 hover:text-zinc-100"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {mode === "url" ? (
          <div>
            <label htmlFor="video-url" className="sr-only">Video link</label>
            <div className="flex flex-col gap-3 sm:flex-row">
              <div className="relative flex-1">
                <svg viewBox="0 0 20 20" fill="none" aria-hidden className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-zinc-500">
                  <path d="M8.5 12.5l3-3M7 10l-1.6 1.6a2.5 2.5 0 003.5 3.5L10.5 13.5M13 10l1.6-1.6a2.5 2.5 0 00-3.5-3.5L9.5 6.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
                <input
                  ref={urlInputRef}
                  id="video-url"
                  name="url"
                  type="url"
                  inputMode="url"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="Paste a YouTube, TikTok or Instagram link…"
                  value={url}
                  disabled={submitting}
                  onChange={(e) => setUrl(e.target.value)}
                  className="h-14 w-full rounded-2xl border border-white/10 bg-white/[0.04] pl-12 pr-4 text-base text-zinc-50 outline-none transition placeholder:text-zinc-500 focus:border-amber-300/60 focus:bg-white/[0.06] focus:ring-4 focus:ring-amber-300/10 disabled:opacity-60"
                />
              </div>
              <GenerateButton submitting={submitting} />
            </div>
          </div>
        ) : (
          <div>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                if (!submitting) setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}
              className={`flex h-14 items-center gap-3 rounded-2xl border border-dashed px-4 transition sm:flex-1 ${
                dragOver ? "border-amber-300/70 bg-amber-300/10" : "border-white/15 bg-white/[0.03]"
              }`}
            >
              <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-5 w-5 shrink-0 text-zinc-400">
                <path d="M10 13V4m0 0L6.5 7.5M10 4l3.5 3.5M4 14.5v1A1.5 1.5 0 005.5 17h9a1.5 1.5 0 001.5-1.5v-1" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <div className="min-w-0 flex-1 text-sm">
                {file ? (
                  <p className="truncate text-zinc-100">
                    {file.name} <span className="text-zinc-500">· {formatBytes(file.size)}</span>
                  </p>
                ) : (
                  <p className="truncate text-zinc-400">Drop a video here or choose a file. MP4, MOV, MKV, WebM or M4V.</p>
                )}
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept={UPLOAD_EXTS.join(",")}
                className="hidden"
                disabled={submitting}
                onChange={(e) => pickFile(e.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                disabled={submitting}
                onClick={() => fileInputRef.current?.click()}
                className="shrink-0 rounded-xl border border-white/10 bg-white/[0.06] px-3 py-1.5 text-sm font-medium text-zinc-100 transition hover:bg-white/10 disabled:opacity-50"
              >
                {file ? "Change" : "Choose file"}
              </button>
            </div>
            <div className="mt-3 flex justify-end">
              <GenerateButton submitting={submitting} />
            </div>
          </div>
        )}

        {/* Rights confirmation */}
        <label className="mt-5 flex cursor-pointer items-start gap-3 rounded-xl border border-white/5 bg-white/[0.02] p-3.5 transition hover:bg-white/[0.04]">
          <input
            type="checkbox"
            checked={rights}
            disabled={submitting}
            onChange={(e) => {
              setRights(e.target.checked);
              if (e.target.checked) setError(null);
            }}
            className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-white/20 bg-white/10 accent-amber-400"
          />
          <span className="text-sm leading-5 text-zinc-300">
            I have the rights to use this content.
            <span className="block text-xs text-zinc-500">This confirmation is saved with the job.</span>
          </span>
        </label>

        {error && (
          <div role="alert" className="cf-fade-up mt-4 flex items-start gap-2.5 rounded-xl border border-red-400/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            <svg viewBox="0 0 20 20" fill="none" aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-red-300">
              <circle cx="10" cy="10" r="7.5" stroke="currentColor" strokeWidth="1.5" />
              <path d="M10 6v4.5M10 13.5v.2" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
            <span>{error}</span>
          </div>
        )}

        <AdvancedDrawer options={options} onChange={setOptions} disabled={submitting} />
      </form>

      {lastJob && (
        <div className="mt-4 flex items-center justify-between gap-3 px-1 text-sm text-zinc-400">
          <span className="truncate">
            Your last job{lastJob.title ? `: ${lastJob.title}` : ""}
          </span>
          <Link
            href={`/jobs/${lastJob.id}`}
            className="shrink-0 font-medium text-amber-300 underline-offset-4 transition hover:underline"
          >
            Open it →
          </Link>
        </div>
      )}
    </div>
  );
}

function GenerateButton({ submitting }: { submitting: boolean }) {
  return (
    <button
      type="submit"
      disabled={submitting}
      className="inline-flex h-14 shrink-0 items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 px-7 text-base font-semibold text-zinc-950 shadow-lg shadow-orange-500/20 transition hover:brightness-110 focus:outline-none focus-visible:ring-4 focus-visible:ring-amber-300/30 active:scale-[0.98] disabled:cursor-wait disabled:opacity-80"
    >
      {submitting ? (
        <>
          <Spinner className="h-4 w-4 text-zinc-950" />
          Starting…
        </>
      ) : (
        <>
          Generate
          <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4">
            <path d="M4 10h11m0 0l-4-4m4 4l-4 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </>
      )}
    </button>
  );
}

function Spinner({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" fill="none" aria-hidden>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M21 12a9 9 0 00-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}
