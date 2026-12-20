"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import ProgressStepper from "@/components/ProgressStepper";
import ReprocessPanel from "@/components/ReprocessPanel";
import ResultsGallery from "@/components/ResultsGallery";
import TranscriptPreview from "@/components/TranscriptPreview";
import { ApiError, getJob, getTranscript, jobEventsUrl, reprocessJob } from "@/lib/api";
import { formatDuration, hostnameOf, parseServerDate } from "@/lib/format";
import { saveLastJob } from "@/lib/lastJob";
import { TERMINAL_STATUSES, type Job, type Transcript } from "@/lib/types";

function isTerminal(j: Job): boolean {
  return TERMINAL_STATUSES.includes(j.status);
}

export default function JobView() {
  const params = useParams<{ id: string }>();
  const jobId = typeof params.id === "string" ? params.id : "";
  const router = useRouter();
  const [job, setJob] = useState<Job | null>(null);
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [live, setLive] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const loaded = job !== null;

  async function retryJob() {
    if (!job) return;
    setRetryError(null);
    setRetrying(true);
    try {
      await reprocessJob(job.id);
      window.location.reload();
    } catch (err) {
      setRetryError(err instanceof ApiError ? err.message : "Could not start the job again. Is the backend running?");
      setRetrying(false);
    }
  }

  // 1) Snapshot first, so a page refresh or a return visit shows the current state at once.
  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    getJob(jobId)
      .then((j) => {
        if (cancelled) return;
        setJob(j);
        saveLastJob(j);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoadError(err instanceof ApiError && err.status === 404 ? "This job does not exist." : "Could not load this job. Is the backend running?");
      });
    return () => {
      cancelled = true;
    };
  }, [jobId]);

  // 2) Live updates over Server-Sent Events. Falls back to polling if the stream keeps failing.
  useEffect(() => {
    if (!jobId || !loaded) return;
    let stopped = false;
    let errors = 0;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    const es = new EventSource(jobEventsUrl(jobId));

    const stop = () => {
      stopped = true;
      es.close();
      if (pollTimer) clearInterval(pollTimer);
    };
    const apply = (j: Job) => {
      setJob(j);
      saveLastJob(j);
      if (isTerminal(j)) {
        setLive(false);
        stop();
      }
    };

    es.onopen = () => {
      errors = 0;
      setLive(true);
    };
    es.addEventListener("job", (event) => {
      try {
        apply(JSON.parse((event as MessageEvent).data) as Job);
      } catch {
        // ignore a malformed frame; the next frame or a poll fixes it
      }
    });
    es.onerror = () => {
      setLive(false);
      errors += 1;
      if (errors >= 3 && !stopped && !pollTimer) {
        es.close();
        const poll = async () => {
          try {
            apply(await getJob(jobId));
          } catch {
            // try again on the next tick
          }
        };
        void poll();
        pollTimer = setInterval(poll, 2000);
      }
    };
    return stop;
    // Subscribe once per job. Terminal state closes the stream from inside.
  }, [jobId, loaded]);

  // 3) When the pipeline is done, load the transcript for the preview.
  const completed = job?.status === "completed";
  useEffect(() => {
    if (!jobId || !completed || transcript) return;
    let cancelled = false;
    getTranscript(jobId)
      .then((t) => {
        if (!cancelled) setTranscript(t);
      })
      .catch(() => {
        // preview is optional
      });
    return () => {
      cancelled = true;
    };
  }, [jobId, completed, transcript]);

  // Elapsed timer
  useEffect(() => {
    if (!job || isTerminal(job)) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [job]);

  const elapsed = useMemo(() => {
    if (!job?.started_at) return 0;
    const start = parseServerDate(job.started_at);
    const end = job.completed_at
      ? parseServerDate(job.completed_at)
      : job.status === "completed"
        ? parseServerDate(job.updated_at)
        : now;
    if (!Number.isFinite(start) || !Number.isFinite(end)) return 0;
    return Math.max(0, (end - start) / 1000);
  }, [job, now]);

  if (loadError) {
    return (
      <Shell title="Clip job" onBack={() => router.push("/")}>
        <div className="rounded-3xl border border-red-400/30 bg-red-500/10 p-6 text-center">
          <p className="text-base font-medium text-red-200">{loadError}</p>
          <Link href="/" className="mt-4 inline-block rounded-xl bg-white/10 px-4 py-2 text-sm font-medium text-zinc-100 transition hover:bg-white/15">
            Start a new job
          </Link>
        </div>
      </Shell>
    );
  }

  if (!job) {
    return (
      <Shell title="Loading job…" onBack={() => router.push("/")}>
        <div className="space-y-4">
          <div className="cf-shimmer h-32 rounded-3xl" />
          <div className="cf-shimmer h-56 rounded-3xl" />
        </div>
      </Shell>
    );
  }

  const sourceLabel = job.source_type === "upload" ? job.source_filename ?? "Uploaded file" : hostnameOf(job.source_url);
  const heading = job.title ?? (isTerminal(job) ? "Your clip job" : "Processing your video…");
  const subParts = [sourceLabel];
  if (job.duration_sec) subParts.push(formatDuration(job.duration_sec));
  if (job.width && job.height) subParts.push(`${job.width}×${job.height}`);
  subParts.push(`${job.options.num_clips} clips · ${job.options.aspect_ratio} · captions: ${job.options.caption_style}`);

  return (
    <Shell title={heading} subtitle={subParts.filter(Boolean).join("  ·  ")} onBack={() => router.push("/")}>
      <div className="space-y-5">
        {!live && !isTerminal(job) && (
          <p className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-zinc-400">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-zinc-400" />
            Reconnecting to live updates… The job keeps running on the server. You can leave this page and come back.
          </p>
        )}

        <ProgressStepper job={job} elapsed={elapsed} />

        {job.status === "failed" && (
          <section className="cf-fade-up rounded-3xl border border-red-400/30 bg-red-500/[0.08] p-5 sm:p-6">
            <h2 className="text-lg font-semibold text-red-100">The job stopped</h2>
            <p className="mt-2 whitespace-pre-line text-sm leading-6 text-red-100/90">{job.error ?? "An unknown error occurred."}</p>
            {job.source_url && (
              <p className="mt-3 truncate text-xs text-red-200/60">{job.source_url}</p>
            )}
            <div className="mt-5 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={retryJob}
                disabled={retrying}
                className="rounded-xl bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 px-4 py-2 text-sm font-semibold text-zinc-950 shadow-lg shadow-orange-500/20 transition hover:brightness-110 disabled:cursor-wait disabled:opacity-70"
              >
                {retrying ? "Starting…" : "Run this job again"}
              </button>
              <button
                type="button"
                onClick={() => router.push("/")}
                className="rounded-xl bg-white/10 px-4 py-2 text-sm font-medium text-zinc-50 transition hover:bg-white/15"
              >
                Try another video
              </button>
            </div>
            {retryError && <p className="mt-3 text-xs text-red-200">{retryError}</p>}
          </section>
        )}

        {job.clips.length > 0 && <ResultsGallery job={job} />}

        {job.status === "completed" && <ReprocessPanel key={job.id} job={job} />}

        {job.status === "completed" && <TranscriptPreview job={job} transcript={transcript} />}
      </div>
    </Shell>
  );
}

function Shell({
  children,
  onBack,
  title,
  subtitle,
}: {
  children: React.ReactNode;
  onBack: () => void;
  title: string;
  subtitle?: string;
}) {
  return (
    <div className="flex flex-1 flex-col">
      <header className="mx-auto flex w-full max-w-4xl items-center justify-between px-6 py-6">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-sm text-zinc-400 transition hover:text-zinc-100"
        >
          <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4">
            <path d="M12 5l-5 5 5 5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          New video
        </button>
        <Link href="/" className="inline-flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-amber-300 via-orange-400 to-rose-500">
            <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4 text-zinc-950">
              <path d="M11.2 2.5L4.5 11h4.6l-1 6.5 6.9-9h-4.7l.9-6z" fill="currentColor" />
            </svg>
          </span>
          <span className="text-base font-semibold tracking-tight text-zinc-50">
            Clip<span className="text-amber-300">Forge</span>
          </span>
        </Link>
        <span className="w-20" aria-hidden />
      </header>
      <main className="mx-auto w-full max-w-4xl flex-1 px-6 pb-16">
        <div className="mb-5">
          <h1 className="line-clamp-2 text-2xl font-semibold tracking-tight text-zinc-50">{title}</h1>
          {subtitle && <p className="mt-1.5 truncate text-sm text-zinc-400">{subtitle}</p>}
        </div>
        {children}
      </main>
    </div>
  );
}
