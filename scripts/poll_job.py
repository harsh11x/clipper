#!/usr/bin/env python3
"""Dev helper: submit a link to a running ClipForge API and print live progress.

Usage: python3 scripts/poll_job.py <video-url> [api-base]
"""
import json
import sys
import time
import urllib.error
import urllib.request

url = sys.argv[1]
base = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000").rstrip("/")
body = json.dumps({"url": url, "rights_confirmed": True}).encode()
req = urllib.request.Request(f"{base}/api/jobs", data=body, headers={"Content-Type": "application/json"}, method="POST")
try:
    job = json.load(urllib.request.urlopen(req, timeout=30))
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read().decode())
    sys.exit(1)
print("job:", job["id"])
last = None
for _ in range(240):
    job = json.load(urllib.request.urlopen(f"{base}/api/jobs/{job['id']}", timeout=30))
    line = " | ".join(
        f"{s['stage']}={s['status']}:{s['progress']:.2f}:{(s['message'] or '')[:70]}" for s in job["stages"]
    )
    if line != last:
        print(f"{job['status']:9s} {job['progress']:6.2f}%  {line}")
        last = line
    if job["status"] in ("completed", "failed", "cancelled"):
        if job.get("error"):
            print("ERROR:", job["error"])
        print("TITLE:", job.get("title"), "|", job.get("width"), "x", job.get("height"), "|", job.get("fps"), "fps |", job.get("duration_sec"), "s")
        for c in job.get("clips") or []:
            extra = f" ERROR: {c['error']}" if c.get("error") else ""
            print(f"CLIP {c['index'] + 1}: {c['status']} | {c['duration_sec']:.1f}s | {c['title']} | music: {c.get('music_title')}{extra}")
        if job["status"] == "completed":
            print(f"RESULTS: {base}/api/jobs/{job['id']}/zip  |  page: http://127.0.0.1:3100/jobs/{job['id']}")
        break
    time.sleep(2)
