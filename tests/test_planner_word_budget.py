"""Tests for Pip's narration word budget and same-model repair retries."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PLANNER_PATH = ROOT / "pipeline" / "01_planner.py"
SPEC = importlib.util.spec_from_file_location("pip_planner_under_test", PLANNER_PATH)
assert SPEC is not None and SPEC.loader is not None
planner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(planner)


class PipWordBudgetTests(unittest.TestCase):
    def make_payload(self, counts: list[int]) -> dict:
        token_bank = [
            "I", "notice", "how", "we", "trace", "you", "this", "small",
            "device", "while", "watch", "its", "shape", "change", "over", "time",
            "again",
        ]
        lines = [
            " ".join(token_bank[:count])
            for count in counts
        ]
        scenes = []
        for index, line in enumerate(lines, start=1):
            scenes.append({
                "scene_number": index,
                "duration_seconds": 4,
                "scene_title": f"Scene {index:02d}",
                "narration": line,
                "start_frame_prompt": (
                    "Pip walks through a detailed, busy workshop with tools, benches, "
                    "workers, windows, and layered background activity."
                ),
                "motion_prompt": (
                    "Pip moves between the workbench and the doorway as workers continue "
                    "building and testing devices."
                ),
                "camera_motion": "A gentle tracking shot follows Pip.",
                "sound_effects": ["soft workshop ambience"],
                "character_ids": ["pip"],
                "continuity_notes": "Pip keeps the same clothes and direction.",
            })
        return {
            "title": "How the Computer Mouse Changed",
            "logline": "A small wooden pointer evolves into an invisible gesture.",
            "topic": "Technology: How the computer mouse evolved",
            "target_audience": "Teen and adult general audience",
            "synopsis": (
                "The episode follows the computer mouse from an early wooden prototype "
                "through optical tracking and wireless designs into touch and gesture interfaces."
            ),
            "visual_style": (
                "Vertical hand-drawn ink illustration with warm parchment and soft watercolor."
            ),
            "narration_script": " ".join(lines),
            "characters": [{
                "character_id": "pip",
                "name": "Pip",
                "visual_description": (
                    "A round white-headed stick figure wearing a muted terracotta hoodie "
                    "and dark slate trousers."
                ),
                "continuity_anchors": ["round white head", "terracotta hoodie"],
                "reference_image_prompt": (
                    "Full-body Pip character reference on a warm parchment background, "
                    "showing the signature hoodie and slate trousers."
                ),
            }],
            "scenes": scenes,
            "thumbnail_prompts": [
                {
                    "variant": variant,
                    "concept": f"Computer mouse evolution concept {variant}",
                    "image_prompt": (
                        "A dramatic vertical illustration of a wooden computer mouse "
                        "transforming into a modern gesture interface."
                    ),
                    "title_text": f"Mouse {variant}",
                }
                for variant in ("A", "B", "C")
            ],
            "content_notes": [],
        }

    @staticmethod
    def response(counts: list[int]) -> SimpleNamespace:
        # Response text is valid schema JSON; only narration word counts vary.
        payload = PipWordBudgetTests().make_payload(counts)
        return SimpleNamespace(text=json.dumps(payload))

    @staticmethod
    def fake_google_modules(client: SimpleNamespace) -> dict[str, types.ModuleType]:
        google_module = types.ModuleType("google")
        genai_module = types.ModuleType("google.genai")
        genai_module.Client = Mock(return_value=client)
        genai_module.types = SimpleNamespace(
            HttpRetryOptions=lambda **kwargs: SimpleNamespace(**kwargs),
            HttpOptions=lambda **kwargs: SimpleNamespace(**kwargs),
            GenerateContentConfig=lambda **kwargs: SimpleNamespace(**kwargs),
        )
        google_module.genai = genai_module
        return {"google": google_module, "google.genai": genai_module}

    def test_prompt_sets_exact_twelve_scene_budget(self) -> None:
        with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}):
            prompt = planner._make_prompt("A technology history", 12)
        self.assertIn("9–10 spoken words", prompt)
        self.assertIn("7–11 words", prompt)
        self.assertIn("110–116 words", prompt)
        self.assertIn("Count each scene by whitespace-separated spoken words", prompt)
        self.assertIn("preferred targets, not exact per-scene allocations", prompt)
        normalized_prompt = " ".join(prompt.split())
        self.assertIn("must not be rejected or regenerated", normalized_prompt)
        self.assertIn("hard acceptance gate is 7–11 words", prompt)
        self.assertIn("105–120 words total", prompt)
        self.assertIn("never exceed 120 words", prompt.lower())

    def test_repair_prompt_supplies_exact_target_and_per_scene_deltas(self) -> None:
        from pipeline.models import EpisodePackage

        package = EpisodePackage.model_validate(self.make_payload(
            [6, 8, 9, 9, 9, 9, 8, 9, 8, 9, 9, 9]
        ))
        try:
            planner._validate_explainer_narration(package, expected_scene_count=12)
        except ValueError as validation_error:
            prompt = planner._build_explainer_repair_prompt(
                package, validation_error, repair_attempt=1
            )
        else:
            self.fail("The deliberately under-budget narration should fail validation.")

        self.assertIn("Measured current total: 102 spoken words.", prompt)
        self.assertIn("scene 1: exactly 9 words (current 6, +3 needed)", prompt)
        self.assertIn("scene 2: exactly 10 words (current 8, +2 needed)", prompt)
        self.assertIn("scene 12: exactly 9 words (current 9, +0 needed)", prompt)
        self.assertIn("9,10,10,10,9,9,9,9,9,9,9,9", prompt)
        self.assertIn("do not repeat the rejected version", prompt.lower())
        self.assertIn("NARRATION-ONLY VALIDATION REPAIR", prompt)
        self.assertNotIn("OUTPUT REQUIREMENTS:", prompt)

    def test_validator_reports_total_and_each_scene_count(self) -> None:
        from pipeline.models import EpisodePackage

        package = EpisodePackage.model_validate(self.make_payload([17] * 10 + [16] * 2))
        with self.assertRaisesRegex(ValueError, "202 words") as caught:
            planner._validate_explainer_narration(package, expected_scene_count=12)
        self.assertIn("1:17", str(caught.exception))
        self.assertIn("12:16", str(caught.exception))

    def test_total_inside_hard_gate_passes_outside_preferred_target(self) -> None:
        from pipeline.models import EpisodePackage

        # 108 words is below the preferred 110–116 target but inside the hard 105–120 gate.
        package = EpisodePackage.model_validate(self.make_payload([9] * 12))
        planner._validate_explainer_narration(package, expected_scene_count=12)

    def test_total_outside_hard_gate_still_fails(self) -> None:
        from pipeline.models import EpisodePackage

        package = EpisodePackage.model_validate(self.make_payload([8] * 4 + [9] * 8))
        with self.assertRaisesRegex(ValueError, "the safety gate for 12 scenes is 105–120"):
            planner._validate_explainer_narration(package, expected_scene_count=12)

    def test_main_rejects_an_invalid_saved_pip_plan_before_reuse(self) -> None:
        import main as production_main

        payload = self.make_payload([17] * 10 + [16] * 2)
        with tempfile.TemporaryDirectory() as output_dir:
            episode_path = Path(output_dir) / "episode.json"
            episode_path.write_text(json.dumps(payload), encoding="utf-8")
            with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}):
                with self.assertRaisesRegex(ValueError, "does not pass the current narration word-budget gate"):
                    production_main._plan(
                        "A technology history",
                        Path(output_dir),
                        scene_count=12,
                        force=False,
                    )

    def test_first_same_model_repair_is_tried_before_fallback(self) -> None:
        invalid = self.response([17] * 10 + [16] * 2)
        repaired = self.response([9, 10, 10, 10, 9, 9, 9, 9, 9, 9, 9, 9])
        generate_content = Mock(side_effect=[invalid, repaired])
        client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
        fake_modules = self.fake_google_modules(client)

        with tempfile.TemporaryDirectory() as output_dir, \
             patch.dict(sys.modules, fake_modules), \
             patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}), \
             patch.object(planner, "FALLBACK_PLANNER_MODEL", "fallback-model"), \
             patch.object(planner, "ADDITIONAL_FALLBACK_PLANNER_MODELS", ()):
            result = planner.generate_episode(
                "A technology history",
                Path(output_dir),
                scene_count=12,
                api_key="test-api-key-123",
                primary_model="same-model",
            )

        calls = generate_content.call_args_list
        self.assertEqual([call.kwargs["model"] for call in calls], ["same-model", "same-model"])
        repair_prompt = calls[1].kwargs["contents"]
        self.assertIn("Measured current total: 202", repair_prompt)
        self.assertIn("scene 1: 17", repair_prompt)
        self.assertIn("scene 12: 16", repair_prompt)
        self.assertEqual(result["narration_word_count"], 111)
        self.assertEqual(result["planner_model"], "same-model")

    def test_two_same_model_repairs_complete_before_fallback(self) -> None:
        invalid_202 = self.response([17] * 10 + [16] * 2)
        invalid_121 = self.response([11] + [10] * 11)
        repaired_111 = self.response([9, 10, 10, 10, 9, 9, 9, 9, 9, 9, 9, 9])
        generate_content = Mock(
            side_effect=[invalid_202, invalid_121, invalid_121, repaired_111]
        )
        client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
        fake_modules = self.fake_google_modules(client)

        with tempfile.TemporaryDirectory() as output_dir, \
             patch.dict(sys.modules, fake_modules), \
             patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}), \
             patch.object(planner, "FALLBACK_PLANNER_MODEL", "fallback-model"), \
             patch.object(planner, "ADDITIONAL_FALLBACK_PLANNER_MODELS", ()):
            result = planner.generate_episode(
                "A technology history",
                Path(output_dir),
                scene_count=12,
                api_key="test-api-key-123",
                primary_model="same-model",
            )

        models = [call.kwargs["model"] for call in generate_content.call_args_list]
        self.assertEqual(models, ["same-model", "same-model", "same-model", "fallback-model"])
        self.assertEqual(result["narration_word_count"], 111)
        self.assertEqual(result["planner_model"], "fallback-model")


if __name__ == "__main__":
    unittest.main()
