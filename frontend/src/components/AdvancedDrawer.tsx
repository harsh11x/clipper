"use client";

import { useState } from "react";
import {
  ASPECT_RATIO_OPTIONS,
  CAPTION_STYLE_OPTIONS,
  DEFAULT_OPTIONS,
  type AspectRatio,
  type CaptionStyle,
  type JobOptions,
} from "@/lib/types";

interface Props {
  options: JobOptions;
  onChange: (next: JobOptions) => void;
  disabled?: boolean;
}

const fieldClass =
  "w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-zinc-100 outline-none transition focus:border-amber-300/60 focus:bg-white/[0.06] disabled:opacity-50 [&>option]:bg-zinc-900";
const labelClass = "mb-1.5 block text-xs font-medium uppercase tracking-wider text-zinc-400";

export default function AdvancedDrawer({ options, onChange, disabled }: Props) {
  const [open, setOpen] = useState(false);
  const isDefault = JSON.stringify(options) === JSON.stringify(DEFAULT_OPTIONS);

  function set<K extends keyof JobOptions>(key: K, value: JobOptions[K]) {
    onChange({ ...options, [key]: value });
  }

  return (
    <div className="mt-5 border-t border-white/10 pt-4">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls="advanced-options"
        className="group flex w-full items-center justify-between rounded-lg px-1 py-1 text-left text-sm text-zinc-400 transition hover:text-zinc-100"
      >
        <span className="flex items-center gap-2">
          <svg viewBox="0 0 20 20" fill="none" className="h-4 w-4 text-zinc-500 transition group-hover:text-amber-300" aria-hidden>
            <path d="M4 6h8M15 6h1M4 14h1M8 14h8M12 4v4M8 12v4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          Advanced
          {!isDefault && (
            <span className="rounded-full bg-amber-400/15 px-2 py-0.5 text-[11px] font-medium text-amber-300">
              Custom settings
            </span>
          )}
        </span>
        <span className="flex items-center gap-2 text-xs text-zinc-500">
          {isDefault ? "Using recommended defaults" : "Edit"}
          <svg
            viewBox="0 0 20 20"
            fill="none"
            aria-hidden
            className={`h-4 w-4 transition-transform duration-200 ${open ? "rotate-180" : ""}`}
          >
            <path d="M5 8l5 5 5-5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
      </button>

      {open && (
        <div id="advanced-options" className="cf-fade-up mt-4 grid gap-5 rounded-2xl border border-white/10 bg-black/20 p-5 sm:grid-cols-2">
          <div>
            <label htmlFor="caption-style" className={labelClass}>Caption style</label>
            <select
              id="caption-style"
              className={fieldClass}
              value={options.caption_style}
              disabled={disabled}
              onChange={(e) => set("caption_style", e.target.value as CaptionStyle)}
            >
              {CAPTION_STYLE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="mt-1.5 text-xs text-zinc-500">
              {CAPTION_STYLE_OPTIONS.find((o) => o.value === options.caption_style)?.hint}
            </p>
          </div>

          <div>
            <label htmlFor="aspect-ratio" className={labelClass}>Aspect ratio</label>
            <select
              id="aspect-ratio"
              className={fieldClass}
              value={options.aspect_ratio}
              disabled={disabled}
              onChange={(e) => set("aspect_ratio", e.target.value as AspectRatio)}
            >
              {ASPECT_RATIO_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <span className={labelClass}>Clip length (seconds)</span>
            <div className="flex items-center gap-2">
              <input
                type="number"
                aria-label="Minimum clip length in seconds"
                min={10}
                max={119}
                value={options.min_clip_sec}
                disabled={disabled}
                onChange={(e) => set("min_clip_sec", clampInt(e.target.value, 10, 119, 20))}
                className={fieldClass}
              />
              <span className="text-zinc-500">to</span>
              <input
                type="number"
                aria-label="Maximum clip length in seconds"
                min={15}
                max={120}
                value={options.max_clip_sec}
                disabled={disabled}
                onChange={(e) => set("max_clip_sec", clampInt(e.target.value, 15, 120, 60))}
                className={fieldClass}
              />
            </div>
            <p className="mt-1.5 text-xs text-zinc-500">Short clips: 20–60 s. Keep the range at least 5 s wide.</p>
          </div>

          <div>
            <label htmlFor="num-clips" className={labelClass}>
              Number of clips <span className="ml-1 text-amber-300">{options.num_clips}</span>
            </label>
            <input
              id="num-clips"
              type="range"
              min={1}
              max={15}
              step={1}
              value={options.num_clips}
              disabled={disabled}
              onChange={(e) => set("num_clips", Number(e.target.value))}
              className="mt-2 w-full accent-amber-400"
            />
            <p className="mt-1.5 text-xs text-zinc-500">You get this many clips when the video has enough good moments.</p>
          </div>

          <div className="sm:col-span-2">
            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-zinc-200">Background music</p>
                <p className="mt-0.5 text-xs text-zinc-500">Pick a track from your music library by mood and energy. It ducks under speech.</p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={options.music_enabled}
                aria-label="Background music"
                disabled={disabled}
                onClick={() => set("music_enabled", !options.music_enabled)}
                className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-50 ${
                  options.music_enabled ? "bg-amber-400" : "bg-white/15"
                }`}
              >
                <span
                  className={`absolute top-0.5 h-5 w-5 rounded-full bg-zinc-950 shadow transition-all ${
                    options.music_enabled ? "left-[22px]" : "left-0.5"
                  }`}
                />
              </button>
            </div>
          </div>

          {!isDefault && (
            <div className="sm:col-span-2">
              <button
                type="button"
                onClick={() => onChange({ ...DEFAULT_OPTIONS })}
                disabled={disabled}
                className="text-xs font-medium text-amber-300 underline-offset-4 transition hover:underline disabled:opacity-50"
              >
                Reset to defaults
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function clampInt(raw: string, min: number, max: number, fallback: number): number {
  const n = Number.parseInt(raw, 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}
