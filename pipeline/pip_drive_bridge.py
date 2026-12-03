"""Read-only Flow-clip review packaging for the Pip Colab workflow.

This module never modifies, moves, renames, or deletes source scene clips.
It writes derived review media and reports into a separate output directory.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
SCENE_FILENAME_RE = re.compile(r"^scene[_-](\d{1,3})(?:[\s_-].*)?$", re.IGNORECASE)


@dataclass
class SceneClip:
    scene_number: int
    filename: str
    relative_path: str
    size_bytes: int
    sha256: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool
    status: str
    error: str | None = None


def _run(command: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(path: Path, ffprobe: str = "ffprobe") -> dict:
    """Return basic media metadata without changing the media file."""
    result = _run([
        ffprobe, "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height",
        "-of", "json", str(path),
    ], timeout=60)
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise ValueError("No video stream found")
    duration = (data.get("format") or {}).get("duration")
    duration_value = float(duration) if duration not in (None, "N/A", "") else None
    if duration_value is None or duration_value <= 0:
        raise ValueError("Video duration is missing or invalid")
    return {
        "duration_seconds": duration_value,
        "width": int(video.get("width") or 0) or None,
        "height": int(video.get("height") or 0) or None,
        "video_codec": video.get("codec_name"),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def scene_number_from_filename(filename: str) -> int | None:
    """Accept scene_01.mp4 and scene_01_take2.mp4; ignore unrelated files."""
    path = Path(filename)
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return None
    stem = path.stem
    match = SCENE_FILENAME_RE.fullmatch(stem)
    return int(match.group(1)) if match else None


def scan_scene_clips(
    clips_dir: Path,
    expected_scene_count: int = 12,
    *,
    probe: Callable[[Path], dict] | None = None,
) -> dict:
    """Inventory numbered Flow clips. This function is strictly read-only."""
    clips_dir = Path(clips_dir).expanduser().resolve()
    if not clips_dir.is_dir():
        raise FileNotFoundError(f"Flow clips folder does not exist: {clips_dir}")
    probe_fn = probe or probe_video
    records: list[SceneClip] = []
    for path in sorted(clips_dir.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        number = scene_number_from_filename(path.name)
        if number is None:
            continue
        size = path.stat().st_size
        base = {
            "scene_number": number,
            "filename": path.name,
            "relative_path": path.relative_to(clips_dir).as_posix(),
            "size_bytes": size,
            "sha256": _sha256(path),
        }
        try:
            meta = probe_fn(path)
            if size <= 0:
                raise ValueError("File is empty")
            records.append(SceneClip(**base, **meta, status="valid"))
        except Exception as exc:
            records.append(SceneClip(
                **base,
                duration_seconds=None,
                width=None,
                height=None,
                video_codec=None,
                has_audio=False,
                status="invalid",
                error=f"{type(exc).__name__}: {exc}",
            ))
    records.sort(key=lambda item: (item.scene_number, item.filename.lower()))
    valid_numbers = {r.scene_number for r in records if r.status == "valid"}
    duplicates = sorted(
        number for number in valid_numbers
        if sum(1 for r in records if r.scene_number == number and r.status == "valid") > 1
    )
    expected = max(1, int(expected_scene_count))
    unexpected = sorted(number for number in valid_numbers if number > expected)
    return {
        "clips_dir": str(clips_dir),
        "expected_scene_count": expected,
        "clips": [asdict(record) for record in records],
        "valid_clip_count": sum(r.status == "valid" for r in records),
        "invalid_clip_count": sum(r.status != "valid" for r in records),
        "missing_scenes": [n for n in range(1, expected + 1) if n not in valid_numbers],
        "duplicate_scenes": duplicates,
        "unexpected_scenes": unexpected,
        "status": "READY" if not [n for n in range(1, expected + 1) if n not in valid_numbers] and not duplicates and not unexpected and not any(r.status != "valid" for r in records) else "REVIEW_REQUIRED",
    }


def _make_contact_sheet(inventory: dict, review_dir: Path, ffmpeg: str) -> Path:
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageOps
    except ImportError as exc:
        raise RuntimeError("Pillow is required for the contact sheet; it is normally preinstalled in Colab.") from exc

    valid = [r for r in inventory["clips"] if r["status"] == "valid"]
    if not valid:
        raise RuntimeError("No valid Flow clips were found; no review contact sheet can be created.")

    tile_w, tile_h, label_h = 240, 426, 48
    columns = 4
    rows = (len(valid) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * tile_w, rows * (tile_h + label_h)), (247, 243, 234))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    with tempfile.TemporaryDirectory(prefix="pip_contact_") as temp_name:
        temp_dir = Path(temp_name)
        for index, clip in enumerate(valid):
            source = Path(inventory["clips_dir"]) / clip["relative_path"]
            frame_path = temp_dir / f"frame_{index:03d}.jpg"
            midpoint = max(0.0, float(clip["duration_seconds"] or 0.0) / 2.0)
            try:
                _run([
                    ffmpeg, "-y", "-ss", f"{midpoint:.3f}", "-i", str(source),
                    "-frames:v", "1", "-vf", f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2",
                    "-q:v", "4", str(frame_path),
                ], timeout=90)
                with Image.open(frame_path) as frame:
                    thumb = ImageOps.fit(frame.convert("RGB"), (tile_w, tile_h))
            except Exception:
                thumb = Image.new("RGB", (tile_w, tile_h), (225, 220, 210))
                ImageDraw.Draw(thumb).text((12, tile_h // 2), "Frame unavailable", fill=(70, 70, 70), font=font)

            col, row = index % columns, index // columns
            x, y = col * tile_w, row * (tile_h + label_h)
            sheet.paste(thumb, (x, y))
            label = f"SCENE {clip['scene_number']:02d} | {clip['duration_seconds']:.1f}s"
            draw.rectangle((x, y + tile_h, x + tile_w, y + tile_h + label_h), fill=(238, 231, 217))
            draw.text((x + 10, y + tile_h + 9), label, fill=(40, 38, 34), font=font)
            draw.text((x + 10, y + tile_h + 27), clip["filename"][:34], fill=(75, 70, 62), font=font)

    output = review_dir / "review_contact_sheet.jpg"
    sheet.save(output, quality=88, optimize=True)
    return output


def _transcode_review_clip(clip: dict, clips_root: Path, output: Path, ffmpeg: str) -> None:
    source = clips_root / clip["relative_path"]
    duration = float(clip["duration_seconds"])
    video_filter = "scale=480:854:force_original_aspect_ratio=decrease,pad=480:854:(ow-iw)/2:(oh-ih)/2,fps=15,setsar=1"
    common = [
        ffmpeg, "-y", "-i", str(source),
    ]
    if clip["has_audio"]:
        command = common + [
            "-map", "0:v:0", "-map", "0:a:0", "-vf", video_filter,
            "-af", "aresample=44100:async=1", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "29", "-pix_fmt", "yuv420p", "-r", "15",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "44100",
            "-t", f"{duration:.3f}", "-movflags", "+faststart", str(output),
        ]
    else:
        command = common + [
            "-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=44100:cl=mono",
            "-map", "0:v:0", "-map", "1:a:0", "-vf", video_filter,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "29", "-pix_fmt", "yuv420p", "-r", "15",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "44100",
            "-t", f"{duration:.3f}", "-movflags", "+faststart", str(output),
        ]
    _run(command, timeout=max(180, int(duration * 8)))


def _write_inventory_files(inventory: dict, review_dir: Path) -> tuple[Path, Path]:
    json_path = review_dir / "scene_inventory.json"
    csv_path = review_dir / "scene_inventory.csv"
    json_path.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    rows = inventory["clips"]
    fields = [
        "scene_number", "filename", "relative_path", "status", "duration_seconds",
        "width", "height", "has_audio", "size_bytes", "sha256", "error",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path


def create_review_bundle(
    *,
    project_id: str,
    clips_dir: Path,
    output_root: Path,
    expected_scene_count: int = 12,
    reference_files: Iterable[Path] = (),
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
) -> dict:
    """Create a downloadable review bundle from Flow clips without modifying originals."""
    clips_dir = Path(clips_dir).expanduser().resolve()
    output_root = Path(output_root).expanduser().resolve()
    inventory = scan_scene_clips(
        clips_dir,
        expected_scene_count,
        probe=lambda path: probe_video(path, ffprobe=ffprobe),
    )
    if inventory["valid_clip_count"] <= 0:
        raise RuntimeError(f"No valid numbered Flow clips were found in {clips_dir}.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f_UTC")
    review_dir = output_root / f"review_{stamp}"
    preview_dir = review_dir / "scene_previews"
    reference_dir = review_dir / "references"
    preview_dir.mkdir(parents=True, exist_ok=False)
    reference_dir.mkdir(parents=True, exist_ok=True)

    json_path, csv_path = _write_inventory_files(inventory, review_dir)
    contact_sheet = _make_contact_sheet(inventory, review_dir, ffmpeg)

    preview_paths: list[Path] = []
    for clip in inventory["clips"]:
        if clip["status"] != "valid":
            continue
        safe_stem = re.sub(r"[^a-zA-Z0-9_.-]+", "_", Path(clip["filename"]).stem)
        output = preview_dir / f"scene_{clip['scene_number']:02d}__{safe_stem}_review.mp4"
        _transcode_review_clip(clip, clips_dir, output, ffmpeg)
        preview_paths.append(output)

    reel_path = review_dir / "review_reel.mp4"
    concat_file = review_dir / "review_concat.txt"
    concat_file.write_text("\n".join(f"file '{p.as_posix()}'" for p in preview_paths) + "\n", encoding="utf-8")
    _run([
        ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-c", "copy", "-movflags", "+faststart", str(reel_path),
    ], timeout=300)

    copied_refs: list[str] = []
    for source in reference_files:
        source = Path(source).expanduser()
        if not source.is_file() or source.is_symlink():
            continue
        # Keep reference docs separate from generated media; source files are copied only.
        target_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", source.name)
        target = reference_dir / target_name
        if target.exists():
            target = reference_dir / f"{source.stem}_{len(copied_refs) + 1}{source.suffix}"
        shutil.copy2(source, target)
        copied_refs.append(target.relative_to(review_dir).as_posix())

    report_path = review_dir / "REVIEW_README.txt"
    missing = ", ".join(f"{n:02d}" for n in inventory["missing_scenes"]) or "none"
    duplicate = ", ".join(f"{n:02d}" for n in inventory["duplicate_scenes"]) or "none"
    unexpected = ", ".join(f"{n:02d}" for n in inventory["unexpected_scenes"]) or "none"
    report_path.write_text(
        "PIP FLOW SCENE REVIEW BUNDLE\n"
        f"Project: {project_id}\n"
        f"Inventory status: {inventory['status']}\n"
        f"Valid clips: {inventory['valid_clip_count']} / {inventory['expected_scene_count']} expected\n"
        f"Missing scenes: {missing}\n"
        f"Duplicate scene numbers: {duplicate}\n"
        f"Unexpected scenes above the expected count: {unexpected}\n\n"
        "Upload review_reel.mp4 and review_contact_sheet.jpg to the Pip production conversation.\n"
        "The reel preserves each clip's embedded audio where present; missing audio is represented by silence.\n"
        "Use scene_inventory.json/csv to inspect file names, durations, dimensions and audio presence.\n"
        "Original Flow clips were read only. The preview files are compressed review copies.\n",
        encoding="utf-8",
    )

    bundle_path = review_dir / "Pip_Review_Bundle.zip"
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in [reel_path, contact_sheet, json_path, csv_path, report_path, *preview_paths]:
            archive.write(path, path.relative_to(review_dir).as_posix())
        for path in sorted(reference_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(review_dir).as_posix())

    return {
        "project_id": project_id,
        "status": inventory["status"],
        "valid_clip_count": inventory["valid_clip_count"],
        "expected_scene_count": inventory["expected_scene_count"],
        "missing_scenes": inventory["missing_scenes"],
        "duplicate_scenes": inventory["duplicate_scenes"],
        "unexpected_scenes": inventory["unexpected_scenes"],
        "review_dir": str(review_dir),
        "review_reel": str(reel_path),
        "contact_sheet": str(contact_sheet),
        "inventory_json": str(json_path),
        "inventory_csv": str(csv_path),
        "bundle_zip": str(bundle_path),
        "reference_files_copied": copied_refs,
        "source_files_modified": False,
    }
