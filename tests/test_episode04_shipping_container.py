"""Regression tests for the curated Episode 04 shipping-container plan."""
from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

from pipeline.models import EpisodePackage

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "episode_plans" / "EP04_shipping_container.json"
NOTEBOOK_PATH = ROOT / "Explainer_Shorts_Studio_6.ipynb"
EXPECTED_TOPIC = (
    "Everyday Inventions: How the shipping container quietly rewired ports, ships, trucks, and cities."
)
EXPECTED_COUNTS = [9, 9, 7, 9, 8, 9, 8, 9, 9, 10, 8, 10]


class Episode04ShippingContainerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = EpisodePackage.model_validate_json(PLAN_PATH.read_text(encoding="utf-8"))

    def test_curated_plan_passes_schema_and_topic(self) -> None:
        self.assertEqual(self.plan.topic, EXPECTED_TOPIC)
        self.assertEqual(len(self.plan.scenes), 12)
        self.assertEqual(self.plan.title, "The Box That Rewired Global Shipping")

    def test_script_is_exactly_105_words_with_scene_budgets(self) -> None:
        counts = [len(scene.narration.strip().split()) for scene in self.plan.scenes]
        self.assertEqual(counts, EXPECTED_COUNTS)
        self.assertEqual(sum(counts), 105)
        self.assertEqual(
            self.plan.narration_script,
            " ".join(scene.narration.strip() for scene in self.plan.scenes),
        )
        script_lower = self.plan.narration_script.lower()
        self.assertRegex(script_lower, r"\bi\b")
        self.assertRegex(script_lower, r"\bwe\b")
        self.assertRegex(script_lower, r"\byou\b")

    def test_existing_pip_word_budget_validator_accepts_plan(self) -> None:
        import importlib.util

        planner_path = ROOT / "pipeline" / "01_planner.py"
        spec = importlib.util.spec_from_file_location("episode04_planner_test", planner_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        planner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(planner)
        planner._validate_explainer_narration(self.plan, expected_scene_count=12)

    def test_notebook_is_preconfigured_to_resume_only_episode04(self) -> None:
        notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            if isinstance(cell.get("source", []), list)
            else cell.get("source", "")
            for cell in notebook.get("cells", [])
        )
        self.assertIn(f'TOPIC = "{EXPECTED_TOPIC}"', source)
        self.assertIn(
            'RESUME_PROJECT_ID = "20261130_130000_explainer_2d_EP04_'
            'How_the_shipping_container_quietly_rewired_ports_ships_trucks_and_cities"',
            source,
        )
        self.assertIn('ROOT / "episode_plans" / "EP04_shipping_container.json"', source)
        self.assertIn("Gemini topic/script planning is skipped.", source)
        self.assertIn("topics_are_similar(ACTIVE_TOPIC, EXPECTED_EP04_TOPIC)", source)
        self.assertNotIn("normalize_topic(ACTIVE_TOPIC) == normalize_topic(EXPECTED_EP04_TOPIC)", source)
        self.assertIn('CODE_BRANCH = "improve/narrative-shorts-production"', source)

        runner = next(
            cell for cell in notebook.get("cells", [])
            if cell.get("cell_type") == "code" and "TOPIC =" in (
                "".join(cell.get("source", []))
                if isinstance(cell.get("source", []), list)
                else cell.get("source", "")
            )
        )
        runner_source = runner.get("source", "")
        runner_source = "".join(runner_source) if isinstance(runner_source, list) else runner_source
        ast.parse(runner_source, filename=str(NOTEBOOK_PATH))


if __name__ == "__main__":
    unittest.main()
