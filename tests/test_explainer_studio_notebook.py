"""Regression check for the active Pip explainer Colab notebook."""
from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "Explainer_Shorts_Studio_6.ipynb"


class ExplainerStudioNotebookSyntaxTests(unittest.TestCase):
    def test_notebook_json_and_python_cells_are_valid(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        self.assertEqual(notebook.get("nbformat"), 4)

        code_cells = 0
        for index, cell in enumerate(notebook.get("cells", [])):
            if cell.get("cell_type") != "code":
                continue
            code_cells += 1
            source = cell.get("source", "")
            source = "".join(source) if isinstance(source, list) else source
            ast.parse(source, filename=f"{NOTEBOOK}:cell-{index}")

        self.assertGreater(code_cells, 0, "The notebook must contain executable Python cells.")


    def test_ep06_drive_folder_setup_and_approval_guard(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        setup = next(cell for cell in notebook["cells"] if cell.get("id") == "ep06-drive-folder-setup")
        setup_source = "".join(setup.get("source", []))
        runner = next(cell for cell in notebook["cells"] if cell.get("id") == "explainer-studio-runner")
        runner_source = "".join(runner.get("source", []))

        self.assertIn("20261205_EP06_Why_Airplane_Windows_Have_Tiny_Holes", setup_source)
        self.assertIn("EXPECTED_FLOW_SCENES = 18", setup_source)
        self.assertIn("flow_clips_dir.mkdir(parents=True, exist_ok=True)", setup_source)
        self.assertIn("scene_01.mp4 through scene_18.mp4", setup_source)
        self.assertIn('WORKFLOW_MODE = "reassemble_existing"', runner_source)
        self.assertIn("REASSEMBLY_APPROVED = False", runner_source)
        self.assertIn("Final assembly is locked.", runner_source)
        self.assertIn("DRIVE_FLOW_CLIPS_DIR.mkdir(parents=True, exist_ok=True)", runner_source)

    def test_missing_gemini_key_preflight_precedes_installs_and_media_backup(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        guard = source.index("if (force_plan or not plan_path.is_file()) and not api_key:")
        dependency_install = source.index('ensure_python_deps(ROOT / "requirements-colab.txt")')
        plan_validation = source.index(
            'run_logged("Validate and save the replacement 12-scene episode plan", planning_cmd, env=env)'
        )
        media_backup = source.index(
            "shutil.copytree(str(media_dir), str(backup_dir), dirs_exist_ok=True)"
        )

        self.assertLess(guard, dependency_install)
        self.assertLess(plan_validation, media_backup)
        self.assertIn("Restored a working copy of previous", source)
        self.assertNotIn("shutil.move(str(media_dir), str(backup_dir))", source)
        self.assertNotIn('ensure_python_deps(ROOT / "requirements.txt")', source)
        self.assertIn("No audio or caption files have been moved or overwritten.", source)
        self.assertIn("the plan needs regeneration; existing media will remain untouched until planning prerequisites pass.", source)

    def test_curated_episode_four_plan_does_not_require_pipeline_import(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn("curated_plan = json.loads(", source)
        self.assertIn("PREBUILT_EP04_PLAN_PATH.read_text(encoding=", source)
        self.assertNotIn("from pipeline.models import EpisodePackage", source)

    def test_short_spoken_line_is_allowed_when_visual_time_is_padded_with_silence(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        runner = next(
            cell for cell in notebook["cells"]
            if cell.get("cell_type") == "code" and cell.get("id") == "explainer-studio-runner"
        )
        runner_source = runner.get("source", "")
        runner_source = "".join(runner_source) if isinstance(runner_source, list) else runner_source
        tree = ast.parse(runner_source, filename=f"{NOTEBOOK}:explainer-studio-runner")
        source = "\\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        helper = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "narration_scene_audio_passes"
        )
        namespace = {
            "math": __import__("math"),
            "FLOW_MAX_CLIP_SECONDS": 10,
            "MAX_SCENE_ALIGNMENT_DRIFT_SECONDS": 0.75,
            "MAX_PLAUSIBLE_NARRATION_WPM": 230.0,
            "MIN_NARRATION_AUDIO_FLOOR_SECONDS": 0.75,
            "NARRATION_AUDIO_DURATION_TOLERANCE_SECONDS": 0.15,
        }
        exec(compile(ast.Module(body=[helper], type_ignores=[]), str(NOTEBOOK), "exec"), namespace)
        self.assertTrue(namespace["narration_scene_audio_passes"](2.03))
        self.assertFalse(namespace["narration_scene_audio_passes"](0.25))
        self.assertFalse(namespace["narration_scene_audio_passes"](11.0))
        # These are the actual short Episode 04 takes seen in the run log.
        self.assertFalse(namespace["narration_scene_audio_passes"](1.79, 9))
        self.assertTrue(namespace["narration_scene_audio_passes"](2.12, 8))
        self.assertTrue(namespace["narration_scene_audio_passes"](2.31, 9))
        self.assertFalse(namespace["narration_scene_audio_passes"](1.79, 9))
        self.assertTrue(namespace["narration_scene_audio_passes"](2.90, 9))
        self.assertIn("apad=whole_dur={td:.3f}", runner_source)
        self.assertIn("silence is padded until that scene", runner_source)
        self.assertIn(
            "narration_scene_audio_passes(\n                        probe_media_duration(wav_path), len(narration.split())",
            runner_source,
        )
        self.assertIn("tpad=stop_mode=clone:stop_duration", runner_source)  # final mux only; tiny container drift
        fit_helper = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "scene_narration_fits_visual"
        )
        fit_namespace = {
            "math": __import__("math"),
            "SCENE_END_BUFFER_SECONDS": 0.12,
        }
        exec(compile(ast.Module(body=[fit_helper], type_ignores=[]), str(NOTEBOOK), "exec"), fit_namespace)
        self.assertTrue(fit_namespace["scene_narration_fits_visual"](3.48, 0.08, 4.0))
        self.assertFalse(fit_namespace["scene_narration_fits_visual"](3.85, 0.08, 4.0))
        self.assertFalse(fit_namespace["scene_narration_fits_visual"](4.0, 0.08, 4.0))
        self.assertIn("target_dur = round(clip_dur, 3)", runner_source)
        self.assertIn("IS_EP04_STORY_PROFILE = (", runner_source)
        self.assertIn("episode_timeline_gate_passes(", runner_source)
        self.assertIn('MIN_EPISODE_SECONDS <= metrics["flow_aligned_timeline_seconds"]', runner_source)
        self.assertIn("flow_clip_duration_for_scene(", runner_source)
        flow_helper = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "flow_clip_duration_for_scene"
        )
        flow_namespace = {
            "int": int,
            "str": str,
            "math": __import__("math"),
            "IS_EP04_STORY_PROFILE": True,
            "FLOW_MIN_CLIP_SECONDS": 3,
            "FLOW_MAX_CLIP_SECONDS": 10,
        }
        exec(compile(ast.Module(body=[flow_helper], type_ignores=[]), str(NOTEBOOK), "exec"), flow_namespace)
        self.assertEqual(flow_namespace["flow_clip_duration_for_scene"](1, 8, 3.42, 0.08), 4)
        self.assertEqual(flow_namespace["flow_clip_duration_for_scene"](2, 7, 2.45, 0.08), 4)
        flow_namespace["IS_EP04_STORY_PROFILE"] = False
        self.assertEqual(flow_namespace["flow_clip_duration_for_scene"](2, 8, 2.97, 0.08), 3)
        self.assertIn("preflight_overruns", runner_source)
        self.assertIn("No video was assembled, no spoken words were cut", runner_source)
        self.assertNotIn(
            'vf_vid.append(f"tpad=stop_mode=clone:stop_duration={visual_padding:.3f}")',
            runner_source,
        )
        clean_start = runner_source.index("def clean_narration_for_sync(")
        clean_end = runner_source.index("\ndef detect_video_encoder", clean_start)
        self.assertNotIn('"silenceremove', runner_source[clean_start:clean_end])

    def test_episode04_allows_short_narration_when_real_visual_timeline_is_in_range(self) -> None:
        import ast

        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        runner = next(cell for cell in notebook["cells"] if cell.get("id") == "explainer-studio-runner")
        runner_source = "".join(runner.get("source", []))
        tree = ast.parse(runner_source, filename=str(NOTEBOOK))
        helper = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "episode_timeline_gate_passes"
        )
        namespace = {
            "math": __import__("math"),
            "MIN_EPISODE_SECONDS": 39.0,
            "MAX_EPISODE_SECONDS": 59.0,
        }
        exec(compile(ast.Module(body=[helper], type_ignores=[]), str(NOTEBOOK), "exec"), namespace)
        gate = namespace["episode_timeline_gate_passes"]
        # Actual EP04 narration measured 38.83s; its clip-aligned target is about 49s.
        self.assertTrue(gate(38.83, 49.0, True))
        # The exception must not weaken other episodes or accept a short total visual runtime.
        self.assertFalse(gate(38.83, 49.0, False))
        self.assertFalse(gate(38.83, 38.5, True))
        self.assertFalse(gate(60.0, 49.0, True))
        self.assertTrue(gate(42.0, 49.0, False))

    def test_pip_uses_flow_native_voice_and_whisper_captions_without_edge_tts_fallback(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn("FLOW_NATIVE_NARRATION_MODE = True", source)
        self.assertIn('VOICE = "Pip (native Flow character speech)"', source)
        self.assertIn("FLOW_PIP_VOICE_NAME = VOICE", source)
        self.assertIn("FLOW NATIVE CHARACTER SPEECH: Pip is visible on-screen", source)
        self.assertNotIn("Add → Voices → Create New Voice", source)
        self.assertNotIn("@Voice:", source)
        self.assertIn("prepare_flow_native_audio_from_clips()", source)
        self.assertIn("Whisper captions/transcript were generated from the actual Flow audio", source)
        self.assertIn("Edge-TTS fallback is disabled", source)
        self.assertIn("FLOW_NATIVE_TRANSCRIPT_MIN_MATCH", source)
        self.assertIn("flow_native_voice_check.json", source)
        self.assertIn("No external voice will be substituted", source)

    def test_episode04_story_plan_has_twelve_scene_fit_beats(self) -> None:
        episode_path = ROOT / "episode_plans" / "EP04_shipping_container.json"
        episode = json.loads(episode_path.read_text(encoding="utf-8"))
        self.assertNotIn("narration_revision", episode)
        self.assertEqual(
            episode.get("narration_script"),
            " ".join(scene["narration"] for scene in episode.get("scenes", [])),
        )
        scenes = episode.get("scenes") or []
        self.assertEqual(len(scenes), 12)
        self.assertEqual(
            [len(str(scene.get("narration") or "").split()) for scene in scenes],
            [8, 8, 8, 7, 7, 8, 8, 8, 7, 8, 7, 8],
        )
        # Rewriting speech must not remove the scene-matched Flow prompts.
        self.assertTrue(all(scene.get("start_frame_prompt") for scene in scenes))
        self.assertTrue(all(scene.get("motion_prompt") for scene in scenes))
        script = " ".join(scene["narration"] for scene in scenes).lower()
        self.assertIn("i ", script)
        self.assertIn(" we ", f" {script} ")
        self.assertIn(" you ", f" {script} ")

    def test_episode04_resume_override_runs_before_saved_plan_validation(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        runner = next(
            cell for cell in notebook["cells"]
            if cell.get("cell_type") == "code" and cell.get("id") == "explainer-studio-runner"
        )
        runner_source = runner.get("source", "")
        runner_source = "".join(runner_source) if isinstance(runner_source, list) else runner_source
        override = runner_source.index("# Episode 04's approved visuals are already in Flow.")
        saved_validation = runner_source.index('prev_ep = json.loads(plan_path.read_text(encoding="utf-8"))')
        self.assertLess(override, saved_validation)
        self.assertIn('narration_revision_path.write_text(', runner_source)
        self.assertIn('applied_narration_revision != EP04_NARRATION_REVISION', runner_source)
        self.assertIn("Original episode plan backed up to", runner_source)
        self.assertIn("Only narration text changed; Flow prompts and scene assets were preserved.", runner_source)
        self.assertIn("AUDIO_PROFILE_VERSION = \"andrew-steady-pace-voice-lock-v3\"", runner_source)

    def test_interrupted_tts_manifest_rate_is_reused_without_profile_sidecar(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn("Recovered Andrew's last measured TTS rate", source)
        self.assertIn('interrupted_manifest.get("audio_pipeline_version") in {4, 5}', source)
        self.assertIn(
            "reusable_preparation_ready = reusable_audio_ready and reusable_captions_ready and reusable_manifest_ready",
            source,
        )

    def test_colab_requirements_exclude_conflicting_backend_pins(self) -> None:
        requirements = (ROOT / "requirements-colab.txt").read_text(encoding="utf-8").lower()
        for package in ("google-genai==", "pydantic==", "python-dotenv==", "edge-tts==", "faster-whisper==", "av=="):
            self.assertIn(package, requirements)
        for package in ("fastapi", "uvicorn", "python-multipart", "google-auth==", "google-auth-httplib2=="):
            self.assertNotIn(package, requirements)


    def test_narration_timing_recovery_adjusts_rate_in_the_correct_direction(self):
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        runner = next(
            cell for cell in notebook["cells"]
            if cell.get("cell_type") == "code" and cell.get("id") == "explainer-studio-runner"
        )
        runner_source = runner.get("source", "")
        runner_source = "".join(runner_source) if isinstance(runner_source, list) else runner_source
        tree = ast.parse(runner_source, filename=f"{NOTEBOOK}:explainer-studio-runner")
        names = {
            "is_supported_narration_tts_rate",
            "suggest_narration_tts_rate",
        }
        helpers = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in names
        ]
        self.assertEqual({node.name for node in helpers}, names)
        namespace = {
            "re": __import__("re"),
            "math": __import__("math"),
            "MIN_RECOVERY_TTS_RATE_PERCENT": -25,
            "MAX_RECOVERY_TTS_RATE_PERCENT": 15,
        }
        exec(compile(ast.Module(body=helpers, type_ignores=[]), str(NOTEBOOK), "exec"), namespace)

        self.assertTrue(namespace["is_supported_narration_tts_rate"]("-16%"))
        self.assertTrue(namespace["is_supported_narration_tts_rate"]("+4%"))
        self.assertFalse(namespace["is_supported_narration_tts_rate"]("+30%"))
        # Recovery is deliberately limited to four percentage points per attempt.
        # Episode 04's 120.7 WPM is now accepted without regenerating good audio.
        self.assertEqual(
            namespace["suggest_narration_tts_rate"]("-16%", 120.7, 150.0),
            "-12%",
        )
        self.assertEqual(
            namespace["suggest_narration_tts_rate"]("-14%", 190.0, 150.0),
            "-18%",
        )
        self.assertIn("MIN_NARRATION_WPM = 115.0", runner_source)
        self.assertIn("MIN_NARRATION_WPM <= metrics[\"natural_wpm\"]", runner_source)
        self.assertIn("restore_missing_timing_backup_assets()", runner_source)

    def test_timing_recovery_is_audio_only_and_never_replans(self):
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        recovery_start = source.index(
            "if not narration_timing_passes(timing_metrics):\n        timing_failures ="
        )
        recovery_end = source.index(
            "\n    if not narration_timing_passes(timing_metrics):\n        timing_report_path =",
            recovery_start,
        )
        recovery = source[recovery_start:recovery_end]

        self.assertIn('NARRATION_TTS_RATE = "-14%"', source)
        self.assertIn("suggest_narration_tts_rate(", recovery)
        self.assertIn("target_wpm =", recovery)
        self.assertNotIn('NARRATION_TTS_RATE = "-16%"', recovery)
        self.assertIn('"MYSTERY_TTS_RATE": NARRATION_TTS_RATE', source)
        self.assertIn('env["MYSTERY_TTS_RATE"] = NARRATION_TTS_RATE', recovery)
        self.assertIn('"--stage", "audio"', recovery)
        self.assertIn('"--force-audio"', recovery)
        self.assertNotIn('"--stage", "plan"', recovery)
        self.assertNotIn("retry_plan_cmd", source)
        self.assertNotIn("retry_prepare_cmd", source)
        self.assertIn("timing_retry_backup =", recovery)
        self.assertIn('shutil.copytree(str(media_dir), str(backup_dir), dirs_exist_ok=True)', recovery)
        self.assertIn("The approved script will be kept", recovery)
        self.assertIn('saved_manifest.get("audio_pipeline_version") != 5', source)
        self.assertIn('saved_manifest.get("tts_rate") != NARRATION_TTS_RATE', source)

    def test_topic_audio_caption_fixes_are_present(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn("SERIES_QUEUE = {", source)
        self.assertIn("rate={NARRATION_TTS_RATE}|pitch=+0Hz", source)
        self.assertIn('Path(out_dir) / "audio" / "_probe_tmp"', source)
        self.assertIn("caption_style=CAPTION_STYLE", source)
        self.assertIn('"--topic", CLEAN_TOPIC', source)
        self.assertIn('"--topic-instructions", explainer_topic_prompt', source)
        self.assertIn('"--stage", "plan"', source)
        self.assertIn('"--topic", CLEAN_TOPIC', source[source.index("planning_cmd = ["):])
        self.assertIn('"--force-audio"', source[source.index("retry_audio_cmd = ["):])
        self.assertNotIn("retry_plan_cmd", source)
        self.assertNotIn("MANDATORY TIMING RETRY", source)
        self.assertIn("def narration_timing_failure_reasons(metrics):", source)


if __name__ == "__main__":
    unittest.main()
