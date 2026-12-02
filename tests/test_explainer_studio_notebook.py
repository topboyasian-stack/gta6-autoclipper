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
        self.assertIn("tpad=stop_mode=clone:stop_duration", runner_source)
        clean_start = runner_source.index("def clean_narration_for_sync(")
        clean_end = runner_source.index("\ndef detect_video_encoder", clean_start)
        self.assertNotIn('"silenceremove', runner_source[clean_start:clean_end])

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
