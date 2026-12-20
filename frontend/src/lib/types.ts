export type JobStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type StageStatus = "pending" | "running" | "done" | "failed";
export type AspectRatio = "9:16" | "16:9" | "1:1" | "4:5";

export type CaptionStyle =
  | "hormozi"
  | "pop"
  | "neon"
  | "minimal"
  | "karaoke"
  | "boxed"
  | "outline"
  | "gradient";

export interface JobOptions {
  caption_style: CaptionStyle;
  min_clip_sec: number;
  max_clip_sec: number;
  num_clips: number;
  music_enabled: boolean;
  aspect_ratio: AspectRatio;
}

export const DEFAULT_OPTIONS: JobOptions = {
  caption_style: "hormozi",
  min_clip_sec: 20,
  max_clip_sec: 60,
  num_clips: 8,
  music_enabled: true,
  aspect_ratio: "9:16",
};

export const CAPTION_STYLE_OPTIONS: { value: CaptionStyle; label: string; hint: string }[] = [
  { value: "hormozi", label: "Bold yellow highlight", hint: "Hormozi style" },
  { value: "pop", label: "Pop-in scale", hint: "Words pop as they are spoken" },
  { value: "neon", label: "Neon glow", hint: "Bright glowing letters" },
  { value: "minimal", label: "Minimal clean", hint: "Small and simple" },
  { value: "karaoke", label: "Karaoke sweep", hint: "Color sweep on the active word" },
  { value: "boxed", label: "Boxed", hint: "Words in solid boxes" },
  { value: "outline", label: "Outlined meme", hint: "Big white text, thick outline" },
  { value: "gradient", label: "Gradient", hint: "Gradient fill on keywords" },
];

export const ASPECT_RATIO_OPTIONS: { value: AspectRatio; label: string }[] = [
  { value: "9:16", label: "9:16 — Vertical (TikTok, Reels, Shorts)" },
  { value: "4:5", label: "4:5 — Portrait feed post" },
  { value: "1:1", label: "1:1 — Square" },
  { value: "16:9", label: "16:9 — Landscape" },
];

export interface Stage {
  stage: string;
  label: string;
  status: StageStatus;
  progress: number;
  message: string | null;
  error: string | null;
  attempts: number;
  started_at: string | null;
  finished_at: string | null;
}

export interface Job {
  id: string;
  source_type: "url" | "upload";
  source_url: string | null;
  source_filename: string | null;
  title: string | null;
  duration_sec: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  rights_confirmed: boolean;
  options: JobOptions;
  status: JobStatus;
  current_stage: string | null;
  progress: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
  stages: Stage[];
  clips: Clip[];
}

export type ClipStatus = "pending" | "rendered" | "failed";

export type MusicMood = "energetic" | "chill" | "dramatic" | "funny" | "inspiring";

export interface Clip {
  id: string;
  index: number;
  title: string;
  description: string;
  hashtags: string[];
  hook: string;
  mood: MusicMood;
  score: number;
  scores: Record<string, number>;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  status: ClipStatus;
  error: string | null;
  width: number | null;
  height: number | null;
  music_title: string | null;
}

export interface MusicTrack {
  id: string;
  title: string;
  artist: string;
  mood: MusicMood;
  energy: number;
  bpm: number | null;
  duration_sec: number;
  size_bytes: number;
  created_at: string;
}

export const MUSIC_MOOD_OPTIONS: { value: MusicMood; label: string; hint: string }[] = [
  { value: "energetic", label: "Energetic", hint: "Fast, high energy" },
  { value: "chill", label: "Chill", hint: "Calm background" },
  { value: "dramatic", label: "Dramatic", hint: "Serious storytelling" },
  { value: "funny", label: "Funny", hint: "Playful and light" },
  { value: "inspiring", label: "Inspiring", hint: "Motivating and bright" },
];

export interface Word {
  start: number;
  end: number;
  word: string;
  prob: number | null;
}

export interface TranscriptSegment {
  id: number;
  start: number;
  end: number;
  text: string;
  words: Word[];
  speaker: string | null;
}

export interface Transcript {
  job_id: string;
  language: string;
  language_probability: number;
  duration: number;
  model: string;
  generated_at: string;
  segments: TranscriptSegment[];
  text: string;
  word_count: number;
}

export const TERMINAL_STATUSES: JobStatus[] = ["completed", "failed", "cancelled"];
