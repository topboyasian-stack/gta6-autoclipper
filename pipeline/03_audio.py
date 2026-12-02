"""Stage 3: create per-scene narration audio and word-timed captions."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Iterable

from config import NARRATOR_VOICE, WHISPER_MODEL


TTS_MAX_ATTEMPTS = 4
TTS_RETRY_BASE_DELAY_SECONDS = 1.5
# Bump this when narration generation/voice provenance changes. Version 4 records the TTS prosody rate.
AUDIO_PIPELINE_VERSION = 5
TTS_RATE = os.getenv("MYSTERY_TTS_RATE", "-14%").strip() or "-14%"


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def _duration(path: Path) -> float:
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe is required. Install FFmpeg and ensure ffprobe is on PATH.")
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"Could not read audio duration for {path}") from exc


MAX_PLAUSIBLE_SCENE_WPM = 230.0
MIN_SCENE_AUDIO_FLOOR_SECONDS = 0.75
SCENE_AUDIO_DURATION_TOLERANCE_SECONDS = 0.15


def _minimum_scene_audio_seconds(narration_text: str) -> float:
    """Minimum duration that prevents implausibly fast or partial scene recordings."""
    word_count = len(str(narration_text or "").strip().split())
    if word_count <= 0:
        return float("inf")
    expected = word_count * 60.0 / MAX_PLAUSIBLE_SCENE_WPM
    return max(
        MIN_SCENE_AUDIO_FLOOR_SECONDS,
        expected - SCENE_AUDIO_DURATION_TOLERANCE_SECONDS,
    )


def _scene_audio_duration_is_plausible(path: Path, narration_text: str) -> bool:
    try:
        return _duration(path) + 0.01 >= _minimum_scene_audio_seconds(narration_text)
    except (OSError, RuntimeError, ValueError):
        return False


def _has_audio_stream(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 256 or not shutil.which("ffprobe"):
        return False
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
        check=False, capture_output=True, text=True,
    )
    return result.returncode == 0 and "audio" in (result.stdout or "")


def _srt_time(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def _is_retryable_tts_error(exc: Exception) -> bool:
    """Identify transient Edge TTS transport/empty-response failures only."""
    if type(exc).__name__ == "NoAudioReceived":
        return True

    message = str(exc).lower()
    if "no audio was received" in message or "no usable audio was received" in message:
        return True

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
        return True

    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    try:
        return int(status) in {408, 429, 500, 502, 503, 504}
    except (TypeError, ValueError):
        return False


async def _synthesize(text: str, target_mp3: Path, voice: str) -> None:
    """Save one scene atomically, retrying transient empty Edge TTS responses."""
    import edge_tts

    target_mp3.parent.mkdir(parents=True, exist_ok=True)
    pending_mp3 = target_mp3.with_name(f".{target_mp3.stem}.pending{target_mp3.suffix or '.mp3'}")
    pending_mp3.unlink(missing_ok=True)

    try:
        for attempt in range(1, TTS_MAX_ATTEMPTS + 1):
            pending_mp3.unlink(missing_ok=True)
            try:
                communicate = edge_tts.Communicate(
                    text=text, voice=voice, rate=TTS_RATE, pitch="+0Hz"
                )
                await communicate.save(str(pending_mp3))
                if (
                    not pending_mp3.is_file()
                    or pending_mp3.stat().st_size <= 256
                    or not _has_audio_stream(pending_mp3)
                ):
                    raise RuntimeError("No usable audio was received from Edge TTS.")

                # Do not expose a partially written response as a completed scene.
                pending_mp3.replace(target_mp3)
                return
            except Exception as exc:
                pending_mp3.unlink(missing_ok=True)
                if attempt >= TTS_MAX_ATTEMPTS or not _is_retryable_tts_error(exc):
                    raise

                delay = TTS_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1))
                print(
                    f"Edge TTS returned a transient response for voice {voice} "
                    f"(attempt {attempt}/{TTS_MAX_ATTEMPTS}: {type(exc).__name__}: {exc}); "
                    f"retrying in {delay:.1f}s.",
                    flush=True,
                )
                await asyncio.sleep(delay)
    finally:
        pending_mp3.unlink(missing_ok=True)


def _save_narration_manifest(
    manifest_path: Path,
    voice: str,
    scene_pause_seconds: float,
    scenes: list[dict],
) -> None:
    """Atomically checkpoint completed scene audio so an interrupted run can resume."""
    payload = {
        "voice": voice,
        "voice_provider": "Edge TTS",
        "audio_pipeline_version": AUDIO_PIPELINE_VERSION,
        "tts_rate": TTS_RATE,
        "scene_pause_seconds": scene_pause_seconds,
        "scenes": scenes,
    }
    temporary_path = manifest_path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(manifest_path)


def _run_async_safely(coroutine) -> None:
    """Run Edge TTS from CLI or a notebook that already owns an asyncio loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coroutine)
        return

    outcome: dict[str, BaseException] = {}
    def worker():
        try:
            asyncio.run(coroutine)
        except BaseException as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]


def _word_cues(model, audio_path: Path, offset: float) -> tuple[list[dict], float]:
    segments, info = model.transcribe(
        str(audio_path),
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    cues: list[dict] = []
    for segment in segments:
        words = getattr(segment, "words", None) or []
        for word in words:
            token = (getattr(word, "word", "") or "").strip()
            start = getattr(word, "start", None)
            end = getattr(word, "end", None)
            if token and start is not None and end is not None and float(end) > float(start):
                cues.append({"start": offset + float(start), "end": offset + float(end), "text": token})
    return cues, _duration(audio_path)


def _group_cues(cues: list[dict], max_words: int = 5) -> list[dict]:
    """Group Whisper word timestamps into readable captions without losing timing."""
    grouped: list[dict] = []
    current: list[dict] = []
    for cue in cues:
        current.append(cue)
        text = cue["text"]
        punctuated = bool(re.search(r"[.!?,;:]$", text))
        if len(current) >= max_words or punctuated:
            grouped.append({
                "start": current[0]["start"],
                "end": current[-1]["end"],
                "text": " ".join(item["text"] for item in current).strip(),
            })
            current = []
    if current:
        grouped.append({
            "start": current[0]["start"],
            "end": current[-1]["end"],
            "text": " ".join(item["text"] for item in current).strip(),
        })
    return grouped


def _write_srt(cues: list[dict], target: Path) -> None:
    lines: list[str] = []
    for index, cue in enumerate(cues, start=1):
        start = _srt_time(cue["start"])
        end = _srt_time(max(cue["start"] + 0.05, cue["end"]))
        lines.extend([str(index), f"{start} --> {end}", cue["text"], ""])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")



def _load_whisper_model(model_class, model_name: str, device: str, compute_type: str):
    """Load Whisper on the requested device; retry CPU/int8 if CUDA initialization fails."""
    try:
        return model_class(model_name, device=device, compute_type=compute_type), device, compute_type
    except Exception as exc:
        if device != "cuda":
            raise
        print(
            f"Whisper CUDA initialization failed ({type(exc).__name__}: {exc}); "
            "retrying on CPU (int8).",
            flush=True,
        )
        fallback_compute_type = "int8"
        return model_class(model_name, device="cpu", compute_type=fallback_compute_type), "cpu", fallback_compute_type

def generate_audio_and_subtitles(
    output_dir: Path,
    voice: str | None = None,
    whisper_model_name: str = WHISPER_MODEL,
    make_subtitles: bool = True,
    whisper_device: str | None = None,
    force_regenerate: bool = False,
    scene_pause_seconds: float = 0.18,
) -> dict:
    """Synthesize each scene; use Faster-Whisper timestamps for the combined SRT."""
    import json

    out = Path(output_dir)
    episode_path = out / "episode.json"
    if not episode_path.is_file():
        raise FileNotFoundError(f"Run stage 1 first: {episode_path} is missing.")
    episode = json.loads(episode_path.read_text(encoding="utf-8"))
    audio_dir = out / "audio"
    captions_dir = out / "captions"
    audio_dir.mkdir(parents=True, exist_ok=True)
    captions_dir.mkdir(parents=True, exist_ok=True)
    selected_voice = voice or NARRATOR_VOICE
    scene_pause_seconds = max(0.0, min(0.5, float(scene_pause_seconds)))
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("FFmpeg and ffprobe are required to export WAV audio and validate durations.")

    manifest_path = audio_dir / "narration_manifest.json"
    previous_by_scene: dict[int, dict] = {}
    if manifest_path.is_file():
        try:
            previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            previous_by_scene = {
                int(item.get("scene_number")): item
                for item in (previous_manifest.get("scenes") or [])
                if isinstance(item, dict) and item.get("scene_number") is not None
            }
        except Exception:
            previous_by_scene = {}

    total_scenes = len(episode["scenes"])
    reused_audio_scenes: list[str] = []
    regenerated_audio_scenes: list[str] = []
    manifest = []
    # Trim only true trailing silence. A quiet final syllable must not be discarded.
    silence_trim_filter = (
        "silenceremove=start_periods=1:start_duration=0.08:start_threshold=-48dB,"
        "areverse,"
        "silenceremove=start_periods=1:start_duration=0.10:start_threshold=-55dB,"
        "areverse"
    )

    for scene_index, scene in enumerate(episode["scenes"], start=1):
        narration_text = (scene.get("narration") or "").strip()
        if not narration_text:
            raise ValueError(f"Scene {scene.get('scene_number')} has no narration.")
        scene_number = int(scene["scene_number"])
        scene_id = f"scene_{scene_number:03d}"
        mp3_path = audio_dir / f"{scene_id}.mp3"
        wav_path = audio_dir / f"{scene_id}.wav"
        text_hash = hashlib.sha256(narration_text.encode("utf-8")).hexdigest()
        previous = previous_by_scene.get(scene_number, {})
        cache_mp3_is_current = (
            previous.get("narration_text_sha256") == text_hash
            and previous.get("voice") == selected_voice
            and previous.get("tts_rate") == TTS_RATE
            and _has_audio_stream(mp3_path)
        )
        cache_is_current = (
            cache_mp3_is_current
            and previous.get("audio_pipeline_version") == AUDIO_PIPELINE_VERSION
            and previous.get("tail_silence_trimmed") is True
            and _has_audio_stream(wav_path)
            and _scene_audio_duration_is_plausible(wav_path, narration_text)
        )

        print(f"Narration audio {scene_index}/{total_scenes}: {scene_id}", flush=True)

        def rebuild_wav_from_mp3() -> float:
            """Recreate the prepared WAV with the current conservative tail filter."""
            wav_path.unlink(missing_ok=True)
            _run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(mp3_path), "-af", silence_trim_filter,
                "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
                str(wav_path),
            ])
            if not _has_audio_stream(wav_path):
                raise RuntimeError(f"Could not rebuild a valid narration WAV for {scene_id}.")
            return _duration(wav_path)

        needs_tts = force_regenerate or not cache_mp3_is_current
        if not needs_tts and not cache_is_current:
            # Pipeline v5 can refresh old WAVs directly from matching MP3s. This
            # preserves existing Edge-TTS speech and avoids unnecessary TTS calls.
            print(
                f"Refreshing {scene_id} WAV from its verified cached MP3 using the safer tail filter.",
                flush=True,
            )
            duration = rebuild_wav_from_mp3()
            if duration + 0.01 < _minimum_scene_audio_seconds(narration_text):
                measured_wpm = len(narration_text.split()) * 60.0 / max(duration, 0.01)
                print(
                    f"Cached MP3 for {scene_id} remains faster than the configured pace guard "
                    f"({duration:.2f}s; {measured_wpm:.0f} WPM); a fresh same-voice recording is required.",
                    flush=True,
                )
                needs_tts = True
            else:
                regenerated_audio_scenes.append(scene_id)

        if needs_tts:
            # A successful TTS response can still be abnormally short.
            # Validate the rendered WAV against the line's word count before accepting it.
            minimum_seconds = _minimum_scene_audio_seconds(narration_text)
            for validation_attempt in range(1, 4):
                _run_async_safely(_synthesize(narration_text, mp3_path, selected_voice))
                if not mp3_path.is_file() or mp3_path.stat().st_size <= 256 or not _has_audio_stream(mp3_path):
                    raise RuntimeError(f"Edge TTS did not produce valid narration for {scene_id}.")

                duration = rebuild_wav_from_mp3()
                if duration + 0.01 >= minimum_seconds:
                    break

                mp3_path.unlink(missing_ok=True)
                wav_path.unlink(missing_ok=True)
                if validation_attempt >= 3:
                    measured_wpm = len(narration_text.split()) * 60.0 / max(duration, 0.01)
                    raise RuntimeError(
                        f"Scene {scene_id} narration is faster than the configured scene pace guard: "
                        f"{len(narration_text.split())} words measured {duration:.2f}s "
                        f"({measured_wpm:.0f} WPM); minimum accepted duration is "
                        f"{minimum_seconds:.2f}s at {MAX_PLAUSIBLE_SCENE_WPM:.0f} WPM. "
                        "The audio was not accepted or assembled; duration alone does not establish whether speech was clipped."
                    )
                print(
                    f"Scene {scene_id} audio is too short ({duration:.2f}s for "
                    f"{len(narration_text.split())} words); retrying the same narrator "
                    f"({validation_attempt + 1}/3).",
                    flush=True,
                )
            regenerated_audio_scenes.append(scene_id)
        elif cache_is_current:
            reused_audio_scenes.append(scene_id)

        duration = round(_duration(wav_path), 3)
        manifest.append({
            "scene_number": scene_number,
            "audio_mp3": str(mp3_path),
            "audio_wav": str(wav_path),
            "duration_seconds": duration,
            "voice": selected_voice,
            "narration_text": narration_text,
            "narration_text_sha256": text_hash,
            "audio_pipeline_version": AUDIO_PIPELINE_VERSION,
            "tts_rate": TTS_RATE,
            "tail_silence_trimmed": True,
        })
        # Persist each completed scene so a later TTS failure is resume-safe.
        completed_numbers = {int(entry["scene_number"]) for entry in manifest}
        carried_forward = [
            entry for number, entry in previous_by_scene.items()
            if number not in completed_numbers
        ]
        checkpoint = sorted(
            [*manifest, *carried_forward],
            key=lambda entry: int(entry["scene_number"]),
        )
        _save_narration_manifest(
            manifest_path, selected_voice, scene_pause_seconds, checkpoint
        )

    _save_narration_manifest(
        manifest_path, selected_voice, scene_pause_seconds, manifest
    )

    result = {
        "audio_dir": str(audio_dir),
        "scene_count": len(manifest),
        "voice": selected_voice,
        "tts_rate": TTS_RATE,
        "manifest": str(manifest_path),
        "subtitles": None,
        "reused_audio_scenes": reused_audio_scenes,
        "regenerated_audio_scenes": regenerated_audio_scenes,
        "scene_pause_seconds": scene_pause_seconds,
    }
    if not make_subtitles:
        return result
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("faster-whisper is required for word-timed captions. Install project requirements.") from exc

    device = (whisper_device or os.getenv("MYSTERY_WHISPER_DEVICE", "cpu")).strip().lower()
    if device not in {"cpu", "cuda"}:
        raise ValueError("whisper_device must be 'cpu' or 'cuda'.")
    default_compute_type = "float16" if device == "cuda" else "int8"
    compute_type = os.getenv("MYSTERY_WHISPER_COMPUTE_TYPE", default_compute_type).strip().lower()
    allowed_compute_types = {"cuda": {"float16", "int8_float16"}, "cpu": {"int8", "float32"}}
    if compute_type not in allowed_compute_types[device]:
        compute_type = default_compute_type
    print(f"Whisper: loading {whisper_model_name} on {device} ({compute_type}); first use may download the model.", flush=True)
    model, device, compute_type = _load_whisper_model(WhisperModel, whisper_model_name, device, compute_type)
    all_words: list[dict] = []
    offset = 0.0
    for index, item in enumerate(manifest, start=1):
        print(f"Whisper captions {index}/{len(manifest)}: scene_{int(item['scene_number']):03d}", flush=True)
        words, actual_duration = _word_cues(model, Path(item["audio_wav"]), offset)
        all_words.extend(words)
        if index < len(manifest):
            offset += actual_duration + scene_pause_seconds
        else:
            offset += actual_duration
    if not all_words:
        raise RuntimeError("Whisper returned no word timestamps; subtitles were not written.")
    grouped = _group_cues(all_words)
    srt_path = captions_dir / "subtitles.srt"
    _write_srt(grouped, srt_path)
    result["subtitles"] = str(srt_path)
    result["caption_count"] = len(grouped)
    result["subtitle_model"] = whisper_model_name
    result["subtitle_device"] = device
    return result
