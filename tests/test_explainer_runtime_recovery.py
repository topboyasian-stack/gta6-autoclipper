"""Runtime regression tests for Pip episode recovery and Gemini key resolution."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "Explainer_Shorts_Studio_6.ipynb"


def load_notebook_runtime_helpers():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    runner = next(
        cell for cell in notebook["cells"]
        if cell.get("cell_type") == "code" and cell.get("id") == "explainer-studio-runner"
    )
    source = runner.get("source", "")
    source = "".join(source) if isinstance(source, list) else source
    tree = ast.parse(source, filename=f"{NOTEBOOK}:explainer-studio-runner")

    wanted_functions = {
        "normalize_secret_value", "read_gemini_key_from_env_file", "resolve_gemini_api_key",
        "normalize_topic", "domain_for_episode", "topic_for_episode",
        "is_legacy_episode_two", "retire_legacy_episode_two_entries",
        "refresh_ledger_cursor", "load_or_init_ledger", "recover_unlogged_projects",
        "infer_topic_from_project_id", "topic_terms", "topics_are_similar",
        "resolve_episode_plan", "record_ledger_entry",
    }
    wanted_assignments = {
        "DOMAIN_ROTATION", "SERIES_QUEUE",
        "LEGACY_EPISODE_TWO_PROJECT_PREFIX", "LEGACY_EPISODE_TWO_TOPIC_MARKERS",
    }
    selected = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted_functions:
            selected.append(node)
        elif isinstance(node, ast.Assign):
            names = {
                target.id for target in node.targets
                if isinstance(target, ast.Name)
            }
            if names & wanted_assignments:
                selected.append(node)

    namespace = {
        "Path": Path, "json": json, "os": os, "re": re, "shutil": shutil,
        "time": time, "print": print, "TOPIC_API_KEY": "",
    }
    module = ast.Module(body=selected, type_ignores=[])
    exec(compile(module, str(NOTEBOOK), "exec"), namespace)
    namespace["make_project_id"] = lambda topic_text, resume_id: re.sub(
        r"[^a-zA-Z0-9]+", "_", str(topic_text).strip()
    )[:90]
    def no_gemini_key(api_key, ep_num, ledger):
        raise RuntimeError("Gemini key intentionally absent in this unit test.")
    namespace["generate_next_topic_with_gemini"] = no_gemini_key
    return namespace, source


class EmptySecretStore:
    def get(self, key):
        return ""


class FixedSecretStore:
    def __init__(self, value):
        self.value = value

    def get(self, key):
        return self.value


class ExplainerEpisodeRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime, cls.source = load_notebook_runtime_helpers()

    def test_blank_resume_retires_episode_two_and_selects_episode_three_technology(self):
        ledger = {
            "next_episode_number": 2,
            "episodes": [
                {
                    "episode_number": 1,
                    "project_id": "legacy_EP01",
                    "topic": "Legacy episode one",
                    "status": "completed",
                },
                {
                    "episode_number": 2,
                    "project_id": "20261128_114151_explainer_2d_EP02_legacy_money",
                    "topic": "Why getting a raise still leaves most people broke: lifestyle creep and the leaky bucket trap.",
                    "status": "awaiting_visuals",
                },
            ],
        }
        episode_number, topic, project_id = self.runtime["resolve_episode_plan"]("auto", "", ledger)
        ep2 = next(item for item in ledger["episodes"] if item["episode_number"] == 2)
        self.assertEqual(episode_number, 3)
        self.assertTrue(topic.startswith("Technology:"))
        self.assertEqual(ep2["status"], "skipped")
        self.assertTrue(ep2["legacy_episode_retired"])
        self.assertEqual(ledger["next_episode_number"], 3)
        self.assertIn("EP03", project_id)

    def test_load_or_init_ledger_retires_pending_episode_two_and_advances_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "episode_ledger.json"
            ledger_path.write_text(json.dumps({
                "next_episode_number": 2,
                "episodes": [{
                    "episode_number": 2,
                    "project_id": "20261128_114151_explainer_2d_EP02_legacy",
                    "topic": "Why getting a raise still leaves most people broke",
                    "status": "planned",
                }],
            }), encoding="utf-8")
            ledger = self.runtime["load_or_init_ledger"](ledger_path)
            self.assertEqual(ledger["episodes"][0]["status"], "skipped")
            self.assertEqual(ledger["episodes"][0]["episode_number"], 2)
            self.assertEqual(ledger["next_episode_number"], 3)

    def test_unlogged_episode_two_folder_is_retired_without_touching_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_id = "20261128_114151_explainer_2d_EP02_rendered_legacy"
            project = root / project_id
            final_video = project / "explainer_2d" / "assembled" / "final_explainer_short.mp4"
            final_video.parent.mkdir(parents=True)
            final_video.write_bytes(b"existing-render-do-not-delete")
            extra_asset = project / "explainer_2d" / "frames" / "scene_01.png"
            extra_asset.parent.mkdir(parents=True)
            extra_asset.write_bytes(b"existing-frame-do-not-delete")

            ledger = {"episodes": [], "next_episode_number": 2}
            self.runtime["recover_unlogged_projects"](ledger, [root])

            recovered = next(item for item in ledger["episodes"] if item["project_id"] == project_id)
            self.assertEqual(recovered["episode_number"], 2)
            self.assertEqual(recovered["status"], "skipped")
            self.assertTrue(final_video.is_file())
            self.assertTrue(extra_asset.is_file())
            self.assertEqual(final_video.read_bytes(), b"existing-render-do-not-delete")
            self.assertEqual(extra_asset.read_bytes(), b"existing-frame-do-not-delete")
            self.assertEqual(ledger["next_episode_number"], 3)

    def test_legacy_money_topic_is_retired_even_when_project_id_is_different(self):
        ledger = {
            "episodes": [{
                "episode_number": 7,
                "project_id": "mislabelled_old_episode",
                "topic": "Why getting a raise still leaves most people broke",
                "status": "planned",
            }]
        }
        self.runtime["refresh_ledger_cursor"](ledger)
        self.assertEqual(ledger["episodes"][0]["status"], "skipped")
        self.assertEqual(ledger["next_episode_number"], 3)


class GeminiKeyResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime, cls.source = load_notebook_runtime_helpers()

    def test_empty_colab_secret_does_not_overwrite_existing_environment_key(self):
        env = {"GEMINI_API_KEY": "  'environment-secret-value'  "}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            resolved = self.runtime["resolve_gemini_api_key"](
                secret_store=EmptySecretStore(),
                environ=env,
                dotenv_paths=(),
            )
        self.assertEqual(resolved, "environment-secret-value")
        self.assertEqual(env["GEMINI_API_KEY"], "  'environment-secret-value'  ")
        self.assertNotIn("environment-secret-value", output.getvalue())
        self.assertIn("environment variable", output.getvalue())

    def test_empty_colab_secret_falls_back_to_each_dotenv_path_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "first.env"
            second = Path(tmp) / "second.env"
            first.write_text("OTHER_KEY=ignore-me\n", encoding="utf-8")
            second.write_text("export GEMINI_API_KEY = \"  file-secret-value  \"\n", encoding="utf-8")
            env = {}
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                resolved = self.runtime["resolve_gemini_api_key"](
                    secret_store=EmptySecretStore(),
                    environ=env,
                    dotenv_paths=(first, second),
                )
            self.assertEqual(resolved, "file-secret-value")
            self.assertEqual(env["GEMINI_API_KEY"], "file-secret-value")
            self.assertIn(str(second), output.getvalue())
            self.assertNotIn("file-secret-value", output.getvalue())

    def test_nonempty_colab_secret_wins_without_erasing_environment(self):
        env = {"GEMINI_API_KEY": "environment-value"}
        resolved = self.runtime["resolve_gemini_api_key"](
            secret_store=FixedSecretStore("  'colab-secret-value'  "),
            environ=env,
            dotenv_paths=(),
        )
        self.assertEqual(resolved, "colab-secret-value")
        self.assertEqual(env["GEMINI_API_KEY"], "environment-value")

    def test_notebook_checks_all_requested_dotenv_locations(self):
        self.assertIn('Path("/content/gta6-autoclipper/.env")', self.source)
        self.assertIn('Path("/content/.env")', self.source)
        self.assertIn('Path("/content/drive/MyDrive/GTA6_AutoClipper/.env")', self.source)
        self.assertIn('RESUME_PROJECT_ID = "20261130_130000_explainer_2d_EP04_How_the_shipping_container_quietly_rewired_ports_ships_trucks_and_cities"', self.source)


if __name__ == "__main__":
    unittest.main()
