import pytest

from app.pipeline.edit.stage import plan_edit
from app.pipeline.highlights.signals import analyze_audio
from app.pipeline.render.renderer import (
    build_crop_plan,
    build_zoom_points,
    edited_duration,
    piecewise_linear_expr,
    simplify_points,
)


def _w(start, end, word, prob=0.95):
    return {"start": start, "end": end, "word": word, "prob": prob}


def test_piecewise_linear_expr_interpolates_and_holds_ends():
    expr = piecewise_linear_expr([(0.0, 0.0), (2.0, 10.0), (4.0, 10.0)], "t")
    assert expr.startswith("if(lt(t,2.000),")
    assert "10.00000" in expr


def test_piecewise_linear_single_and_empty():
    assert piecewise_linear_expr([], "t") == "0"
    assert piecewise_linear_expr([(0.0, 3.5)], "t") == "3.50000"


def test_simplify_points_keeps_endpoints_and_drops_small_changes():
    pts = [(0.0, 0.5), (0.5, 0.5001), (1.0, 0.5002), (1.5, 0.9), (2.0, 0.9)]
    out = simplify_points(pts)
    assert out[0] == (0.0, 0.5)
    assert out[-1] == (2.0, 0.9)
    assert len(out) < len(pts)
    assert (1.5, 0.9) in out


def test_build_zoom_points_adds_ramp_around_cues():
    pts = build_zoom_points([{"start": 5.0, "end": 8.0, "zoom": 1.12}], duration=20.0)
    assert pts[0] == (0.0, 1.0)
    assert any(abs(t - 5.0) < 1e-6 and z == 1.0 for t, z in pts)
    assert any(z == 1.12 for _, z in pts)
    assert pts[-1] == (8.0, 1.0)
    # strictly increasing times
    times = [t for t, _ in pts]
    assert times == sorted(times) and len(set(times)) == len(times)


def test_build_zoom_points_empty_and_tiny_cue_ignored():
    assert build_zoom_points([], 10.0) == [(0.0, 1.0)]
    assert build_zoom_points([{"start": 1.0, "end": 1.1, "zoom": 1.2}], 10.0) == [(0.0, 1.0)]


def test_build_crop_plan_landscape_to_vertical_pans_on_x():
    plan = build_crop_plan(1920, 1080, 1080, 1920, [(0.0, 0.2, 0.5), (4.0, 0.8, 0.5)], 4.0)
    assert plan.axis == "x"
    assert plan.crop_h == 1080
    assert plan.crop_w == 606 or plan.crop_w == 608  # 1080 * 9/16 = 607.5, rounded to even
    assert plan.y_expr == "0"
    assert "if(lt(t," in plan.x_expr
    # Extremes must be clamped to the valid pan range: 0 .. 1920 - crop_w
    assert "1920" not in plan.x_expr


def test_build_crop_plan_same_aspect_is_center():
    plan = build_crop_plan(1920, 1080, 1920, 1080, [(0.0, 0.3, 0.3)], 5.0)
    assert plan.axis == "none"
    assert (plan.x_expr, plan.y_expr) == ("0", "0")


def test_build_crop_plan_vertical_source_to_landscape_pans_on_y():
    plan = build_crop_plan(1080, 1920, 1920, 1080, [(0.0, 0.5, 0.3), (2.0, 0.5, 0.7)], 2.0)
    assert plan.axis == "y"
    assert plan.crop_w == 1080
    assert plan.crop_h in (606, 608)
    assert plan.x_expr == "0"
    assert "if(lt(t," in plan.y_expr


def test_build_crop_plan_no_points_falls_back_to_center():
    plan = build_crop_plan(1920, 1080, 1080, 1920, [], 5.0)
    assert plan.crop_w % 2 == 0 and plan.crop_h % 2 == 0
    assert plan.x_expr  # some constant center crop


def test_edited_duration_falls_back_when_no_keeps():
    assert edited_duration([[0.0, 10.0], [12.0, 15.0]], 20.0) == pytest.approx(13.0)
    assert edited_duration([], 20.0) == pytest.approx(20.0)


def test_plan_edit_cuts_long_pause_and_filler_word():
    words = [
        _w(0.2, 0.5, "So"), _w(0.55, 0.8, "um"), _w(0.85, 1.2, "today"),
        _w(3.5, 4.0, "we"), _w(4.05, 4.6, "start"), _w(4.65, 5.0, "now"),
        _w(5.05, 5.5, "and"), _w(5.55, 6.0, "build"), _w(6.05, 6.6, "something"), _w(6.65, 7.4, "great"),
    ]
    plan = plan_edit(words, clip_duration=8.0)
    keeps = plan["keeps"]
    assert len(keeps) >= 1
    assert plan["edited_duration"] < 8.0
    assert plan["removed_sec"] > 0
    # The removed edit covers the pause between "today" and "we" and the filler "um"
    kept_time = sum(b - a for a, b in keeps)
    assert kept_time == pytest.approx(plan["edited_duration"], abs=0.01)
    # A jump cut should have been planned: a zoom cue + a whoosh at the edited cut point
    assert plan["zoom_cues"], "expected a punch-in zoom on the jump cut"
    assert plan["sfx"] and plan["sfx"][0]["time"] > 0


def test_plan_edit_keeps_clip_when_no_edits_needed():
    words = [_w(0.1, 0.4, "hello"), _w(0.5, 0.9, "world")]
    plan = plan_edit(words, clip_duration=10.0)
    assert len(plan["keeps"]) == 1
    assert plan["keeps"][0][0] == 0.0 and plan["keeps"][0][1] == 10.0
    assert plan["zoom_cues"] == []
    assert plan["edited_duration"] == 10.0


def test_plan_edit_never_removes_too_much():
    # Long silences everywhere: removal would pass the safety limit, so the clip stays whole.
    words = [_w(0.5, 1.0, "one"), _w(5.0, 5.5, "two"), _w(9.0, 9.5, "three")]
    plan = plan_edit(words, clip_duration=10.0)
    assert plan["removed_sec"] <= 10.0 * 0.45
    assert plan["edited_duration"] >= 6.0


def test_analyze_audio_energy_and_laugh_heuristic(tmp_path):
    import wave

    import numpy as np

    sr = 16000
    t = np.arange(sr * 6, dtype=np.float32) / sr
    signal = 0.25 * np.sin(2 * np.pi * 220 * t)  # steady tone for 6 s
    # add broadband laugh-like burst from 2.0 s to 2.6 s
    burst = np.random.default_rng(1).normal(0, 0.25, int(0.6 * sr)).astype(np.float32)
    signal[int(2.0 * sr): int(2.0 * sr) + len(burst)] += burst * np.exp(-np.arange(len(burst)) / (0.25 * sr))
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((np.clip(signal, -1, 1) * 32767).astype(np.int16).tobytes())
    out = analyze_audio(wav, hop=0.5)
    assert out["hop"] == 0.5
    assert len(out["energy"]) == 12
    assert out["duration"] == pytest.approx(6.0, abs=0.05)
    assert max(out["energy"]) <= 1.0 and min(out["energy"]) >= 0.0
    # energy around the burst (bins 4-5) is higher than the quiet tone at the end
    assert out["energy"][4] > out["energy"][10]
    assert isinstance(out["laugh_times"], list)


def test_analyze_audio_bad_file_returns_empty(tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not a wav")
    out = analyze_audio(bad)
    assert out["energy"] == [] and out["duration"] == 0.0
