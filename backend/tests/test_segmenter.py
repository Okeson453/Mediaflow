import pytest
from app.services.segmenter import plan_segments, plan_segments_by_count

@pytest.mark.parametrize("duration", [25*60+1, 26*60, 40*60, 41*60, 51*60, 145*60, 5*60*60+17*60])
def test_segment_plan_covers_source_without_gaps(duration):
    plan = plan_segments(duration, 20, 20, 25)
    assert plan[0][0] == 0
    assert plan[-1][1] == duration
    assert all(abs(plan[i][1] - plan[i+1][0]) < 1e-6 for i in range(len(plan)-1))
    assert all(0 < end-start <= 25*60+0.05 for start,end in plan)


def test_segment_plan_uses_default_target_when_possible():
    plan = plan_segments(145*60, 20, 20, 25)
    assert len(plan) == 7
    assert all(20*60 <= end-start <= 25*60 for start,end in plan)


def test_invalid_duration_rejected():
    with pytest.raises(ValueError):
        plan_segments(0)


def test_exact_part_count_is_balanced_and_covers_source():
    plan = plan_segments_by_count(1000, 4)
    assert len(plan) == 4
    assert plan[0][0] == 0
    assert plan[-1][1] == 1000
    assert all(abs(plan[i][1] - plan[i + 1][0]) < 1e-6 for i in range(3))
    assert all(abs((end - start) - 250) < 1e-6 for start, end in plan)


def test_two_hours_twenty_five_minutes_produces_six_twenty_minute_parts_and_one_twenty_five():
    plan = plan_segments(145 * 60, 20, 20, 25)
    assert len(plan) == 7
    durations = [round(end - start) for start, end in plan]
    assert durations == [20 * 60] * 6 + [25 * 60]


def test_26_minute_source_keeps_a_target_clip_and_short_final_remainder():
    plan = plan_segments(26 * 60, 20, 20, 25)
    durations = [round(end - start) for start, end in plan]
    assert durations == [20 * 60, 6 * 60]


def test_stream_copy_is_used_when_boundaries_are_keyframe_aligned(tmp_path):
    import shutil
    import subprocess
    from app.services.segmenter import probe, _render_segment, extract_preview_frames
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/FFprobe are not installed")
    source = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=8",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=8",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "24",
        "-keyint_min", "24", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(source)
    ], check=True, capture_output=True)
    original = probe(source)
    frames = extract_preview_frames(source)
    assert len(frames) == 3
    assert all(len(frame) * 4 // 3 + 64 <= 8192 for frame in frames)
    output = tmp_path / "part.mp4"
    info, method = _render_segment(source, output, 0, original["duration"], original, 2)
    assert method == "stream_copy"
    assert info["codec"] == "h264"
    assert info["audio_codec"] == "aac"
    assert abs(info["duration"] - original["duration"]) < 0.1

    transcoded = tmp_path / "accurate-cut.mp4"
    precise, precise_method = _render_segment(source, transcoded, 1.3, 6.7, original, 2)
    assert precise_method == "transcode"
    assert abs((precise["video_duration"] or precise["duration"]) - 5.4) < 0.15
    assert precise["audio_codec"] == "aac"
    assert abs(precise["audio_duration"] - precise["video_duration"]) < 0.15


def test_55_minute_source_uses_two_target_parts_and_short_final_remainder():
    plan = plan_segments(55 * 60, 20, 20, 25)
    durations = [round(end - start) for start, end in plan]
    assert durations == [20 * 60, 20 * 60, 15 * 60]


def test_ffmpeg_render_smoke_produces_valid_video(tmp_path):
    import shutil
    import subprocess
    import pytest
    from app.services.segmenter import probe, _render_segment

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/FFprobe are not installed")
    source = tmp_path / "source.mp4"
    output = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=4",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "24",
        "-c:a", "aac", "-shortest", str(source),
    ], check=True, capture_output=True)
    original = probe(source)
    info, method = _render_segment(source, output, 0.0, 2.0, original, 1)
    assert output.is_file() and output.stat().st_size > 0
    assert abs(info["duration"] - 2.0) <= 0.15
    assert info["width"] == 320 and info["height"] == 240
    assert method in {"stream_copy", "transcode"}
