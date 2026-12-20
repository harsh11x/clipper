import { jobTranscriptDownloadUrl } from "@/lib/api";
import { formatClock, formatDuration } from "@/lib/format";
import type { Job, Transcript } from "@/lib/types";

export default function TranscriptPreview({ job, transcript }: { job: Job; transcript: Transcript | null }) {
  return (
    <details className="group rounded-3xl border border-white/10 bg-zinc-950/60 shadow-xl shadow-black/30 backdrop-blur-xl">
      <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 rounded-3xl p-5 sm:p-6 [&::-webkit-details-marker]:hidden">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-zinc-500">Source details</p>
          <h2 className="mt-1 text-base font-semibold text-zinc-100">
            Transcript and source info
            <span className="ml-2 text-xs font-normal text-zinc-500">
              {transcript ? `${transcript.word_count.toLocaleString()} words · ${transcript.segments.length} segments · ${transcript.language}` : ""}
            </span>
          </h2>
        </div>
        <div className="flex items-center gap-3">
          {transcript && (
            <a
              href={jobTranscriptDownloadUrl(job.id)}
              target="_blank"
              rel="noreferrer"
              onClick={(e) => e.stopPropagation()}
              className="rounded-xl border border-white/10 bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-zinc-100 transition hover:bg-white/10"
            >
              Download JSON
            </a>
          )}
          <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4 text-zinc-500 transition group-open:rotate-180">
            <path d="M5 8l5 5 5-5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </div>
      </summary>

      <div className="px-5 pb-5 sm:px-6 sm:pb-6">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="Source" value={job.width && job.height ? `${job.width}×${job.height}` : "—"} sub={job.fps ? `${Math.round(job.fps)} fps` : undefined} />
          <Stat label="Duration" value={formatDuration(job.duration_sec)} />
          <Stat label="Language" value={transcript ? transcript.language : "…"} sub={transcript ? `${Math.round(transcript.language_probability * 100)}% sure` : undefined} />
          <Stat label="Words" value={transcript ? transcript.word_count.toLocaleString() : "…"} sub={transcript ? `${transcript.segments.length} segments` : undefined} />
        </dl>

        {transcript ? (
          <div className="mt-5">
            <div className="mb-2 flex items-center justify-between text-xs text-zinc-500">
              <span>Transcript</span>
              <span>Model: {transcript.model}</span>
            </div>
            <ol className="cf-scrollbar max-h-[340px] space-y-1.5 overflow-y-auto rounded-2xl border border-white/5 bg-black/30 p-3 text-sm leading-6">
              {transcript.segments.map((seg) => (
                <li key={seg.id} className="flex gap-3">
                  <span className="mt-px w-12 shrink-0 select-none font-mono text-xs leading-6 text-amber-300/80">
                    {formatClock(seg.start)}
                  </span>
                  <span className="text-zinc-200">{seg.text}</span>
                </li>
              ))}
            </ol>
          </div>
        ) : (
          <div className="mt-5 space-y-2">
            <div className="cf-shimmer h-4 w-full rounded-md" />
            <div className="cf-shimmer h-4 w-11/12 rounded-md" />
            <div className="cf-shimmer h-4 w-4/5 rounded-md" />
          </div>
        )}
      </div>
    </details>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-2xl border border-white/5 bg-white/[0.03] px-4 py-3">
      <dt className="text-[11px] font-medium uppercase tracking-wider text-zinc-500">{label}</dt>
      <dd className="mt-0.5 text-sm font-semibold text-zinc-100">
        {value}
        {sub && <span className="ml-1.5 text-xs font-normal text-zinc-500">{sub}</span>}
      </dd>
    </div>
  );
}
