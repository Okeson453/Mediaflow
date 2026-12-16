"""Optional CPU transcription for factual, segment-scoped metadata."""
import json
from pathlib import Path
from typing import Iterable


def transcribe_source(source: str | Path, output_json: str | Path, model_name: str = "base",
                      device: str = "cpu", compute_type: str = "int8", download_root: str | Path | None = None) -> list[dict]:
    """Transcribe one source once and cache timestamped words/segments on disk.

    faster-whisper is deliberately imported lazily so deployments that do not enable
    transcript-aware metadata can still start without loading a speech model.
    """
    source = Path(source)
    output_json = Path(output_json)
    if output_json.exists():
        try:
            cached = json.loads(output_json.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("segments"), list):
                return cached["segments"]
            if isinstance(cached, list):
                return cached
        except (OSError, ValueError):
            output_json.unlink(missing_ok=True)

    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "Transcript-aware metadata is enabled but faster-whisper is not installed. "
            "Install backend requirements or set TRANSCRIPTION_ENABLED=false to use cautious metadata."
        ) from exc

    model = WhisperModel(model_name, device=device, compute_type=compute_type, download_root=str(download_root) if download_root else None)
    segments, info = model.transcribe(str(source), vad_filter=True, beam_size=3,
                                      condition_on_previous_text=False)
    rows = []
    for item in segments:
        text = (item.text or "").strip()
        if text:
            rows.append({"start": float(item.start), "end": float(item.end), "text": text})
    output_json.parent.mkdir(parents=True, exist_ok=True)
    temp = output_json.with_suffix(output_json.suffix + ".tmp")
    temp.write_text(json.dumps({"language": getattr(info, "language", None), "segments": rows},
                               ensure_ascii=False), encoding="utf-8")
    temp.replace(output_json)
    return rows


def transcript_for_range(rows: Iterable[dict], start: float, end: float,
                          max_chars: int = 20000) -> str:
    """Return only speech overlapping [start, end], with timestamps for grounding."""
    selected = []
    for row in rows:
        if float(row.get("end", 0)) <= start or float(row.get("start", 0)) >= end:
            continue
        stamp = f"[{max(start, float(row['start'])):.1f}s]"
        selected.append(f"{stamp} {str(row.get('text', '')).strip()}")
    return "\n".join(selected)[:max_chars]
