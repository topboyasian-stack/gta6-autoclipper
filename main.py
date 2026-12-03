"""CLI orchestrator for the modular mystery/sci-fi Shorts workflow.

Typical use:
  python main.py --topic "The signal that arrives one day too early"
  python main.py --stage assets --output output --allow-paid-images --max-images 10
  python main.py --stage assemble --output output
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import DEFAULT_SCENE_COUNT, MAX_SCENES_PER_FLOW_RUN


def _load_numbered_stage(filename: str, module_name: str):
    path = ROOT / "pipeline" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load pipeline stage: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Modular mystery/sci-fi Shorts production")
    parser.add_argument("--topic", help="One-line premise or episode topic")
    parser.add_argument("--topic-instructions", default="", help="Additional script/production constraints kept separate from topic metadata")
    parser.add_argument("--output", type=Path, default=ROOT / "output", help="Episode working folder")
    parser.add_argument("--scene-count", type=int, default=DEFAULT_SCENE_COUNT,
                        help="Scenes for the vertical Short (default 8; each planned around 8 seconds)")
    parser.add_argument(
        "--stage", choices=["prepare", "plan", "assets", "audio", "flow-pack", "assemble"],
        default=None, help="Run one stage or the full prepare workflow",
    )
    parser.add_argument(
        "--allow-paid-images", action="store_true",
        help="Explicitly authorize a bounded Gemini Developer API image-generation batch; may incur separate charges",
    )
    parser.add_argument("--max-images", type=int, default=10,
                        help="Images generated in this one API run (hard cap 10)")
    parser.add_argument("--max-scenes-per-flow-run", type=int, default=MAX_SCENES_PER_FLOW_RUN,
                        help="Scenes listed per Flow batch (default 8; hard cap 12)")
    parser.add_argument("--voice", help="Edge TTS narrator voice ID")
    parser.add_argument("--whisper-model", default=None, help="Faster-Whisper model name (default: base.en)")
    parser.add_argument("--whisper-device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--music", type=Path, help="Optional licensed background music file")
    parser.add_argument("--no-subtitles", action="store_true", help="Create audio only; skip Whisper")
    parser.add_argument("--no-audio", action="store_true", help="Plan and prepare Flow manifests only")
    parser.add_argument("--force-plan", action="store_true", help="Back up and replace an existing episode.json")
    parser.add_argument("--force-audio", action="store_true", help="Regenerate every scene narration recording even when its script cache matches")
    parser.add_argument("--scene-pause-seconds", type=float, default=0.18, help="Controlled silence between narration scenes (default 0.18 seconds)")
    return parser




# A narrowly scoped editorial correction approved for the interrupted EP05 project.
_EP05_SCENE01_PROJECT_ID = (
    "20261203_122916_explainer_2d_EP05_Why_Bridges_Have_Gaps_How_temperature_ch"
)
_EP05_SCENE01_NARRATION = (
    "Have you noticed the metal expansion joints on some bridges?"
)


def _apply_ep05_scene01_narration_revision(output_dir: Path) -> bool:
    """Update only EP05 Scene 01 before the notebook builds narration and Flow prompts."""
    output_dir = output_dir.resolve()
    if output_dir.parent.name != _EP05_SCENE01_PROJECT_ID:
        return False

    episode_path = output_dir / "episode.json"
    if not episode_path.is_file():
        return False

    payload = json.loads(episode_path.read_text(encoding="utf-8"))
    scenes = payload.get("scenes") or []
    if len(scenes) != 12 or not isinstance(scenes[0], dict):
        raise ValueError(
            "EP05 Scene 01 correction requires its existing 12-scene plan. "
            "No scene was changed."
        )
    if int(scenes[0].get("scene_number", 1)) != 1:
        raise ValueError(
            "EP05 plan does not begin with Scene 01. The saved plan was left unchanged."
        )

    changed = False
    old_line = str(scenes[0].get("narration") or "").strip()
    if old_line != _EP05_SCENE01_NARRATION:
        # Back up the complete saved plan once. Only Scene 01 narration changes.
        backup_path = output_dir / "episode.before_scene01_expansion_joints_revision.json"
        if not backup_path.exists():
            shutil.copy2(episode_path, backup_path)
        scenes[0]["narration"] = _EP05_SCENE01_NARRATION
        changed = True

    corrected_script = " ".join(
        str(scene.get("narration") or "").strip()
        for scene in scenes
    ).strip()
    if payload.get("narration_script") != corrected_script:
        payload["narration_script"] = corrected_script
        changed = True

    if changed:
        # Revalidate against the canonical schema before replacing the saved plan.
        from pipeline.models import EpisodePackage
        EpisodePackage.model_validate(payload)
        temporary_path = episode_path.with_name("episode.scene01_revision.tmp")
        temporary_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(episode_path)

    # Keep any existing expected-script manifest aligned with the corrected narration.
    manifest_changed = False
    manifest_path = output_dir / "audio" / "narration_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for item in (manifest.get("scenes") or []):
                if isinstance(item, dict) and int(item.get("scene_number", 0)) == 1:
                    if item.get("narration") != _EP05_SCENE01_NARRATION:
                        item["narration"] = _EP05_SCENE01_NARRATION
                        manifest_changed = True
            if manifest_changed:
                manifest_backup = manifest_path.with_name(
                    "narration_manifest.before_scene01_expansion_joints_revision.json"
                )
                if not manifest_backup.exists():
                    shutil.copy2(manifest_path, manifest_backup)
                manifest_temp = manifest_path.with_name("narration_manifest.scene01_revision.tmp")
                manifest_temp.write_text(
                    json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                manifest_temp.replace(manifest_path)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise RuntimeError(
                "EP05 Scene 01 narration was updated, but its narration manifest "
                f"could not be aligned safely: {exc}"
            ) from exc

    if changed or manifest_changed:
        print(
            "EP05 Scene 01 narration corrected to: "
            f"{_EP05_SCENE01_NARRATION!r}. "
            "Scenes 02–12, their narration, and their visual directions were preserved.",
            flush=True,
        )
        return True
    return False


def _plan(topic: str, output_dir: Path, scene_count: int, force: bool, topic_instructions: str = "") -> dict:
    from pipeline.models import EpisodePackage
    output_dir.mkdir(parents=True, exist_ok=True)
    episode_path = output_dir / "episode.json"
    if episode_path.is_file() and not force:
        saved = EpisodePackage.model_validate_json(episode_path.read_text(encoding="utf-8"))
        if os.getenv("MYSTERY_PLANNER_PROFILE", "").strip().lower() in {
            "pip_pattern_explainer", "educational_explainer", "pip_pattern"
        }:
            planner = _load_numbered_stage("01_planner.py", "mystery_planner_validation")
            try:
                planner._validate_explainer_narration(
                    saved, expected_scene_count=int(scene_count)
                )
            except ValueError as exc:
                raise ValueError(
                    "The saved Pip episode does not pass the current narration word-budget gate. "
                    "Use --force-plan to request a corrected plan. "
                    f"Validation details: {exc}"
                ) from exc
        revised = _apply_ep05_scene01_narration_revision(output_dir)
        if revised:
            saved = EpisodePackage.model_validate_json(episode_path.read_text(encoding="utf-8"))
        return {"status": "reused_existing_plan", "episode_json": str(episode_path), "title": saved.title,
                "scene_count": len(saved.scenes),
                "message": "Existing episode.json passed the active profile checks; the approved EP05 Scene 01 revision was applied when applicable."}
    if episode_path.is_file() and force:
        from datetime import datetime, timezone
        backup = output_dir / f"episode.backup.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        shutil.copy2(episode_path, backup)
    planner = _load_numbered_stage("01_planner.py", "mystery_planner_stage")
    result = planner.generate_episode(
        topic, output_dir, scene_count=scene_count, topic_instructions=topic_instructions
    )
    _apply_ep05_scene01_narration_revision(output_dir)
    return result


def _prepare(args) -> dict:
    output_dir = args.output.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    if args.topic:
        print("Stage 1/4: planning and validating the episode…", flush=True)
        results["planning"] = _plan(
            args.topic, output_dir, args.scene_count, args.force_plan,
            topic_instructions=args.topic_instructions,
        )
    elif not (output_dir / "episode.json").is_file():
        raise ValueError("Supply --topic for a new episode, or point --output to a folder with episode.json.")
    else:
        print("Stage 1/4: reusing the existing validated episode plan.", flush=True)
        results["planning"] = {"status": "reusing_existing_plan", "episode_json": str(output_dir / "episode.json")}

    print("Stage 2/4: preparing image prompts only; paid image API is disabled unless explicitly requested.", flush=True)
    assets = _load_numbered_stage("02_assets.py", "mystery_assets_stage")
    results["assets"] = assets.generate_image_assets(output_dir, allow_paid=args.allow_paid_images, max_images=args.max_images)
    if not args.no_audio:
        print("Stage 3/4: creating narration audio and word-timed captions. This may take a while on CPU.", flush=True)
        audio = _load_numbered_stage("03_audio.py", "mystery_audio_stage")
        from config import WHISPER_MODEL
        results["audio"] = audio.generate_audio_and_subtitles(
            output_dir, voice=args.voice, whisper_model_name=args.whisper_model or WHISPER_MODEL,
            make_subtitles=not args.no_subtitles, whisper_device=args.whisper_device,
            force_regenerate=args.force_audio, scene_pause_seconds=args.scene_pause_seconds,
        )
    else:
        print("Stage 3/4: narration and captions were skipped by request.", flush=True)
    print("Stage 4/4: building the ordered Google Flow manifest…", flush=True)
    flow_pack = _load_numbered_stage("04_flow_pack.py", "mystery_flow_pack_stage")
    results["flow_pack"] = flow_pack.build_flow_pack(output_dir, max_scenes_per_run=args.max_scenes_per_flow_run)
    results["next_step"] = (
        "Review the episode and assets. Generate/import missing starting frames into frames/, then use the "
        "ordered Flow batch manifest. Export every clip as scene_NNN.mp4 into flow_clips/."
    )
    print("Preparation stages completed. Final results follow.", flush=True)
    return results


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    stage = args.stage or ("assemble" if not args.topic else "prepare")
    if stage == "prepare":
        result = _prepare(args)
    elif stage == "plan":
        if not args.topic:
            raise ValueError("--topic is required for --stage plan.")
        result = _plan(
            args.topic, args.output.resolve(), args.scene_count, args.force_plan,
            topic_instructions=args.topic_instructions,
        )
    elif stage == "assets":
        assets = _load_numbered_stage("02_assets.py", "mystery_assets_stage")
        result = assets.generate_image_assets(args.output.resolve(), allow_paid=args.allow_paid_images, max_images=args.max_images)
    elif stage == "audio":
        audio = _load_numbered_stage("03_audio.py", "mystery_audio_stage")
        from config import WHISPER_MODEL
        result = audio.generate_audio_and_subtitles(
            args.output.resolve(), voice=args.voice, whisper_model_name=args.whisper_model or WHISPER_MODEL,
            make_subtitles=not args.no_subtitles, whisper_device=args.whisper_device,
            force_regenerate=args.force_audio, scene_pause_seconds=args.scene_pause_seconds,
        )
    elif stage == "flow-pack":
        flow_pack = _load_numbered_stage("04_flow_pack.py", "mystery_flow_pack_stage")
        result = flow_pack.build_flow_pack(args.output.resolve(), max_scenes_per_run=args.max_scenes_per_flow_run)
    elif stage == "assemble":
        assembly = _load_numbered_stage("05_assemble.py", "mystery_assemble_stage")
        result = assembly.assemble_episode(args.output.resolve(), music_track=args.music)
    else:
        raise ValueError(f"Unsupported stage: {stage}")
    _print(result)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
