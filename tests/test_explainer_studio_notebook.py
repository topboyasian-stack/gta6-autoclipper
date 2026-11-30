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

    def test_colab_requirements_exclude_conflicting_backend_pins(self) -> None:
        requirements = (ROOT / "requirements-colab.txt").read_text(encoding="utf-8").lower()
        for package in ("google-genai==", "pydantic==", "python-dotenv==", "edge-tts==", "faster-whisper==", "av=="):
            self.assertIn(package, requirements)
        for package in ("fastapi", "uvicorn", "python-multipart", "google-auth==", "google-auth-httplib2=="):
            self.assertNotIn(package, requirements)


    def test_timing_recovery_uses_plan_then_prepare_cli_stages(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        plan_start = source.index("retry_plan_cmd = [")
        plan_end = source.index("retry_prepare_cmd = list(prep_cmd)", plan_start)
        plan_retry = source[plan_start:plan_end]
        prepare_end = source.index("timing_metrics = read_prepared_narration_metrics()", plan_end)
        prepare_retry = source[plan_end:prepare_end]
        backup_start = source.index("timing_retry_backup =", plan_start)
        retry_backup = source[backup_start:plan_end]

        self.assertIn('"--stage", "plan"', plan_retry)
        self.assertIn('"--topic", CLEAN_TOPIC', plan_retry)
        self.assertIn('"--topic-instructions", retry_instructions', plan_retry)
        self.assertIn('"--force-plan"', plan_retry)
        self.assertNotIn('prep_cmd.index("--topic")', source)
        self.assertNotIn('retry_cmd.index("--topic")', source)
        self.assertIn('retry_prepare_cmd.append("--force-audio")', prepare_retry)
        self.assertIn('timing_retry_backup = LOCAL_OUTPUT_DIR / f"timing_retry_backup.', retry_backup)
        self.assertIn('shutil.copytree(str(media_dir), str(backup_dir), dirs_exist_ok=True)', retry_backup)
        self.assertIn('"--stage", "prepare"', source[source.index("prep_cmd = ["):source.index("if force_audio:", source.index("prep_cmd = ["))])
        self.assertIn("The previous narration files remain preserved.", plan_retry)

    def test_topic_audio_caption_fixes_are_present(self) -> None:
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn("SERIES_QUEUE = {", source)
        self.assertIn("rate=+0%|pitch=+0Hz", source)
        self.assertIn('Path(out_dir) / "audio" / "_probe_tmp"', source)
        self.assertIn("caption_style=CAPTION_STYLE", source)
        self.assertIn('"--topic", CLEAN_TOPIC', source)
        self.assertIn('"--topic-instructions", explainer_topic_prompt', source)
        self.assertIn('"--stage", "plan"', source[source.index("retry_plan_cmd = ["):])
        self.assertIn('"--topic", CLEAN_TOPIC', source[source.index("retry_plan_cmd = ["):])
        self.assertIn('retry_prepare_cmd.append("--force-audio")', source)
        self.assertNotIn('retry_cmd[retry_cmd.index("--topic") + 1]', source)
        self.assertNotIn('retry_cmd[retry_cmd.index("--topic") + 1] = retry_topic', source)
        self.assertIn("def narration_timing_failure_reasons(metrics):", source)


if __name__ == "__main__":
    unittest.main()
