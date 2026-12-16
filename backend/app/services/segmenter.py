import hashlib, json, math, shutil, subprocess
from pathlib import Path
from ..config import get_settings

def _number_or_none(value):
    try:
        return float(value) if value not in (None, "", "N/A") else None
    except (TypeError, ValueError):
        return None

def probe(path):
    r=subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)],
                     check=True,capture_output=True,text=True,timeout=45)
    d=json.loads(r.stdout)
    v=next((x for x in d.get("streams",[]) if x.get("codec_type")=="video"),{})
    a=next((x for x in d.get("streams",[]) if x.get("codec_type")=="audio"),{})
    if not v: raise RuntimeError(f"No video stream found in {path}")
    return {"duration":_number_or_none(d["format"].get("duration")) or 0.0,
            "video_duration":_number_or_none(v.get("duration")),
            "audio_duration":_number_or_none(a.get("duration")) if a else None,
            "width":v.get("width"),"height":v.get("height"),
            "codec":v.get("codec_name"),"audio_codec":a.get("codec_name"),
            "frame_rate":v.get("avg_frame_rate"),"size":Path(path).stat().st_size}

def _keyframe_near(path, timestamp, tolerance=0.05):
    if timestamp <= tolerance:
        return True
    start = max(0.0, timestamp - 1.0)
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
           "-show_frames", "-show_entries", "frame=best_effort_timestamp_time",
           "-of", "csv=p=0", "-read_intervals", f"{start:.3f}%+2", str(path)]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=90)
        times = [float(line.strip().split(",")[0]) for line in result.stdout.splitlines()
                 if line.strip() and line.strip() not in {"N/A"}]
        return any(abs(value - timestamp) <= tolerance for value in times)
    except (subprocess.SubprocessError, ValueError):
        return False


def _render_segment(source, out, start, end, original, threads):
    """Use stream copy only when both boundaries are keyframe aligned and verifiable."""
    source_codec = original.get("codec")
    audio_codec = original.get("audio_codec")
    copy_compatible = source_codec in {"h264", "hevc"} and audio_codec in {None, "aac"}
    aligned = copy_compatible and _keyframe_near(source, start) and (end >= original["duration"] - 0.25 or _keyframe_near(source, end))
    if aligned:
        copy_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.6f}",
                    "-i", str(source), "-t", f"{end-start:.6f}", "-map", "0:v:0", "-map", "0:a?",
                    "-sn", "-dn", "-c", "copy", "-avoid_negative_ts", "make_zero",
                    "-movflags", "+faststart", str(out)]
        try:
            subprocess.run(copy_cmd, check=True, capture_output=True, timeout=max(900, int((end-start)*2)))
            copied = probe(out)
            audio_ok = (not original.get("audio_codec") or copied.get("audio_codec") == original.get("audio_codec"))
            if (abs((copied["video_duration"] or copied["duration"]) - (end-start)) <= 0.1 and
                copied["width"] == original["width"] and copied["height"] == original["height"] and
                copied["codec"] == source_codec and audio_ok):
                return copied, "stream_copy"
        except (subprocess.SubprocessError, RuntimeError, KeyError, ValueError):
            pass
        Path(out).unlink(missing_ok=True)

    vcodec = "libx265" if source_codec in {"hevc", "h265"} else "libx264"
    transcode_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.6f}",
                     "-i", str(source), "-t", f"{end-start:.6f}", "-map", "0:v:0", "-map", "0:a?",
                     "-sn", "-dn", "-c:v", vcodec, "-preset", "veryfast", "-crf", "20",
                     "-fps_mode", "passthrough", "-c:a", "aac", "-b:a", "192k",
                     "-avoid_negative_ts", "make_zero", "-movflags", "+faststart",
                     "-threads", str(threads), str(out)]
    subprocess.run(transcode_cmd, check=True, capture_output=True, timeout=max(1800, int((end-start)*4)))
    return probe(out), "transcode"

def checksum(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def plan_segments(duration, target_minutes=20, min_minutes=20, max_minutes=25):
    if duration <= 0: raise ValueError("Video duration must be positive")
    target=target_minutes*60; minimum=min_minutes*60; maximum=max_minutes*60
    if not (minimum <= target <= maximum): raise ValueError("Target duration must be between configured bounds")
    if duration <= maximum: return [(0.0,float(duration))]
    full=int(duration//target); remainder=duration-full*target
    lengths=[target]*full
    if remainder >= minimum:
        lengths.append(remainder)
    elif remainder > 0 and lengths and lengths[-1]+remainder <= maximum:
        lengths[-1]+=remainder
    elif remainder > 0:
        # If the source is too short to make `count` minimum-length clips,
        # retain normal target-sized clips and allow only the final remainder
        # to be short. Otherwise rebalance evenly inside the 20–25 minute band.
        count=math.ceil(duration/maximum)
        if duration < count * minimum:
            prefix_count = max(1, count - 1)
            prefix_duration = prefix_count * target
            final_remainder = duration - prefix_duration
            if 0 < final_remainder <= maximum:
                lengths = [target] * prefix_count + [final_remainder]
            else:
                lengths=[duration/count]*count
        else:
            lengths=[duration/count]*count
    if any(x > maximum+0.05 for x in lengths):
        count=math.ceil(duration/maximum)
        lengths=[duration/count]*count
    out=[]; cursor=0.0
    for length in lengths:
        out.append((cursor,cursor+length)); cursor+=length
    out[-1]=(out[-1][0],float(duration))
    if any((end-start)>maximum+0.05 for start,end in out):
        raise RuntimeError("Segment planner exceeded maximum segment duration")
    return out

def plan_segments_by_count(duration, parts):
    """Split the complete source timeline into the requested number of balanced parts."""
    if duration <= 0:
        raise ValueError("Video duration must be positive")
    count = int(parts)
    if count < 1 or count > 50:
        raise ValueError("Part count must be between 1 and 50")
    if count > duration:
        raise ValueError("Part count cannot exceed the source duration in seconds")
    return [(duration * index / count, duration * (index + 1) / count) for index in range(count)]

def ensure_disk_space(path, required_bytes):
    s=get_settings()
    usage=shutil.disk_usage(Path(path))
    minimum=int(s.min_free_disk_gb*1024**3)
    if usage.free < required_bytes+minimum:
        raise RuntimeError(f"Insufficient temporary disk space: {usage.free} bytes free; need {required_bytes+minimum}")

def create_thumbnail(video_path, thumbnail_path):
    """Choose a representative frame, crop/pad to 16:9, and enforce a 2 MiB cap."""
    thumbnail_path = Path(thumbnail_path)
    thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
    info = probe(video_path)
    duration = max(0.0, float(info.get("duration") or 0.0))
    seek = max(0.0, duration * 0.25)
    base_filter = "thumbnail=100,scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black"
    for quality in (3, 5, 7, 9, 11):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{seek:.3f}", "-i", str(video_path),
            "-vf", base_filter, "-frames:v", "1", "-q:v", str(quality), str(thumbnail_path)],
            check=True, capture_output=True, timeout=90)
        if thumbnail_path.is_file() and 0 < thumbnail_path.stat().st_size <= 2 * 1024 * 1024:
            return str(thumbnail_path)
    if not thumbnail_path.is_file() or thumbnail_path.stat().st_size == 0:
        raise RuntimeError(f"Thumbnail generation failed for {Path(video_path).name}")
    raise RuntimeError(f"Thumbnail exceeds the 2 MiB YouTube limit after re-encoding: {thumbnail_path.stat().st_size} bytes")

def extract_preview_frames(video_path, count=3):
    """Capture small representative JPEG frames for visual metadata grounding.

    Images are returned in memory; they are not added to the Drive archive.
    The caller sends them to the configured vision-capable DeepSeek model.
    """
    info = probe(video_path)
    duration = info["duration"]
    if duration <= 0:
        return []
    fractions = [0.15, 0.5, 0.85][:max(1, min(int(count), 3))]
    images = []
    for fraction in fractions:
        timestamp = max(0.0, min(duration - 0.05, duration * fraction))
        frame = b""
        for width, quality in ((320, 10), (256, 11), (192, 12)):
            command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{timestamp:.3f}",
                "-i", str(video_path), "-frames:v", "1", "-vf",
                f"scale='if(gt(iw,{width}),{width},iw)':-2", "-q:v", str(quality),
                "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
            try:
                result = subprocess.run(command, check=True, capture_output=True, timeout=90)
                frame = result.stdout
            except subprocess.SubprocessError:
                frame = b""
                continue
            # DeepSeek's image URL data-URL limit is 8192 characters.
            if frame and len(frame) * 4 // 3 + 64 <= 8192:
                break
        if frame and len(frame) * 4 // 3 + 64 <= 8192:
            images.append(frame)
    return images

def split_video(source, job_dir, target_minutes=20):
    s=get_settings()
    source=Path(source); folder=Path(job_dir)/"segments";folder.mkdir(parents=True,exist_ok=True)
    original=probe(source)
    if not original["duration"]: raise RuntimeError("Original video has no valid duration")
    ensure_disk_space(folder,original["size"]*2)
    plan=plan_segments(original["duration"],target_minutes,s.clip_min_minutes,s.clip_max_minutes)
    # Prefer bitstream copy only when both boundaries are keyframe aligned; otherwise transcode.
    outputs=[]
    for index,(start,end) in enumerate(plan,1):
        name=f"{source.stem}_part_{index:03d}.mp4"
        out=folder/name
        info, method = _render_segment(source, out, start, end, original, s.ffmpeg_threads)
        expected=end-start
        # Allow small container/timestamp rounding tolerance, never silently accept truncated files.
        if abs(info["duration"]-expected)>0.15:
            raise RuntimeError(f"Segment {index:03d} duration mismatch: expected {expected:.2f}s, got {info['duration']:.2f}s")
        if original.get("audio_codec") and not info.get("audio_codec"):
            raise RuntimeError(f"Segment {index:03d} is missing its audio stream")
        if info.get("audio_duration") and abs(info["audio_duration"] - (info["video_duration"] or info["duration"])) > 0.15:
            raise RuntimeError(f"Segment {index:03d} audio/video duration mismatch")
        if info["width"]!=original["width"] or info["height"]!=original["height"]:
            raise RuntimeError(f"Segment {index:03d} resolution changed")
        if info["codec"] not in {"h264","hevc"}:
            raise RuntimeError(f"Segment {index:03d} has unsupported output codec {info['codec']}")
        thumb=folder/f"{source.stem}_part_{index:03d}.jpg"
        create_thumbnail(out, thumb)
        outputs.append({"segment_number":index,"total_segments":len(plan),"start_seconds":start,
          "end_seconds":end,"duration":info["duration"],"video_duration":info["video_duration"],"file_path":str(out),"file_size":out.stat().st_size,
          "width":info["width"],"height":info["height"],"codec":info["codec"],
          "checksum":checksum(out),"thumbnail_path":str(thumb),"processing_method":method})
    # Verify timeline is contiguous and all expected segments are playable before returning success.
    cursor=0.0
    for item in outputs:
        if abs(item["start_seconds"]-cursor)>0.001:
            raise RuntimeError("Segment plan contains a gap or overlap")
        cursor=item["end_seconds"]
    if abs(cursor-original["duration"])>0.001:
        raise RuntimeError("Segment plan does not cover the full source duration")
    source_video_duration = original.get("video_duration") or original["duration"]
    generated_video_duration = sum(item.get("video_duration") or item["duration"] for item in outputs)
    if abs(generated_video_duration - source_video_duration) > 0.5:
        raise RuntimeError("Generated segment video durations do not preserve the complete source timeline")
    return outputs

def segment_one(source, job_dir, segment_number, start, end, expected_checksum=None):
    """Create or resume one deterministic segment; output is independently playable MP4."""
    s=get_settings(); source=Path(source); folder=Path(job_dir)/"segments"; folder.mkdir(parents=True,exist_ok=True)
    original=probe(source)
    name=f"{source.stem}_part_{segment_number:03d}.mp4"; out=folder/name
    thumb=folder/f"{source.stem}_part_{segment_number:03d}.jpg"
    if out.exists():
        try:
            info=probe(out)
            digest=checksum(out)
            reusable = (abs((info["video_duration"] or info["duration"])-(end-start))<=0.15 and
                (info["width"],info["height"])==(original["width"],original["height"]) and
                info["codec"] in {"h264", "hevc"} and
                (not original.get("audio_codec") or bool(info.get("audio_codec"))) and
                (not info.get("audio_duration") or abs(info["audio_duration"] - (info["video_duration"] or info["duration"])) <= 0.15) and
                (not expected_checksum or digest == expected_checksum))
            if reusable:
                if not thumb.exists() or thumb.stat().st_size == 0:
                    create_thumbnail(out, thumb)
                return {"file_path":str(out),"file_size":out.stat().st_size,"duration":info["duration"],"video_duration":info["video_duration"],
                        "width":info["width"],"height":info["height"],"codec":info["codec"],
                        "checksum":digest,"thumbnail_path":str(thumb),"processing_method":"reused"}
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
    ensure_disk_space(folder,original["size"]*2)
    info, method = _render_segment(source, out, start, end, original, s.ffmpeg_threads)
    if abs((info["video_duration"] or info["duration"])-(end-start))>0.15: raise RuntimeError(f"Segment {segment_number} duration mismatch")
    if (info["width"],info["height"])!=(original["width"],original["height"]): raise RuntimeError("Segment resolution changed")
    if info["codec"] not in {"h264", "hevc"}: raise RuntimeError("Segment codec is not a supported MP4 video codec")
    if original.get("audio_codec") and not info.get("audio_codec"): raise RuntimeError("Segment audio stream is missing")
    if info.get("audio_duration") and abs(info["audio_duration"] - (info["video_duration"] or info["duration"])) > 0.15:
        raise RuntimeError("Segment audio/video duration mismatch")
    create_thumbnail(out, thumb)
    return {"file_path":str(out),"file_size":out.stat().st_size,"duration":info["duration"],"video_duration":info["video_duration"],
            "width":info["width"],"height":info["height"],"codec":info["codec"],
            "checksum":checksum(out),"thumbnail_path":str(thumb),"processing_method":method}
