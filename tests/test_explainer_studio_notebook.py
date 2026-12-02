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

    def test_repository_root_is_added_to_notebook_import_path_before_curated_plan_import(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        bootstrap = source.index("sys.path.insert(0, repo_import_root)")
        model_import = source.index("from pipeline.models import EpisodePackage")
        self.assertLess(bootstrap, model_import)
        self.assertIn('repo_import_root = str(ROOT.resolve())', source)
        self.assertIn('if not (ROOT / "pipeline" / "models.py").is_file():', source)
        self.assertIn("importlib.invalidate_caches()", source)

    def test_colab_requirements_exclude_conflicting_backend_pins(self) -> None:
        requirements = (ROOT / "requirements-colab.txt").read_text(encoding="utf-8").lower()
        for package in ("google-genai==", "pydantic==", "python-dotenv==", "edge-tts==", "faster-whisper==", "av=="):
            self.assertIn(package, requirements)
        for package in ("fastapi", "uvicorn", "python-multipart", "google-auth==", "google-auth-httplib2=="):
            self.assertNotIn(package, requirements)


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
        self.assertIn('NARRATION_TTS_RATE = "-16%"', recovery)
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
        self.assertIn('saved_manifest.get("audio_pipeline_version") != 4', source)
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
