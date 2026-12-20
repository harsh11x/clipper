"use client";

import { useState } from "react";
import { clipDownloadUrl, clipThumbUrl, clipVideoUrl, jobZipUrl } from "@/lib/api";
import { formatClock } from "@/lib/format";
import type { Clip, Job } from "@/lib/types";

const MOOD_LABEL: Record<string, string> = {
  energetic: "Energetic",
  chill: "Chill",
  dramatic: "Dramatic",
  funny: "Funny",
  inspiring: "Inspiring",
};

export default function ResultsGallery({ job }: { job: Job }) {
  const clips = job.clips;
  if (clips.length === 0) return null;
  const rendered = clips.filter((c) => c.status === "rendered");
  const pending = clips.filter((c) => c.status === "pending");
  const failed = clips.filter((c) => c.status === "failed");
  const allDone = job.status === "completed";

  return (
    <section className="cf-fade-up rounded-3xl border border-white/10 bg-zinc-950/60 p-5 shadow-xl shadow-black/30 backdrop-blur-xl sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className={`text-xs font-medium uppercase tracking-wider ${allDone ? "text-emerald-300" : "text-amber-300"}`}>
            {allDone ? "Finished" : "Rendering"}
          </p>
          <h2 className="mt-1 text-xl font-semibold text-zinc-50">
            {allDone
              ? `${rendered.length} clip${rendered.length === 1 ? "" : "s"} ready to post`
              : `Rendering clip ${rendered.length + 1} of ${clips.length}…`}
          </h2>
          <p className="mt-1 text-sm text-zinc-400">
            {job.options.aspect_ratio} · {job.options.caption_style} captions
            {job.options.music_enabled ? " · music from your library" : " · no music"}
            {rendered.length > 0 && !allDone ? " · new clips appear below as they finish" : ""}
          </p>
        </div>
        {rendered.length > 0 && (
          <a
            href={jobZipUrl(job.id)}
            className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 shadow-lg shadow-orange-500/20 transition hover:brightness-110"
          >
            <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4">
              <path d="M10 3v9m0 0L6.5 8.5M10 12l3.5-3.5M4 15.5h12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            Download all (ZIP)
          </a>
        )}
      </div>

      <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {clips.map((clip) => (
          <ClipCard key={clip.id} job={job} clip={clip} />
        ))}
      </div>

      {failed.length > 0 && allDone && (
        <p className="mt-4 text-xs text-amber-200/80">
          {failed.length} clip{failed.length === 1 ? "" : "s"} could not be rendered. {failed[0]?.error ?? ""}
        </p>
      )}
      {pending.length > 0 && !allDone && (
        <p className="mt-4 text-xs text-zinc-500">
          Keep this page open or come back later — the job keeps running on the server.
        </p>
      )}
    </section>
  );
}

function ClipCard({ job, clip }: { job: Job; clip: Clip }) {
  const [copied, setCopied] = useState(false);

  if (clip.status !== "rendered") {
    return (
      <div className="overflow-hidden rounded-2xl border border-white/5 bg-white/[0.02]">
        <div className="relative flex aspect-[9/16] w-full items-center justify-center bg-black/40">
          {clip.status === "failed" ? (
            <div className="px-4 text-center">
              <p className="text-sm font-medium text-red-200">This clip failed</p>
              <p className="mt-1 line-clamp-3 text-xs text-red-200/70">{clip.error ?? "Unknown error"}</p>
            </div>
          ) : (
            <div className="w-full px-6 text-center">
              <div className="cf-shimmer mx-auto h-1.5 w-24 rounded-full" />
              <p className="mt-3 text-xs text-zinc-500">Rendering clip {clip.index + 1}…</p>
            </div>
          )}
        </div>
        <div className="space-y-2 p-3">
          <div className="cf-shimmer h-4 w-3/4 rounded-md" />
          <div className="cf-shimmer h-3 w-1/2 rounded-md" />
        </div>
      </div>
    );
  }

  const caption = [clip.title, "", clip.description, "", clip.hashtags.join(" ")].join("\n").trim();

  async function copyCaption() {
    try {
      await navigator.clipboard.writeText(caption);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // clipboard can be blocked; the text is visible on the card
    }
  }

  return (
    <article className="cf-fade-up flex flex-col overflow-hidden rounded-2xl border border-white/10 bg-white/[0.025]">
      <div className="relative aspect-[9/16] w-full bg-black">
        <video
          controls
          playsInline
          preload="metadata"
          poster={clipThumbUrl(job.id, clip.id)}
          src={clipVideoUrl(job.id, clip.id)}
          className="h-full w-full object-contain"
        />
        <span className="pointer-events-none absolute left-2.5 top-2.5 rounded-full bg-black/70 px-2 py-0.5 text-[11px] font-semibold text-white backdrop-blur">
          #{clip.index + 1}
        </span>
        <span className="pointer-events-none absolute right-2.5 top-2.5 rounded-full bg-black/70 px-2 py-0.5 text-[11px] font-medium text-amber-200 backdrop-blur">
          {Math.round(clip.duration_sec)}s
        </span>
      </div>

      <div className="flex flex-1 flex-col p-3.5">
        <div className="flex items-center gap-2 text-[11px] text-zinc-400">
          <span className="rounded-full border border-white/10 bg-white/[0.04] px-2 py-0.5 font-medium text-zinc-300">
            {MOOD_LABEL[clip.mood] ?? clip.mood}
          </span>
          <span title="Highlight score out of 100">Score {Math.round(clip.score)}</span>
          {clip.music_title && (
            <span className="ml-auto truncate" title={`Music: ${clip.music_title}`}>
              ♪ {clip.music_title.split(" — ")[0]}
            </span>
          )}
        </div>

        <h3 className="mt-2 line-clamp-2 text-sm font-semibold leading-5 text-zinc-50">{clip.title}</h3>
        <p className="mt-1.5 line-clamp-3 text-xs leading-5 text-zinc-400">{clip.description}</p>

        <div className="mt-2 flex flex-wrap gap-1">
          {clip.hashtags.slice(0, 5).map((tag) => (
            <span key={tag} className="text-[11px] font-medium text-sky-300/90">
              {tag}
            </span>
          ))}
        </div>

        <div className="mt-3 flex items-center justify-between gap-2 border-t border-white/5 pt-3 text-xs text-zinc-500">
          <span className="font-mono">
            {formatClock(clip.start_sec)}–{formatClock(clip.end_sec)} in source
          </span>
        </div>

        <div className="mt-3 flex items-center gap-2">
          <a
            href={clipDownloadUrl(job.id, clip.id)}
            className="inline-flex flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl bg-white/[0.08] px-3 py-2 text-xs font-semibold text-zinc-50 transition hover:bg-white/[0.14]"
          >
            <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-3.5 w-3.5">
              <path d="M10 3v9m0 0L6.5 8.5M10 12l3.5-3.5M4 15.5h12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            Download MP4
          </a>
          <button
            type="button"
            onClick={copyCaption}
            className="inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-white/10 px-3 py-2 text-xs font-medium text-zinc-200 transition hover:bg-white/[0.06]"
          >
            {copied ? "Copied!" : "Copy caption"}
          </button>
        </div>
      </div>
    </article>
  );
}
