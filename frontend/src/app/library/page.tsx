import Link from "next/link";
import LibraryView from "@/components/LibraryView";

export default function LibraryPage() {
  return (
    <div className="flex flex-1 flex-col">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-6">
        <Link href="/" className="inline-flex items-center gap-1.5 text-sm text-zinc-400 transition hover:text-zinc-100">
          <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4">
            <path d="M12 5l-5 5 5 5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          New video
        </Link>
        <span className="inline-flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-amber-300 via-orange-400 to-rose-500">
            <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4 w-4 text-zinc-950">
              <path d="M11.2 2.5L4.5 11h4.6l-1 6.5 6.9-9h-4.7l.9-6z" fill="currentColor" />
            </svg>
          </span>
          <span className="text-base font-semibold tracking-tight text-zinc-50">
            Clip<span className="text-amber-300">Forge</span>
          </span>
        </span>
        <span className="w-20" aria-hidden />
      </header>
      <main className="mx-auto w-full max-w-4xl flex-1 px-6 pb-16">
        <p className="text-xs font-medium uppercase tracking-wider text-amber-300">Music library</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-zinc-50">Your own music, picked for each clip</h1>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-zinc-400">
          ClipForge never downloads music from other platforms. Tracks in this library are matched to the mood of each
          clip and ducked under the speech. The demo tracks are made locally by ClipForge; add your own files and delete
          any demo track you do not want.
        </p>
        <div className="mt-6">
          <LibraryView />
        </div>
      </main>
    </div>
  );
}
