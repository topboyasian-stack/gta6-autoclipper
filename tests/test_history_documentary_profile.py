"""Regression checks for Pip's isolated historical documentary profile."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PLANNER_PATH = ROOT / "pipeline" / "01_planner.py"
SPEC = importlib.util.spec_from_file_location("pip_history_planner_under_test", PLANNER_PATH)
assert SPEC is not None and SPEC.loader is not None
planner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(planner)

DOSSIER_PATH = ROOT / "docs" / "COMPUTER_MOUSE_HISTORY_DOSSIER.md"
DOSSIER = DOSSIER_PATH.read_text(encoding="utf-8")
NOTEBOOK_PATH = ROOT / "Pip_Historical_Documentary_Studio.ipynb"
LEGACY_NOTEBOOK_PATH = ROOT / "Explainer_Shorts_Studio_6.ipynb"


class HistoricalDossierValidationTests(unittest.TestCase):
    def test_rejects_missing_or_short_dossier(self) -> None:
        with self.assertRaisesRegex(ValueError, "too short"):
            planner._validate_history_dossier("")

    def test_rejects_dossier_without_three_distinct_sources(self) -> None:
        incomplete = (
            "# Claim Ledger\n"
            + ("A researched historical claim with enough detail. " * 30)
            + "\nhttps://example.org/one"
            + "\nhttps://example.org/one"
        )
        with self.assertRaisesRegex(ValueError, "at least three distinct"):
            planner._validate_history_dossier(incomplete)

    def test_rejects_dossier_without_claim_ledger_heading(self) -> None:
        incomplete = (
            "# Historical notes\n"
            + ("A researched historical claim with enough detail. " * 30)
            + "\nhttps://example.org/one"
            + "\nhttps://example.org/two"
            + "\nhttps://example.org/three"
        )
        with self.assertRaisesRegex(ValueError, "Claim Ledger"):
            planner._validate_history_dossier(incomplete)

    def test_mouse_dossier_passes_preflight(self) -> None:
        planner._validate_history_dossier(DOSSIER)
        self.assertIn("US Patent 3,541,541", DOSSIER)
        self.assertIn("disputed", DOSSIER.lower())


class HistoricalPlannerProfileTests(unittest.TestCase):
    def test_history_prompt_uses_serious_documentary_rules(self) -> None:
        with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_history_documentary"}):
            prompt = planner._make_prompt(
                "The Computer Mouse: The Invention Before the Personal Computer Era",
                12,
                "APPROVED HISTORICAL RESEARCH DOSSIER\n" + DOSSIER,
            )

        self.assertIn("serious, intelligent, restrained", prompt)
        self.assertIn("MUST use only the facts supported by the supplied research dossier", prompt)
        self.assertIn("dialogue", prompt.lower())
        self.assertIn("Do not fill evidence gaps with guesses", prompt)
        self.assertIn("Pip is a contemporary guide", prompt)
        self.assertIn("105–120 spoken words", prompt)
        self.assertIn("The computer mouse", prompt.lower())
        self.assertNotIn("Every scene must show Pip grounded", prompt)
        self.assertNotIn("<<REFERENCE_STICK_FLOW>>", prompt)

    def test_legacy_explainer_profile_remains_separate(self) -> None:
        with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}):
            prompt = planner._make_prompt("How an invention evolved", 12)

        self.assertIn("visible on-screen host in this illustrated explainer profile", prompt)
        self.assertIn("Every scene must show Pip grounded", prompt)
        self.assertNotIn("historical documentary visual", prompt.lower())


class HistoricalNotebookIsolationTests(unittest.TestCase):
    def test_new_notebook_json_and_python_cells_are_valid(self) -> None:
        notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
        self.assertEqual(notebook.get("nbformat"), 4)

        code_cells = 0
        for index, cell in enumerate(notebook.get("cells", [])):
            if cell.get("cell_type") != "code":
                continue
            code_cells += 1
            source = cell.get("source", "")
            source = "".join(source) if isinstance(source, list) else source
            ast.parse(source, filename=f"{NOTEBOOK_PATH}:cell-{index}")

        self.assertGreater(code_cells, 0)

    def test_historical_notebook_uses_separate_workspace_and_locked_pip(self) -> None:
        notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn('CHARACTER_NAME = "Pip"', source)
        self.assertIn('"MYSTERY_PLANNER_PROFILE": "pip_history_documentary"', source)
        self.assertIn('CODE_BRANCH = "feature/pip-history-documentary-mode"', source)
        self.assertIn('DRIVE_OUTPUT_DIR = DRIVE_PROJECT_DIR / "history_documentary"', source)
        self.assertIn('LOCAL_OUTPUT_DIR = LOCAL_PROJECT_DIR / "history_documentary"', source)
        self.assertIn('BRAND_ASSETS_DIR = DRIVE_WORKSPACE / "brand_assets_history_documentary"', source)
        self.assertIn('FINAL_VIDEO_NAME = "final_history_documentary_short.mp4" if IS_SHORT else "final_history_documentary_16x9.mp4"', source)
        self.assertNotIn('DRIVE_OUTPUT_DIR = DRIVE_PROJECT_DIR / "explainer_2d"', source)
        self.assertIn("def load_approved_history_dossier()", source)
        self.assertIn("history_dossier_text", source)
        self.assertIn('VOICE = "en-US-AndrewMultilingualNeural"', source)
        self.assertNotIn("en-US-BrianMultilingualNeural", source)
        self.assertNotIn("en-GB-RyanNeural", source)
        self.assertIn('NARRATION_TTS_RATE = "-14%"', source)
        self.assertIn('GENERATE_STEP_CARDS = "false"', source)

    def test_original_explainer_notebook_is_preserved(self) -> None:
        original = json.loads(LEGACY_NOTEBOOK_PATH.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in original.get("cells", [])
        )
        self.assertIn('MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"', source)
        self.assertNotIn('MYSTERY_PLANNER_PROFILE": "pip_history_documentary"', source)
        self.assertIn('CHARACTER_NAME = "Pip"', source)


if __name__ == "__main__":
    unittest.main()
