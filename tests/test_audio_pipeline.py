import asyncio
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_audio_module():
    path = ROOT / "pipeline" / "03_audio.py"
    spec = importlib.util.spec_from_file_location("test_mystery_audio_stage", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not import pipeline/03_audio.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AudioPipelineTests(unittest.TestCase):
    def setUp(self):
        self.audio = load_audio_module()

    def test_scene_duration_guard_rejects_implausibly_fast_partial_audio(self):
        self.assertAlmostEqual(
            self.audio._minimum_scene_audio_seconds("one two three four five six seven eight nine"),
            9 * 60.0 / self.audio.MAX_PLAUSIBLE_SCENE_WPM - 0.15,
        )
        with patch.object(self.audio, "_duration", return_value=1.79):
            self.assertFalse(
                self.audio._scene_audio_duration_is_plausible(
                    Path("scene_001.wav"), "one two three four five six seven eight nine"
                )
            )
        with patch.object(self.audio, "_duration", return_value=2.31):
            self.assertTrue(
                self.audio._scene_audio_duration_is_plausible(
                    Path("scene_001.wav"), "I want you to notice this box before ships."
                )
            )
        with patch.object(self.audio, "_duration", return_value=2.90):
            self.assertTrue(
                self.audio._scene_audio_duration_is_plausible(
                    Path("scene_001.wav"), "one two three four five six seven eight nine"
                )
            )

    def test_same_rate_scene_pace_failure_is_not_retried_three_times(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "episode.json").write_text(
                json.dumps({
                    "scenes": [{
                        "scene_number": 1,
                        "narration": "I want you to notice this box before ships.",
                    }]
                }),
                encoding="utf-8",
            )
            synth_calls = []

            async def fake_synthesize(text, target_mp3, voice):
                synth_calls.append((text, voice))
                target_mp3.write_bytes(b"valid-mp3-data" * 40)

            def fake_run(command):
                Path(command[-1]).write_bytes(b"valid-wav-data" * 40)

            with (
                patch.object(self.audio, "_synthesize", side_effect=fake_synthesize),
                patch.object(self.audio, "_run_async_safely", side_effect=lambda coro: asyncio.run(coro)),
                patch.object(self.audio, "_run", side_effect=fake_run),
                patch.object(self.audio, "_duration", return_value=1.89),
                patch.object(self.audio, "_has_audio_stream", side_effect=lambda path: path.is_file() and path.stat().st_size > 256),
                patch.object(self.audio.shutil, "which", return_value="/usr/bin/ffmpeg"),
            ):
                with self.assertRaisesRegex(RuntimeError, "repeated same-rate TTS request was not made"):
                    self.audio.generate_audio_and_subtitles(
                        output,
                        voice="en-US-AndrewMultilingualNeural",
                        make_subtitles=False,
                    )

            self.assertEqual(len(synth_calls), 1)
            self.assertFalse((output / "audio" / "scene_001.mp3").exists())
            self.assertFalse((output / "audio" / "scene_001.wav").exists())

    def test_v4_cached_mp3_is_reprocessed_with_safe_filter_without_tts(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            audio_dir = output / "audio"
            audio_dir.mkdir()
            narration = "I want you to notice this box before ships."
            (output / "episode.json").write_text(
                json.dumps({"scenes": [{"scene_number": 1, "narration": narration}]}),
                encoding="utf-8",
            )
            mp3_path = audio_dir / "scene_001.mp3"
            wav_path = audio_dir / "scene_001.wav"
            mp3_path.write_bytes(b"valid-mp3-data" * 40)
            wav_path.write_bytes(b"old-wav-data" * 40)
            manifest = {
                "voice": "en-US-AndrewMultilingualNeural",
                "voice_provider": "Edge TTS",
                "audio_pipeline_version": 4,
                "tts_rate": self.audio.TTS_RATE,
                "scene_pause_seconds": 0.08,
                "scenes": [{
                    "scene_number": 1,
                    "audio_mp3": str(mp3_path),
                    "audio_wav": str(wav_path),
                    "duration_seconds": 2.04,
                    "voice": "en-US-AndrewMultilingualNeural",
                    "narration_text": narration,
                    "narration_text_sha256": __import__("hashlib").sha256(narration.encode("utf-8")).hexdigest(),
                    "audio_pipeline_version": 4,
                    "tts_rate": self.audio.TTS_RATE,
                    "tail_silence_trimmed": True,
                }],
            }
            (audio_dir / "narration_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            synthesize = AsyncMock()
            def fake_run(command):
                Path(command[-1]).write_bytes(b"rebuilt-safe-wav-data" * 30)
            def has_audio_stream(path):
                return path.is_file() and path.stat().st_size > 256

            with (
                patch.object(self.audio, "_synthesize", new=synthesize),
                patch.object(self.audio, "_run", side_effect=fake_run),
                patch.object(self.audio, "_duration", return_value=2.31),
                patch.object(self.audio, "_has_audio_stream", side_effect=has_audio_stream),
            ):
                result = self.audio.generate_audio_and_subtitles(
                    output, voice="en-US-AndrewMultilingualNeural", make_subtitles=False,
                    scene_pause_seconds=0.08,
                )

            synthesize.assert_not_awaited()
            self.assertEqual(result["regenerated_audio_scenes"], ["scene_001"])
            self.assertEqual(result["reused_audio_scenes"], [])
            refreshed = json.loads((audio_dir / "narration_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(refreshed["audio_pipeline_version"], 5)
            self.assertEqual(refreshed["scenes"][0]["audio_pipeline_version"], 5)

    def test_synthesize_retries_no_audio_received_and_atomically_saves_audio(self):
        self.assertEqual(self.audio.AUDIO_PIPELINE_VERSION, 5)
        class NoAudioReceived(Exception):
            pass

        attempts = []
        tts_options = []

        class FakeCommunicate:
            def __init__(self, text, voice, rate, pitch):
                self.text = text
                self.voice = voice
                tts_options.append((rate, pitch))

            async def save(self, path):
                attempts.append((self.text, self.voice))
                if len(attempts) == 1:
                    raise NoAudioReceived("No audio was received.")
                Path(path).write_bytes(b"valid-mp3-data" * 40)

        fake_edge_tts = ModuleType("edge_tts")
        fake_edge_tts.Communicate = FakeCommunicate

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "scene_001.mp3"
            with (
                patch.dict("sys.modules", {"edge_tts": fake_edge_tts}),
                patch.object(self.audio, "_has_audio_stream", return_value=True),
                patch.object(self.audio.asyncio, "sleep", new_callable=AsyncMock) as sleep,
            ):
                asyncio.run(self.audio._synthesize(
                    "A stable narration.", target, "en-US-AndrewMultilingualNeural"
                ))

            self.assertEqual(len(attempts), 2)
            self.assertEqual(tts_options[0], (self.audio.TTS_RATE, "+0Hz"))
            self.assertEqual(target.read_bytes(), b"valid-mp3-data" * 40)
            self.assertFalse((Path(directory) / ".scene_001.pending.mp3").exists())
            sleep.assert_awaited_once_with(self.audio.TTS_RETRY_BASE_DELAY_SECONDS)

    def test_synthesize_does_not_retry_non_transient_request_errors(self):
        attempts = []

        class FakeCommunicate:
            def __init__(self, **kwargs):
                pass

            async def save(self, path):
                attempts.append(path)
                raise ValueError("Invalid voice identifier")

        fake_edge_tts = ModuleType("edge_tts")
        fake_edge_tts.Communicate = FakeCommunicate

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "scene_001.mp3"
            previous_recording = b"previous-valid-recording" * 40
            target.write_bytes(previous_recording)
            with patch.dict("sys.modules", {"edge_tts": fake_edge_tts}):
                with self.assertRaisesRegex(ValueError, "Invalid voice identifier"):
                    asyncio.run(self.audio._synthesize(
                        "Narration.", target, "not-a-voice"
                    ))

            self.assertEqual(len(attempts), 1)
            self.assertEqual(target.read_bytes(), previous_recording)
            self.assertFalse((Path(directory) / ".scene_001.pending.mp3").exists())

    def test_completed_scenes_are_checkpointed_and_reused_after_later_scene_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "episode.json").write_text(
                json.dumps({
                    "scenes": [
                        {"scene_number": 1, "narration": "First completed scene."},
                        {"scene_number": 2, "narration": "Second scene that fails once."},
                    ]
                }),
                encoding="utf-8",
            )

            synth_calls = []
            fail_second_scene = {"value": True}

            async def fake_synthesize(text, target_mp3, voice):
                synth_calls.append(text)
                if text.startswith("Second") and fail_second_scene["value"]:
                    fail_second_scene["value"] = False
                    raise RuntimeError("simulated interruption after scene one")
                target_mp3.write_bytes(b"valid-mp3-data" * 40)

            def fake_run(command):
                Path(command[-1]).write_bytes(b"valid-wav-data" * 40)

            def has_audio_stream(path):
                return path.is_file() and path.stat().st_size > 256

            with (
                patch.object(self.audio, "_synthesize", side_effect=fake_synthesize),
                patch.object(self.audio, "_run_async_safely", side_effect=lambda coro: asyncio.run(coro)),
                patch.object(self.audio, "_run", side_effect=fake_run),
                patch.object(self.audio, "_duration", return_value=1.60),
                patch.object(self.audio, "_has_audio_stream", side_effect=has_audio_stream),
            ):
                with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
                    self.audio.generate_audio_and_subtitles(
                        output, voice="en-US-AndrewMultilingualNeural", make_subtitles=False
                    )

                manifest_path = output / "audio" / "narration_manifest.json"
                partial_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    [item["scene_number"] for item in partial_manifest["scenes"]],
                    [1],
                )

                synth_calls.clear()
                result = self.audio.generate_audio_and_subtitles(
                    output, voice="en-US-AndrewMultilingualNeural", make_subtitles=False
                )

            self.assertEqual(synth_calls, ["Second scene that fails once."])
            self.assertEqual(result["reused_audio_scenes"], ["scene_001"])
            self.assertEqual(result["regenerated_audio_scenes"], ["scene_002"])
            final_manifest = json.loads(
                (output / "audio" / "narration_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                [item["scene_number"] for item in final_manifest["scenes"]],
                [1, 2],
            )
            self.assertEqual(final_manifest["audio_pipeline_version"], 5)
            self.assertEqual(final_manifest["tts_rate"], self.audio.TTS_RATE)
            self.assertTrue(all(item["tts_rate"] == self.audio.TTS_RATE for item in final_manifest["scenes"]))


if __name__ == "__main__":
    unittest.main()
