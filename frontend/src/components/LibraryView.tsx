"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, deleteMusic, getHealth, listMusic, trackAudioUrl, updateMusic, uploadMusic } from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { MUSIC_MOOD_OPTIONS, type MusicMood, type MusicTrack } from "@/lib/types";

const TOKEN_KEY = "clipforge:adminToken";
const AUDIO_EXTS = [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"];

const fieldClass =
  "w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-zinc-100 outline-none transition placeholder:text-zinc-500 focus:border-amber-300/60 focus:bg-white/[0.06] disabled:opacity-50 [&>option]:bg-zinc-900";
const labelClass = "mb-1.5 block text-xs font-medium uppercase tracking-wider text-zinc-400";

export default function LibraryView() {
  const [tracks, setTracks] = useState<MusicTrack[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [playing, setPlaying] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const refresh = useCallback(async () => {
    try {
      setTracks(await listMusic());
      setLoadError(null);
    } catch {
      setLoadError("Could not load the music library. Is the backend running?");
    }
  }, []);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(TOKEN_KEY);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- restore the saved admin token once on mount
      if (saved) setToken(saved);
    } catch {
      // storage can be disabled
    }
    void refresh();
  }, [refresh]);

  useEffect(() => {
    return () => {
      audioRef.current?.pause();
    };
  }, []);

  function saveToken(value: string) {
    setToken(value);
    try {
      window.localStorage.setItem(TOKEN_KEY, value);
    } catch {
      // ignore
    }
  }

  function togglePlay(track: MusicTrack) {
    if (playing === track.id) {
      audioRef.current?.pause();
      setPlaying(null);
      return;
    }
    audioRef.current?.pause();
    const audio = new Audio(trackAudioUrl(track.id));
    audioRef.current = audio;
    audio.onended = () => setPlaying(null);
    audio.play().then(() => setPlaying(track.id)).catch(() => setPlaying(null));
  }

  return (
    <div className="space-y-5">
      <details className="rounded-2xl border border-white/10 bg-zinc-950/60 p-4">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm text-zinc-300 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="font-medium">Admin access</span>
            <span className="ml-2 text-xs text-zinc-500">Needed to add, edit or delete tracks (ADMIN_TOKEN on the server).</span>
          </span>
          <span className="text-xs text-amber-300">{token ? "Token saved" : "Set token"}</span>
        </summary>
        <div className="mt-3 flex flex-col gap-2 sm:flex-row">
          <input
            type="password"
            value={token}
            onChange={(e) => saveToken(e.target.value)}
            placeholder="Admin token"
            autoComplete="off"
            className={fieldClass}
            aria-label="Admin token"
          />
        </div>
      </details>

      {token && <UploadForm token={token} onUploaded={refresh} />}

      {loadError && (
        <div role="alert" className="rounded-xl border border-red-400/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
          {loadError}
        </div>
      )}

      {tracks === null && !loadError && (
        <div className="space-y-3">
          <div className="cf-shimmer h-16 rounded-2xl" />
          <div className="cf-shimmer h-16 rounded-2xl" />
          <div className="cf-shimmer h-16 rounded-2xl" />
        </div>
      )}

      {tracks !== null && tracks.length === 0 && (
        <div className="rounded-2xl border border-white/10 bg-white/[0.02] p-6 text-center text-sm text-zinc-400">
          The library is empty. Add a track above, or turn on a demo track. Clips are rendered without music until a
          track exists.
        </div>
      )}

      {tracks !== null && tracks.length > 0 && (
        <ul className="space-y-2.5">
          {tracks.map((track) => (
            <TrackRow
              key={track.id}
              track={track}
              token={token}
              playing={playing === track.id}
              onTogglePlay={() => togglePlay(track)}
              onChanged={refresh}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function UploadForm({ token, onUploaded }: { token: string; onUploaded: () => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [artist, setArtist] = useState("");
  const [mood, setMood] = useState<MusicMood>("chill");
  const [energy, setEnergy] = useState(3);
  const [bpm, setBpm] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setMessage(null);
    if (!file) {
      setMessage({ kind: "error", text: "Choose an audio file first." });
      return;
    }
    const bpmValue = bpm.trim() === "" ? null : Number(bpm);
    if (bpmValue != null && (!Number.isFinite(bpmValue) || bpmValue < 20 || bpmValue > 300)) {
      setMessage({ kind: "error", text: "BPM must be between 20 and 300, or leave it empty." });
      return;
    }
    setBusy(true);
    try {
      // On Vercel the audio goes straight from the browser to Vercel Blob (no 4.5 MB limit).
      let remoteStorage = false;
      try {
        remoteStorage = (await getHealth()).remote_storage;
      } catch {
        remoteStorage = false;
      }
      const track = await uploadMusic({ file, title, artist, mood, energy, bpm: bpmValue }, token, remoteStorage);
      setMessage({ kind: "ok", text: `Added “${track.title}”.` });
      setFile(null);
      setTitle("");
      setArtist("");
      setBpm("");
      if (fileRef.current) fileRef.current.value = "";
      await onUploaded();
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof ApiError || (err instanceof Error && !(err instanceof TypeError)) ? err.message : "Upload failed. Is the backend running?",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="rounded-2xl border border-white/10 bg-zinc-950/60 p-5">
      <h2 className="text-base font-semibold text-zinc-100">Add a track</h2>
      <p className="mt-1 text-xs text-zinc-500">
        MP3, WAV, M4A, AAC, OGG or FLAC. Up to 40 MB. Use music you have the right to use.
      </p>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label htmlFor="track-file" className={labelClass}>Audio file</label>
          <input
            ref={fileRef}
            id="track-file"
            type="file"
            accept={AUDIO_EXTS.join(",")}
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              setFile(f);
              if (f && !title) setTitle(f.name.replace(/\.[^.]+$/, ""));
            }}
            className="block w-full cursor-pointer rounded-xl border border-white/10 bg-white/[0.04] text-sm text-zinc-300 file:mr-3 file:cursor-pointer file:rounded-l-xl file:border-0 file:bg-white/10 file:px-3 file:py-2 file:text-sm file:font-medium file:text-zinc-100 hover:file:bg-white/15"
          />
        </div>
        <div>
          <label htmlFor="track-title" className={labelClass}>Title</label>
          <input id="track-title" className={fieldClass} value={title} disabled={busy} onChange={(e) => setTitle(e.target.value)} placeholder="Track title" />
        </div>
        <div>
          <label htmlFor="track-artist" className={labelClass}>Artist</label>
          <input id="track-artist" className={fieldClass} value={artist} disabled={busy} onChange={(e) => setArtist(e.target.value)} placeholder="Optional" />
        </div>
        <div>
          <label htmlFor="track-mood" className={labelClass}>Mood</label>
          <select id="track-mood" className={fieldClass} value={mood} disabled={busy} onChange={(e) => setMood(e.target.value as MusicMood)}>
            {MUSIC_MOOD_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label} — {o.hint}</option>
            ))}
          </select>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor="track-energy" className={labelClass}>Energy</label>
            <select id="track-energy" className={fieldClass} value={energy} disabled={busy} onChange={(e) => setEnergy(Number(e.target.value))}>
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>{n}{n === 1 ? " — calm" : n === 5 ? " — high" : ""}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="track-bpm" className={labelClass}>BPM</label>
            <input id="track-bpm" type="number" min={20} max={300} className={fieldClass} value={bpm} disabled={busy} onChange={(e) => setBpm(e.target.value)} placeholder="Optional" />
          </div>
        </div>
      </div>
      {message && (
        <p role={message.kind === "error" ? "alert" : "status"} className={`mt-3 text-sm ${message.kind === "error" ? "text-red-300" : "text-emerald-300"}`}>
          {message.text}
        </p>
      )}
      <button
        type="submit"
        disabled={busy}
        className="mt-4 inline-flex items-center justify-center rounded-xl bg-gradient-to-r from-amber-300 via-orange-400 to-rose-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 shadow-lg shadow-orange-500/20 transition hover:brightness-110 disabled:cursor-wait disabled:opacity-70"
      >
        {busy ? "Uploading…" : "Add to library"}
      </button>
    </form>
  );
}

function TrackRow({
  track,
  token,
  playing,
  onTogglePlay,
  onChanged,
}: {
  track: MusicTrack;
  token: string;
  playing: boolean;
  onTogglePlay: () => void;
  onChanged: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [mood, setMood] = useState<MusicMood>(track.mood);
  const [energy, setEnergy] = useState(track.energy);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That did not work. Is the backend running?");
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit() {
    await run(async () => {
      await updateMusic(track.id, { mood, energy }, token);
      setEditing(false);
    });
  }

  async function remove() {
    if (!window.confirm(`Delete “${track.title}” from the library?`)) return;
    await run(() => deleteMusic(track.id, token));
  }

  return (
    <li className="rounded-2xl border border-white/10 bg-white/[0.025] p-4">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onTogglePlay}
          aria-label={playing ? `Stop ${track.title}` : `Play ${track.title}`}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/[0.08] text-zinc-100 transition hover:bg-white/[0.16]"
        >
          {playing ? (
            <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="h-4 w-4"><rect x="5" y="4.5" width="3.5" height="11" rx="1" /><rect x="11.5" y="4.5" width="3.5" height="11" rx="1" /></svg>
          ) : (
            <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="ml-0.5 h-4 w-4"><path d="M6 4.2v11.6a.6.6 0 00.92.5l9.2-5.8a.6.6 0 000-1L6.92 3.7A.6.6 0 006 4.2z" /></svg>
          )}
        </button>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-zinc-50">
            {track.title}
            {track.artist && <span className="ml-2 text-xs font-normal text-zinc-400">{track.artist}</span>}
          </p>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-zinc-500">
            <span className="capitalize text-amber-200/90">{track.mood}</span>
            <span>Energy {track.energy}/5</span>
            {track.bpm != null && <span>{Math.round(track.bpm)} BPM</span>}
            <span>{formatDuration(track.duration_sec)}</span>
            {track.id.startsWith("demo") && <span className="rounded-full border border-white/10 px-1.5 py-px text-[10px] uppercase tracking-wide">Demo</span>}
          </p>
        </div>
        {token && !editing && (
          <div className="flex items-center gap-2">
            <button type="button" disabled={busy} onClick={() => setEditing(true)} className="rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-zinc-300 transition hover:bg-white/[0.06] disabled:opacity-50">
              Edit
            </button>
            <button type="button" disabled={busy} onClick={remove} className="rounded-lg border border-red-400/20 px-2.5 py-1.5 text-xs text-red-300 transition hover:bg-red-500/10 disabled:opacity-50">
              Delete
            </button>
          </div>
        )}
      </div>

      {editing && (
        <div className="mt-3 flex flex-wrap items-end gap-3 border-t border-white/5 pt-3">
          <div>
            <label htmlFor={`mood-${track.id}`} className={labelClass}>Mood</label>
            <select id={`mood-${track.id}`} className={`${fieldClass} w-36`} value={mood} disabled={busy} onChange={(e) => setMood(e.target.value as MusicMood)}>
              {MUSIC_MOOD_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={`energy-${track.id}`} className={labelClass}>Energy</label>
            <select id={`energy-${track.id}`} className={`${fieldClass} w-28`} value={energy} disabled={busy} onChange={(e) => setEnergy(Number(e.target.value))}>
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
          </div>
          <button type="button" disabled={busy} onClick={saveEdit} className="rounded-lg bg-white/[0.1] px-3 py-2 text-xs font-semibold text-zinc-50 transition hover:bg-white/[0.16] disabled:opacity-50">
            {busy ? "Saving…" : "Save"}
          </button>
          <button type="button" disabled={busy} onClick={() => { setEditing(false); setMood(track.mood); setEnergy(track.energy); }} className="rounded-lg px-3 py-2 text-xs text-zinc-400 transition hover:text-zinc-100 disabled:opacity-50">
            Cancel
          </button>
        </div>
      )}

      {error && (
        <p role="alert" className="mt-2 text-xs text-red-300">{error}</p>
      )}
    </li>
  );
}
