from app.config import Settings
from app.core.storage import is_public_blob_url, job_prefix, job_rel_key, music_key
from app.workers.celery_app import broker_url


def test_public_blob_url_accepts_real_delivery_urls():
    assert is_public_blob_url("https://abc123.public.blob.vercel-storage.com/videos/clip.mp4")
    assert is_public_blob_url("https://store-1.public.blob.vercel-storage.com/jobs/abc/source.MP4?x=1")


def test_public_blob_url_rejects_other_hosts_and_tricks():
    for bad in [
        "",
        "http://abc123.public.blob.vercel-storage.com/clip.mp4",  # not https
        "https://evil.example.com/clip.mp4",
        "https://abc123.public.blob.vercel-storage.com.evil.com/clip.mp4",
        "https://abc123.private.blob.vercel-storage.com/clip.mp4",  # not public store
        "https://abc123.public.blob.vercel-storage.com/../secret",
        "https://user:pass@abc123.public.blob.vercel-storage.com/clip.mp4",
        "https://abc123.public.blob.vercel-storage.com:8443/clip.mp4",
        "https://abc123.public.blob.vercel-storage.com/",
        "ftp://abc123.public.blob.vercel-storage.com/clip.mp4",
        "not a url",
    ]:
        assert not is_public_blob_url(bad), bad


def test_storage_keys_are_stable_and_relative():
    assert job_prefix("job1") == "jobs/job1/"
    assert job_rel_key("job1", "clips/clip-01.mp4") == "jobs/job1/clips/clip-01.mp4"
    assert job_rel_key("job1", "/source.mp4") == "jobs/job1/source.mp4"
    assert music_key("/tmp/xyz.wav") == "music/xyz.wav"


def test_broker_url_adds_tls_check_for_rediss_only():
    assert broker_url("redis://127.0.0.1:6379/0") == "redis://127.0.0.1:6379/0"
    upstash = "rediss://default:pw@eu1-abc.upstash.io:6379"
    assert broker_url(upstash) == upstash + "?ssl_cert_reqs=CERT_REQUIRED"
    already = upstash + "/0?ssl_cert_reqs=CERT_REQUIRED"
    assert broker_url(already) == already


def test_resolved_redis_url_prefers_explicit_setting(monkeypatch):
    monkeypatch.setenv("KV_URL", "rediss://default:from-kv@host:6379")
    assert Settings(redis_url="redis://explicit:6379/0").resolved_redis_url == "redis://explicit:6379/0"
    assert Settings(redis_url="").resolved_redis_url == "rediss://default:from-kv@host:6379"
    monkeypatch.delenv("KV_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_URL", raising=False)
    assert Settings(redis_url="").resolved_redis_url == "redis://127.0.0.1:6379/0"
