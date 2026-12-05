"""Regression tests for integer scene-duration estimates in the episode planner."""
from __future__ import annotations

import importlib.util
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PLANNER_PATH = ROOT / "pipeline" / "01_planner.py"
_SPEC = importlib.util.spec_from_file_location("mystery_planner_duration_test", PLANNER_PATH)
assert _SPEC is not None and _SPEC.loader is not None
planner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(planner)


def valid_episode_payload(duration=3.5):
    scene_narrations = [
        "I show you how this small wooden mouse changed the way we work."
        for _ in range(12)
    ]
    scenes = []
    for number, narration in enumerate(scene_narrations, start=1):
        scenes.append({
            "scene_number": number,
            "duration_seconds": duration,
            "scene_title": f"Mouse evolution scene {number}",
            "narration": narration,
            "start_frame_prompt": (
                "Vertical hand-drawn illustration of Pip walking across a busy computer workshop "
                "with foreground tools, active workers, and shelves in the background."
            ),
            "motion_prompt": (
                "Pip walks forward and points to the mouse while workers move behind him."
            ),
            "camera_motion": "Slow tracking shot",
            "sound_effects": [],
            "character_ids": ["pip"],
            "continuity_notes": "Keep Pip's clothes and workshop layout consistent.",
        })
    return {
        "title": "How the Computer Mouse Changed",
        "logline": "A tiny wooden device reshaped how people interact with computers.",
        "topic": "How the computer mouse evolved from a wooden block into an invisible gesture.",
        "target_audience": "General audience",
        "synopsis": (
            "Follow the mouse from a clumsy wooden prototype through optical tracking and touch interfaces "
            "to gestures that often leave no visible device behind."
        ),
        "visual_style": (
            "Warm parchment, hand-drawn ink, soft watercolor, muted earth tones, and a busy physical world."
        ),
        "narration_script": " ".join(scene_narrations),
        "characters": [{
            "character_id": "pip",
            "name": "Pip",
            "visual_description": (
                "A round white-headed stick figure in a terracotta hoodie and dark slate trousers."
            ),
            "continuity_anchors": ["round white head", "terracotta hoodie"],
            "reference_image_prompt": (
                "Full-body consistent reference of Pip, a stick figure with a round white head, "
                "terracotta hoodie, and dark slate trousers."
            ),
        }],
        "scenes": scenes,
        "thumbnail_prompts": [
            {
                "variant": variant,
                "concept": f"Computer mouse evolution concept {variant}",
                "image_prompt": (
                    "Bold readable illustration comparing a wooden computer mouse with a modern gesture, "
                    "warm parchment background, high contrast, no logos."
                ),
                "title_text": f"Mouse {variant}",
            }
            for variant in ("A", "B", "C")
        ],
        "content_notes": [],
    }


class PlannerDurationContractTests(unittest.TestCase):
    def test_planner_module_exposes_regex_to_explainer_validation(self):
        self.assertTrue(hasattr(planner, "re"))
        scene_lines = [
            "I show you this mouse, and we trace changes today."
        ] * 4 + [
            "I show you this mouse, and we trace changes."
        ] * 8
        candidate = SimpleNamespace(scenes=[
            SimpleNamespace(narration=line) for line in scene_lines
        ])
        planner._validate_explainer_narration(candidate, expected_scene_count=12)

    def test_oversized_explainer_is_rejected_before_audio_generation(self):
        candidate = SimpleNamespace(scenes=[
            SimpleNamespace(
                narration="I show you how the wooden mouse changes the way we use computers every day"
            )
            for _ in range(12)
        ])
        with self.assertRaisesRegex(ValueError, "total is 180 words"):
            planner._validate_explainer_narration(candidate, expected_scene_count=12)

    def test_eighteen_scene_explainer_uses_expanded_word_budget(self):
        narration = "I show you how devices can change the way we work."
        candidate = SimpleNamespace(scenes=[
            SimpleNamespace(narration=narration) for _ in range(18)
        ])
        # 18 x 11 words = 198: above the preferred 150–190 target, but
        # inside EP06's hard 140–200 acceptance range.
        planner._validate_explainer_narration(candidate, expected_scene_count=18)
        self.assertEqual(sum(planner._narration_word_counts(candidate)), 198)

    def test_eighteen_scene_prompt_does_not_reuse_twelve_scene_word_budget(self):
        with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}):
            prompt = planner._make_prompt("Why airplane windows have tiny holes", 18)
        self.assertIn("hard acceptance gate is 140–200 words", prompt)
        self.assertIn("aim for 150–190 words total (preferred)", prompt)
        self.assertNotIn("never exceed 120 words under any circumstance", prompt)

    def test_explainer_validator_checks_the_requested_scene_count(self):
        candidate = SimpleNamespace(scenes=[
            SimpleNamespace(narration="I show you this mouse, and we trace change.")
            for _ in range(12)
        ])
        with self.assertRaisesRegex(ValueError, "requires exactly 11 scenes"):
            planner._validate_explainer_narration(candidate, expected_scene_count=11)

    def test_explainer_validation_reports_missing_host_pronouns_without_name_error(self):
        candidate = SimpleNamespace(scenes=[
            SimpleNamespace(narration="The device changed the way people interact.")
        ])
        with self.assertRaisesRegex(ValueError, "missing required Pip host language: i, we, you"):
            planner._validate_explainer_narration(candidate)

    def test_explainer_prompt_uses_schema_compatible_integer_beat(self):
        with patch.dict(os.environ, {"MYSTERY_PLANNER_PROFILE": "pip_pattern_explainer"}):
            prompt = planner._make_prompt("How the computer mouse evolved", 12)

        self.assertIn("approximately 4-second beat", prompt)
        self.assertIn('"duration_seconds": 4', prompt)
        self.assertIn("whole-number integer from 4 through 10", prompt)
        self.assertNotIn("3.5-second beat", prompt)

    def test_fractional_model_durations_are_rounded_before_validation(self):
        response = SimpleNamespace(text=json.dumps(valid_episode_payload(3.5)))
        package = planner._episode_from_response(response)
        self.assertEqual(len(package.scenes), 12)
        self.assertEqual([scene.duration_seconds for scene in package.scenes], [4] * 12)

    def test_out_of_range_numeric_durations_are_bounded_to_schema(self):
        payload, changed = planner._normalize_scene_duration_estimates({
            "scenes": [
                {"duration_seconds": 2},
                {"duration_seconds": 11},
                {"duration_seconds": 6.0},
            ]
        })
        self.assertTrue(changed)
        self.assertEqual(
            [scene["duration_seconds"] for scene in payload["scenes"]],
            [4, 10, 6],
        )


if __name__ == "__main__":
    unittest.main()
