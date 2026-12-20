"use client";

import { useState, type FormEvent } from "react";
import { ApiError, reprocessJob } from "@/lib/api";
import {
  ASPECT_RATIO_OPTIONS,
  CAPTION_STYLE_OPTIONS,
  type AspectRatio,
  type CaptionStyle,
  type Job,
  type JobOptions,
} from "@/lib/types";

/** Change caption style, aspect ratio, clip count or length and render new clips from the same source. */
export default function ReprocessPanel({ job }: { job: Job }) {
  const [options, setOptions] = useState<JobOptions>({ ...job.options });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function update<K extends keyof JobOptions>(key: K, value: JobOptions[K]) {
    setOptions((prev) => ({ ...prev, [key]: value }));
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (options.min_clip_sec >= options.max_clip_sec) {
      setError("Minimum clip length must be smaller than maximum clip length.");
      return;
    }
    if (options.max_clip_sec - options.min_clip_sec < 5) {
      setError("Keep at least 5 seconds between the minimum and maximum clip length.");
      return;
    }
    setBusy(true);
    try {
      await reprocessJob(job.id, options);
      window.location.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not start the new render. Is the backend running?");
      setBusy(false);
    }
  }

  return (
    <section className="rounded-3xl border border-white/10 bg-zinc-950/60 p-5 shadow-xl shadow-black/30 backdrop-blur-xl sm:p-6">
      <p className="text-xs font-medium uppercase tracking-wider text-zinc-500">Tune the result</p>
      <h2 className="mt-1 text-base font-semibold text-zinc-100">Make new clips from the same video</h2>
      <p className="mt-1 text-sm text-zinc-400">
        Change the look or the clip settings. ClipForge reuses the video and transcript, so only the highlight search and
        rendering run again.
      </p>

      <form onSubmit={onSubmit} className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="mb-1.5 block text-xs font-medium text-zinc-400">Caption style</span>
          <select
            value={options.caption_style}
            disabled={busy}
            onChange={(e) => update("caption_style", e.target.value as CaptionStyle)}
            className="h-11 w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 text-sm text-zinc-100 outline-none focus:border-amber-300/60 disabled:opacity-60"
          >
            {CAPTION_STYLE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value} className="bg-zinc-900">
                {o.label} — {o.hint}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-sm">
          <span className="mb-1.5 block text-xs font-medium text-zinc-400">Aspect ratio</span>
          <select
            value={options.aspect_ratio}
            disabled={busy}
            onChange={(e) => update("aspect_ratio", e.target.value as AspectRatio)}
            className="h-11 w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 text-sm text-zinc-100 outline-none focus:border-amber-300/60 disabled:opacity-60"
          >
            {ASPECT_RATIO_OPTIONS.map((o) => (
              <option key={o.value} value={o.value} className="bg-zinc-900">
                {o.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-sm">
          <span className="mb-1.5 block text-xs font-medium text-zinc-400">Number of clips: {options.num_clips}</span>
          <input
            type="range"
            min={1}
            max={15}
            step={1}
            value={options.num_clips}
            disabled={busy}
            onChange={(e) => update("num_clips", Number(e.target.value))}
            className="h-11 w-full accent-amber-400"
          />
        </label>

        <div className="grid grid-cols-2 gap-3">
          <label className="block text-sm">
            <span className="mb-1.5 block text-xs font-medium text-zinc-400">Min length (s)</span>
            <input
              type="number"
              min={10}
              max={60}
              value={options.min_clip_sec}
              disabled={busy}
              onChange={(e) => update("min_clip_sec", Number(e.target.value))}
              className="h-11 w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 text-sm text-zinc-100 outline-none focus:border-amber-300/60 disabled:opacity-60"
            />
          </label>
          <label className="block text-sm">
            <span className="mb-1.5 block text-xs font-medium text-zinc-400">Max length (s)</span>
            <input
              type="number"
              min={20}
              max={120}
              value={options.max_clip_sec}
              disabled={busy}
              onChange={(e) => update("max_clip_sec", Number(e.target.value))}
              className="h-11 w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 text-sm text-zinc-100 outline-none focus:border-amber-300/60 disabled:opacity-60"
            />
          </label>
        </div>

        <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-white/5 bg-white/[0.02] px-3.5 py-3 text-sm text-zinc-300 sm:col-span-2">
          <input
            type="checkbox"
            checked={options.music_enabled}
            disabled={busy}
            onChange={(e) => update("music_enabled", e.target.checked)}
            className="h-4 w-4 cursor-pointer rounded border-white/20 bg-white/10 accent-amber-400"
          />
          Add background music from my library
        </label>

        {error && (
          <p role="alert" className="text-sm text-red-300 sm:col-span-2">
            {error}
          </p>
        )}

        <div className="flex justify-end sm:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 shadow-lg shadow-orange-500/20 transition hover:brightness-110 disabled:cursor-wait disabled:opacity-70"
          >
            {busy ? "Starting…" : "Render new clips"}
          </button>
        </div>
      </form>
    </section>
  );
}
