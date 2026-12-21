import { handleUpload, type HandleUploadBody } from "@vercel/blob/client";
import { NextResponse } from "next/server";

// Token route for direct browser uploads to Vercel Blob.
// Videos and music never pass through a Vercel Function, so the 4.5 MB request body limit
// does not apply. Only these file types and sizes are allowed.

const VIDEO_EXTS = [".mp4", ".mov", ".mkv", ".webm", ".m4v"];
const AUDIO_EXTS = [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"];
const MAX_VIDEO_BYTES = 2048 * 1024 * 1024; // matches MAX_UPLOAD_MB
const MAX_AUDIO_BYTES = 40 * 1024 * 1024; // matches MAX_TRACK_MB

function kindOf(clientPayload: string | null): "video" | "music" {
  try {
    const parsed = JSON.parse(clientPayload ?? "{}") as { kind?: string };
    return parsed.kind === "music" ? "music" : "video";
  } catch {
    return "video";
  }
}

function hasExt(name: string, exts: string[]): boolean {
  const lower = name.toLowerCase();
  return exts.some((ext) => lower.endsWith(ext));
}

export async function POST(request: Request): Promise<NextResponse> {
  let body: HandleUploadBody;
  try {
    body = (await request.json()) as HandleUploadBody;
  } catch {
    return NextResponse.json({ error: "Invalid request body." }, { status: 400 });
  }
  try {
    const jsonResponse = await handleUpload({
      body,
      request,
      onBeforeGenerateToken: async (pathname, clientPayload) => {
        const kind = kindOf(clientPayload);
        if (kind === "music") {
          if (!hasExt(pathname, AUDIO_EXTS)) {
            throw new Error("Unsupported audio type. Use MP3, WAV, M4A, AAC, OGG or FLAC.");
          }
          return { addRandomSuffix: true, maximumSizeInBytes: MAX_AUDIO_BYTES, allowOverwrite: false };
        }
        if (!hasExt(pathname, VIDEO_EXTS)) {
          throw new Error("Unsupported file type. Upload MP4, MOV, MKV, WebM or M4V.");
        }
        return { addRandomSuffix: true, maximumSizeInBytes: MAX_VIDEO_BYTES, allowOverwrite: false };
      },
      onUploadCompleted: async () => {
        // The browser creates the job (or adds the track) after the upload finishes.
      },
    });
    return NextResponse.json(jsonResponse);
  } catch (error) {
    const message = error instanceof Error ? error.message : "Could not start the upload.";
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
