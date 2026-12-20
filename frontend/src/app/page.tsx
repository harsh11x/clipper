import Link from "next/link";
import LinkForm from "@/components/LinkForm";

export default function HomePage() {
  return (
    <div className="flex flex-1 flex-col">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-6">
        <Brand />
        <nav className="flex items-center gap-4">
          <span className="hidden items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1 text-xs text-zinc-400 md:inline-flex">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            Private by default. Your videos stay on your server.
          </span>
          <Link
            href="/library"
            className="text-sm text-zinc-400 transition hover:text-zinc-100"
          >
            Music library
          </Link>
        </nav>
      </header>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col items-center px-6 pb-20 pt-10 text-center sm:pt-20">
        <span className="cf-fade-up inline-flex items-center gap-2 rounded-full border border-amber-300/20 bg-amber-300/[0.07] px-3.5 py-1.5 text-xs font-medium tracking-wide text-amber-200">
          <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-3.5 w-3.5">
            <path d="M11 2L4 11h5l-1 7 8-10h-5l0-6z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
          </svg>
          Long videos in. Ready-to-post clips out.
        </span>

        <h1 className="cf-fade-up mt-6 max-w-3xl text-balance text-4xl font-semibold tracking-tight text-zinc-50 sm:text-6xl sm:leading-[1.05]">
          Turn one link into{" "}
          <span className="bg-gradient-to-r from-amber-200 via-orange-300 to-rose-400 bg-clip-text text-transparent">
            a week of clips.
          </span>
        </h1>
        <p className="cf-fade-up mt-5 max-w-xl text-pretty text-base leading-7 text-zinc-400 sm:text-lg">
          Paste a video link and press Generate. ClipForge finds the best moments, crops them vertical, adds animated
          captions and music, and hands you finished clips.
        </p>

        <div className="cf-fade-up mt-10 flex w-full justify-center">
          <LinkForm />
        </div>

        <ul className="mt-12 grid w-full max-w-2xl grid-cols-2 gap-3 text-left text-sm text-zinc-400 sm:grid-cols-4">
          {["Finds the best moments", "Smart vertical crop", "Animated captions", "Music that fits the mood"].map((item) => (
            <li key={item} className="flex items-start gap-2 rounded-xl border border-white/5 bg-white/[0.02] px-3 py-2.5">
              <svg viewBox="0 0 20 20" fill="none" aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-amber-300">
                <path d="M5 10.5l3.2 3.2L15 7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </main>

      <footer className="mx-auto w-full max-w-5xl px-6 pb-8 text-center text-xs text-zinc-600">
        ClipForge only processes content you have the right to use. Music comes from your own library.{" "}
        <Link href="/library" className="text-zinc-400 underline-offset-4 transition hover:text-zinc-200 hover:underline">
          Manage music
        </Link>
      </footer>
    </div>
  );
}

function Brand() {
  return (
    <Link href="/" className="group inline-flex items-center gap-2.5">
      <span className="relative flex h-8 w-8 items-center justify-center rounded-xl bg-gradient-to-br from-amber-300 via-orange-400 to-rose-500 shadow-lg shadow-orange-500/25">
        <svg viewBox="0 0 20 20" fill="none" aria-hidden className="h-4.5 w-4.5 text-zinc-950">
          <path d="M11.2 2.5L4.5 11h4.6l-1 6.5 6.9-9h-4.7l.9-6z" fill="currentColor" />
        </svg>
      </span>
      <span className="text-lg font-semibold tracking-tight text-zinc-50">
        Clip<span className="text-amber-300">Forge</span>
      </span>
    </Link>
  );
}
