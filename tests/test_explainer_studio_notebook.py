"""Focused regression checks for the active Pip Educational Shorts Studio v14."""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "Explainer_Shorts_Studio_6.ipynb"


def _load_notebook():
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def _runner_source():
    notebook = _load_notebook()
    cell = next(cell for cell in notebook["cells"] if cell.get("id") == "explainer-studio-runner")
    source = cell.get("source", "")
    return "".join(source) if isinstance(source, list) else source


def _rename_helpers():
    tree = ast.parse(_runner_source(), filename=str(NOTEBOOK))
    wanted = {
        "_pip_build_scene_rename_prompt",
        "_pip_validate_scene_rename_map",
        "_pip_apply_scene_rename_pairs",
        "_pip_scan_flow_clip_names",
    }
    functions = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted
    ]
    namespace = {}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(NOTEBOOK), "exec"), namespace)
    return namespace


class ExplainerStudioNotebookTests(unittest.TestCase):
    def test_notebook_json_and_code_cells_are_valid_python(self):
        notebook = _load_notebook()
        self.assertEqual(notebook.get("nbformat"), 4)
        code_cells = 0
        for index, cell in enumerate(notebook.get("cells", [])):
            if cell.get("cell_type") != "code":
                continue
            code_cells += 1
            source = cell.get("source", "")
            source = "".join(source) if isinstance(source, list) else source
            ast.parse(source, filename=f"{NOTEBOOK}:cell-{index}")
        self.assertGreater(code_cells, 0)

    def test_ep07_setup_is_prefilled_without_reusing_ep06_project(self):
        notebook = _load_notebook()
        setup = next(cell for cell in notebook["cells"] if cell.get("id") == "episode-drive-folder-setup")
        source = "".join(setup.get("source", []))
        self.assertIn('EPISODE_PROJECT_ID = "20261205_EP07_Clay_Writing_System"', source)
        self.assertIn('EPISODE_TITLE = "EP07 — How Writing Began on Clay"', source)
        self.assertIn("EXPECTED_FLOW_SCENES = 18", source)
        self.assertIn('workspace = Path("/content/drive/MyDrive/GTA6_AutoClipper")', source)

    def test_flow_prompt_outputs_descriptive_filename_and_approval_guard_remains(self):
        source = _runner_source()
        self.assertIn("scene_{idx:02d}_short_description.mp4", source)
        self.assertIn('WORKFLOW_MODE = "flow_first_review"', source)
        self.assertIn("REASSEMBLY_APPROVED = False", source)
        self.assertIn("Final assembly is locked.", source)
        self.assertIn("APPLY_AI_SCENE_RENAMES = False", source)

    def test_ai_prompt_includes_all_original_filenames_and_json_contract(self):
        helpers = _rename_helpers()
        prompt = helpers["_pip_build_scene_rename_prompt"](
            ["flow_export_B.mp4", "flow_export_A.mp4"], 2, "1. Pip introduces the question. 2. Show the clay tablet."
        )
        self.assertIn("flow_export_A.mp4", prompt)
        self.assertIn("flow_export_B.mp4", prompt)
        self.assertIn("original_filename", prompt)
        self.assertIn("scene_number", prompt)
        self.assertIn("Inspect the actual video content", prompt)

    def test_mapping_validates_scene_order_and_applies_non_destructive_batch_rename(self):
        helpers = _rename_helpers()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "flow_export_b.mp4").write_bytes(b"FLOW-BYTES-B")
            (folder / "flow_export_a.mp4").write_bytes(b"FLOW-BYTES-A")
            mapping = [
                {"original_filename": "flow_export_b.mp4", "scene_number": 2, "description": "clay_tablet"},
                {"original_filename": "flow_export_a.mp4", "scene_number": 1, "description": "pip_intro"},
            ]
            pairs = helpers["_pip_validate_scene_rename_map"](folder, mapping, 2)
            self.assertEqual(
                [destination.name for _, destination in pairs],
                ["scene_01_pip_intro.mp4", "scene_02_clay_tablet.mp4"],
            )
            changes = helpers["_pip_apply_scene_rename_pairs"](pairs)
            self.assertEqual(len(changes), 2)
            self.assertEqual((folder / "scene_01_pip_intro.mp4").read_bytes(), b"FLOW-BYTES-A")
            self.assertEqual((folder / "scene_02_clay_tablet.mp4").read_bytes(), b"FLOW-BYTES-B")
            clips, numbered, unmatched, duplicates = helpers["_pip_scan_flow_clip_names"](folder)
            self.assertEqual(len(clips), 2)
            self.assertEqual(sorted(numbered), [1, 2])
            self.assertEqual(unmatched, [])
            self.assertEqual(duplicates, {})

    def test_mapping_rejects_duplicate_scene_numbers_and_incomplete_inventory(self):
        helpers = _rename_helpers()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "a.mp4").write_bytes(b"A")
            (folder / "b.mp4").write_bytes(b"B")
            duplicate = [
                {"original_filename": "a.mp4", "scene_number": 1, "description": "one"},
                {"original_filename": "b.mp4", "scene_number": 1, "description": "duplicate"},
            ]
            with self.assertRaisesRegex(ValueError, "Duplicate scene number"):
                helpers["_pip_validate_scene_rename_map"](folder, duplicate, 2)
            with self.assertRaisesRegex(ValueError, "cover every video file"):
                helpers["_pip_validate_scene_rename_map"](folder, duplicate[:1], 2)


if __name__ == "__main__":
    unittest.main()
