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
        self.assertIn('retry_cmd[retry_cmd.index("--topic") + 1] = CLEAN_TOPIC', source)
        self.assertIn('retry_cmd[retry_cmd.index("--topic-instructions") + 1] = retry_instructions', source)
        self.assertNotIn('retry_cmd[retry_cmd.index("--topic") + 1] = retry_topic', source)
        self.assertIn("def narration_timing_failure_reasons(metrics):", source)


if __name__ == "__main__":
    unittest.main()
