import pytest

from app.core.security import (
    InvalidInputError,
    safe_filename,
    sanitize_url,
    upload_extension,
)
from app.pipeline.ingest.ytdlp import classify_error


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "https://www.youtube.com/watch?v=jNQXAC9IVRw"),
        ("youtube.com/watch?v=abc123", "https://youtube.com/watch?v=abc123"),
        ("  https://youtu.be/abc123  ", "https://youtu.be/abc123"),
        ("https://vm.tiktok.com/ZMabc123/", "https://vm.tiktok.com/ZMabc123/"),
        ("https://WWW.Instagram.com/reel/abc/#frag", "https://www.instagram.com/reel/abc/"),
        ("https://cdn.example.com/videos/talk.MP4?token=1", "https://cdn.example.com/videos/talk.MP4?token=1"),
    ],
)
def test_sanitize_url_accepts_valid_links(raw, expected):
    assert sanitize_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "ftp://youtube.com/watch?v=abc",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://user:pass@youtube.com/watch?v=abc",
        "https://youtube.com:8080/watch?v=abc",
        "http://localhost/video.mp4",
        "http://127.0.0.1/video.mp4",
        "http://[::1]/video.mp4",
        "http://169.254.169.254/latest/meta-data",
        "http://router/video.mp4",
        "https://intranet.local/video.mp4",
        "https://example.com/page",
        "https://youtube.com/watch?v=abc def",
        "https://youtube.com/watch?v=abc\nX-Injected: 1",
        "https://evil-youtube.com/watch?v=abc",
        "https://youtube.com.evil.com/watch?v=abc",
        "https://" + "a" * 3000 + ".com/x.mp4",
    ],
)
def test_sanitize_url_rejects_bad_links(raw):
    with pytest.raises(InvalidInputError):
        sanitize_url(raw)


def test_safe_filename_strips_paths_and_controls():
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\Users\\me\\my video!.mp4") == "my video_.mp4"
    assert safe_filename("bad\x00name\n.mp4") == "badname.mp4"
    assert safe_filename("") == "video"


def test_upload_extension():
    assert upload_extension("Talk.MP4") == ".mp4"
    assert upload_extension("clip.webm") == ".webm"
    for bad in ("clip.exe", "clip.mp3", "clip", "clip.mp4.sh"):
        with pytest.raises(InvalidInputError):
            upload_extension(bad)


def test_classify_error_messages():
    msg, retryable = classify_error(["ERROR: [youtube] abc: Private video. Sign in if you've been granted access"])
    assert "private" in msg.lower() and retryable is False

    msg, retryable = classify_error(["ERROR: Unable to download webpage: <urlopen error timed out>"])
    assert retryable is True

    msg, retryable = classify_error(["ERROR: [youtube] abc: Video unavailable"])
    assert "not available" in msg.lower() and retryable is False

    msg, retryable = classify_error(["ERROR: Unsupported URL: https://example.com/x"])
    assert "not supported" in msg.lower() and retryable is False
