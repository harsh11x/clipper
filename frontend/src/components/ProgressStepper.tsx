import type { Job, Stage } from "@/lib/types";

const STATUS_TEXT: Record<Job["status"], string> = {
  queued: "Queued",
  running: "Processing",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function StatusBadge({ status }: { status: Job["status"] }) {
  const tone =
    status === "completed"
      ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-300"
      : status === "failed"
        ? "border-red-400/30 bg-red-400/10 text-red-300"
        : status === "running"
          ? "border-amber-300/30 bg-amber-300/10 text-amber-200"
          : "border-white/10 bg-white/[0.04] text-zinc-300";
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${tone}`}>
      {status === "running" && (
        <span className="relative flex h-1.5 w-1.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-300 opacity-70" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-amber-300" />
        </span>
      )}
      {STATUS_TEXT[status]}
    </span>
  );
}

export default function ProgressStepper({ job, elapsed }: { job: Job; elapsed: number }) {
  return (
    <section aria-label="Job progress" className="rounded-3xl border border-white/10 bg-zinc-950/60 p-5 shadow-xl shadow-black/30 backdrop-blur-xl sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <StatusBadge status={job.status} />
          <span className="text-sm text-zinc-400">
            {job.status === "running" || job.status === "queued" ? `Elapsed ${formatElapsed(elapsed)}` : job.status === "completed" && job.completed_at ? `Finished in ${formatElapsed(elapsed)}` : null}
          </span>
        </div>
        <span className="font-mono text-2xl font-semibold tabular-nums text-zinc-50">
          {Math.round(job.progress)}
          <span className="text-base text-zinc-500">%</span>
        </span>
      </div>

      <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-white/[0.07]">
        <div
          className={`h-full rounded-full bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 transition-[width] duration-700 ease-out ${
            job.status === "failed" ? "opacity-40" : ""
          }`}
          style={{ width: `${Math.max(2, Math.min(100, job.progress))}%` }}
        />
      </div>

      <ol className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {job.stages.map((stage, index) => (
          <StageItem key={stage.stage} stage={stage} index={index + 1} />
        ))}
      </ol>
    </section>
  );
}

function StageItem({ stage, index }: { stage: Stage; index: number }) {
  const { status } = stage;
  return (
    <li
      aria-current={status === "running" ? "step" : undefined}
      className={`flex items-start gap-3 rounded-2xl border p-3.5 transition ${
        status === "running"
          ? "border-amber-300/30 bg-amber-300/[0.06]"
          : status === "done"
            ? "border-white/10 bg-white/[0.03]"
            : status === "failed"
              ? "border-red-400/30 bg-red-500/[0.06]"
              : "border-white/5 bg-white/[0.015]"
      }`}
    >
      <StepIcon status={status} index={index} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <p className={`text-sm font-medium ${status === "pending" ? "text-zinc-500" : "text-zinc-100"}`}>{stage.label}</p>
          {status === "running" && stage.attempts > 1 && (
            <span className="text-[11px] text-amber-300/80">try {stage.attempts}</span>
          )}
        </div>
        <p
          className={`mt-0.5 truncate text-xs ${
            status === "failed" ? "text-red-300" : status === "running" ? "text-amber-200/90" : "text-zinc-500"
          }`}
          title={status === "failed" ? (stage.error ?? undefined) : (stage.message ?? undefined)}
        >
          {status === "pending" && "Waiting"}
          {status === "running" && (stage.message ?? "Working…")}
          {status === "done" && (stage.message ?? "Done")}
          {status === "failed" && (stage.error ?? "Failed")}
        </p>
        {status === "running" && (
          <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-amber-300 transition-[width] duration-500"
              style={{ width: `${Math.max(3, stage.progress * 100)}%` }}
            />
          </div>
        )}
      </div>
    </li>
  );
}

function StepIcon({ status, index }: { status: Stage["status"]; index: number }) {
  if (status === "done") {
    return (
      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-emerald-400/15 text-emerald-300">
        <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-3.5 w-3.5">
          <path d="M5 10.5l3.2 3.2L15 7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
    );
  }
  if (status === "running") {
    return (
      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-amber-300/40 bg-amber-300/10 text-amber-200">
        <svg className="h-3.5 w-3.5 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden>
          <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
          <path d="M21 12a9 9 0 00-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
        </svg>
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-red-400/15 text-red-300">
        <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-3.5 w-3.5">
          <path d="M6.5 6.5l7 7m0-7l-7 7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </span>
    );
  }
  return (
    <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-white/10 text-[11px] font-semibold text-zinc-500">
      {index}
    </span>
  );
}

export function formatElapsed(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${String(sec).padStart(2, "0")}s`;
  return `${sec}s`;
}
