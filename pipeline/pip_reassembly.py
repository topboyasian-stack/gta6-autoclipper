"""Non-destructive, caption-free reassembly for existing Pip Flow projects."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

SCENE_RE = re.compile(r"^scene[_ -]?0*(\d+)(?:[_ -].*)?\.(mp4|mov|m4v|mkv)$", re.I)
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus")


class ReassemblyError(RuntimeError):
    pass


def _run(args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace")
    if proc.returncode:
        raise ReassemblyError(f"Command failed: {' '.join(map(str, args))}\n{proc.stdout[-2500:]}")
    return proc.stdout


def _probe(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ReassemblyError(f"Missing or empty media file: {path}")
    data = json.loads(_run(["ffprobe", "-v", "error", "-show_streams",
                            "-show_format", "-of", "json", str(path)]))
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise ReassemblyError(f"No video stream in {path.name}")
    fmt_duration = float((data.get("format") or {}).get("duration") or 0)
    video_duration = float(video.get("duration") or fmt_duration)
    audio_duration = float(audio.get("duration") or fmt_duration) if audio else 0.0
    if video_duration <= 0:
        raise ReassemblyError(f"Could not determine duration for {path.name}")
    return {
        "duration": video_duration,
        "audio_duration": audio_duration,
        "has_audio": audio is not None,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name") if audio else None,
    }


def _audio_duration(path):
    path = Path(path)
    data = json.loads(_run(["ffprobe", "-v", "error", "-show_streams",
                            "-show_format", "-of", "json", str(path)]))
    streams = data.get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise ReassemblyError(f"No audio stream in saved narration: {path}")
    fmt_duration = float((data.get("format") or {}).get("duration") or 0)
    duration = float(audio.get("duration") or fmt_duration)
    if duration <= 0:
        raise ReassemblyError(f"Could not determine narration duration: {path}")
    return duration


def _sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _scene_clips(clips_dir, expected_count):
    clips_dir = Path(clips_dir)
    if not clips_dir.is_dir():
        raise ReassemblyError(f"Flow clips folder not found: {clips_dir}")
    found, duplicates = {}, {}
    for path in clips_dir.rglob("*"):
        if not path.is_file():
            continue
        m = SCENE_RE.fullmatch(path.name)
        if not m:
            continue
        n = int(m.group(1))
        if n in found:
            duplicates.setdefault(n, [str(found[n])]).append(str(path))
        else:
            found[n] = path
    if duplicates:
        raise ReassemblyError("Duplicate scene numbers: " + "; ".join(
            f"{n:02d}: {', '.join(v)}" for n, v in sorted(duplicates.items())))
    if not found:
        raise ReassemblyError(f"No numbered MP4 scene clips found in {clips_dir}")
    count = expected_count or max(found)
    missing = [n for n in range(1, count + 1) if n not in found]
    extra = sorted(n for n in found if n > count)
    if missing or extra:
        bits = []
        if missing:
            bits.append("missing " + ", ".join(f"{n:02d}" for n in missing))
        if extra:
            bits.append("unexpected " + ", ".join(f"{n:02d}" for n in extra))
        raise ReassemblyError(f"Scene inventory mismatch ({'; '.join(bits)}).")
    return [found[n] for n in range(1, count + 1)]


def _native_audio_manifest(project_output):
    manifest_path = Path(project_output) / "audio" / "narration_manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    source = str(manifest.get("source") or "").lower()
    version = str(manifest.get("audio_pipeline_version") or "").lower()
    return "google_flow_native_audio" in source or version.startswith("flow-native")


def _manifest_audio(project_output, n):
    manifest_path = Path(project_output) / "audio" / "narration_manifest.json"
    row = None
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            rows = data.get("scenes") or data.get("segments") or []
            row = next((x for x in rows if isinstance(x, dict)
                        and int(x.get("scene_number", 0) or 0) == n), None)
        except Exception:
            row = None
    candidates = []
    if row:
        for key in ("audio_wav", "audio_path", "file", "source_audio"):
            raw = row.get(key)
            if raw:
                p = Path(str(raw))
                candidates.extend([p, Path(project_output) / p, Path(project_output) / "audio" / p.name])
    audio_dir = Path(project_output) / "audio"
    for stem in (f"scene_{n:02d}", f"scene_{n:03d}", f"narration_{n:02d}", f"narration_{n:03d}"):
        candidates.extend(audio_dir / (stem + ext) for ext in AUDIO_EXTS)
    seen = set()
    for p in candidates:
        if str(p) in seen:
            continue
        seen.add(str(p))
        if p.is_file() and p.stat().st_size:
            try:
                if _audio_duration(p) > 0:
                    return p
            except Exception:
                pass
    return None


def reassemble_existing_project(project_id, project_output_dir, *,
                                expected_scene_count=None, width=1080, height=1920,
                                fps=30, allow_silent_scenes=False):
    """Rebuild existing scene clips into a fresh vertical MP4 with captions disabled."""
    project_id = str(project_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,160}", project_id):
        raise ReassemblyError("Enter the exact Project ID.")
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise ReassemblyError("FFmpeg and ffprobe are required.")

    output = Path(project_output_dir)
    expected = expected_scene_count
    plan = output / "episode.json"
    if expected is None and plan.is_file():
        try:
            saved = json.loads(plan.read_text(encoding="utf-8"))
            scenes = saved.get("scenes") if isinstance(saved, dict) else None
            expected = len(scenes) if isinstance(scenes, list) and scenes else None
            expected = expected or (saved.get("scene_count") if isinstance(saved, dict) else None)
        except Exception:
            expected = None

    clips = _scene_clips(output / "flow_clips", int(expected) if expected else None)
    inventory, before, silent = [], {}, []
    for n, clip in enumerate(clips, 1):
        meta = _probe(clip)
        external = _manifest_audio(output, n)
        prefer_saved_narration = external is not None and not _native_audio_manifest(output)
        if prefer_saved_narration:
            audio_source = "saved_narration"
        elif meta["has_audio"]:
            audio_source = "embedded"
        elif external:
            audio_source = "saved_narration"
        else:
            audio_source = "none"
        if audio_source == "none":
            silent.append(f"scene_{n:02d}")
        before[str(clip)] = _sha256(clip)
        inventory.append({"scene": n, "clip": str(clip), **meta,
                          "audio_source": audio_source,
                          "external_audio": str(external) if external else None})

    if silent and not allow_silent_scenes:
        raise ReassemblyError("No embedded or saved narration audio for: " + ", ".join(silent) +
                              ". No video was created. Only allow silent scenes when intentional.")

    runs = output / "assembled" / "reassembly_runs"
    runs.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = runs / f"reassembly_{stamp}"
    suffix = 1
    while run_dir.exists():
        run_dir = runs / f"reassembly_{stamp}_{suffix:02d}"
        suffix += 1
    run_dir.mkdir()

    normalized, total = [], 0.0
    try:
        with tempfile.TemporaryDirectory(prefix="work_", dir=str(run_dir)) as tmp:
            tmp = Path(tmp)
            for row in inventory:
                n, src = row["scene"], Path(row["clip"])
                video_dur, embedded_dur = row["duration"], row["audio_duration"]
                external = Path(row["external_audio"]) if row["external_audio"] else None
                chosen_audio_dur = embedded_dur if row["audio_source"] == "embedded" else (
                    _audio_duration(external) if external else 0.0)
                duration = max(video_dur, chosen_audio_dur)
                pad = max(0.0, duration - video_dur)
                vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                      f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p")
                if pad > 0.03:
                    vf += f",tpad=stop_mode=clone:stop_duration={pad:.3f}"
                af = ("aresample=48000:async=1:first_pts=0,"
                      f"apad=whole_dur={duration:.3f},atrim=duration={duration:.3f},"
                      "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo")
                out = tmp / f"scene_{n:03d}.mp4"
                cmd = ["ffmpeg", "-y", "-i", str(src)]
                if row["audio_source"] == "saved_narration":
                    cmd += ["-i", str(external)]
                    audio_map = "1:a:0"
                elif row["audio_source"] == "embedded":
                    audio_map = "0:a:0"
                else:
                    cmd += ["-f", "lavfi", "-t", f"{duration:.3f}", "-i",
                            "anullsrc=channel_layout=stereo:sample_rate=48000"]
                    audio_map = "1:a:0"
                cmd += ["-map", "0:v:0", "-map", audio_map, "-vf", vf, "-af", af,
                        "-t", f"{duration:.3f}", "-c:v", "libx264", "-crf", "18",
                        "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-b:a", "192k", "-ar", "48000", "-ac", "2",
                        "-movflags", "+faststart", str(out)]
                _run(cmd)
                normalized.append(out)
                total += duration

            concat = tmp / "concat.txt"
            concat.write_text("".join(
                "file '" + str(p.resolve()).replace("\\", "/").replace("'", "'\\''") + "'\n"
                for p in normalized), encoding="utf-8")
            final_path = run_dir / "final_reassembled_no_captions.mp4"
            _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat),
                  "-c", "copy", "-movflags", "+faststart", str(final_path)])

        final_meta = _probe(final_path)
        after = {str(Path(k)): _sha256(Path(k)) for k in before}
        unchanged = before == after
        if not unchanged:
            raise ReassemblyError("Source clip hash changed during reassembly; review output before use.")
        report = {
            "project_id": project_id,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "workflow": "reassemble_existing",
            "captions": "off",
            "output": str(final_path),
            "report_path": str(run_dir / "reassembly_report.json"),
            "scene_count": len(inventory),
            "resolution": f"{width}x{height}",
            "fps": fps,
            "duration_seconds": final_meta["duration"],
            "audio_stream_present": final_meta["has_audio"],
            "silent_scenes": silent,
            "source_files_modified": not unchanged,
            "source_inventory": inventory,
            "source_sha256_before": before,
            "source_sha256_after": after,
        }
        Path(report["report_path"]).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                               encoding="utf-8")
        return report
    except Exception:
        # Any partial output remains isolated in this new run folder. Original clips are read-only.
        raise
