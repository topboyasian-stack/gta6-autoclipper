import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pipeline.pip_reassembly import (
    ReassemblyError,
    _scene_clips,
    reassemble_existing_project,
)


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", *args], check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "FFmpeg is required for media integration tests")
class PipReassemblyTests(unittest.TestCase):
    def make_video(self, path, *, with_audio=True, color="red", seconds="0.8"):
        path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            "-f", "lavfi", "-i",
            f"color=c={color}:s=180x320:r=24:d={seconds}",
        ]
        if with_audio:
            command += [
                "-f", "lavfi", "-i",
                f"sine=frequency=440:sample_rate=48000:duration={seconds}",
                "-shortest", "-c:a", "aac",
            ]
        command += [
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-t", seconds, str(path),
        ]
        _ffmpeg(*command)

    def test_scene_discovery_orders_numerically_and_detects_gaps(self):
        with tempfile.TemporaryDirectory() as temp:
            clips = Path(temp)
            (clips / "scene_01.mp4").write_bytes(b"x")
            (clips / "scene_02.mp4").write_bytes(b"x")
            found = _scene_clips(clips, 2)
            self.assertEqual([p.name for p in found], ["scene_01.mp4", "scene_02.mp4"])
            (clips / "scene_04.mp4").write_bytes(b"x")
            with self.assertRaisesRegex(ReassemblyError, "unexpected 04"):
                _scene_clips(clips, 2)

    def test_scene_discovery_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as temp:
            clips = Path(temp)
            (clips / "scene_01.mp4").write_bytes(b"x")
            (clips / "scene_01_copy.mp4").write_bytes(b"x")
            with self.assertRaisesRegex(ReassemblyError, "Duplicate scene numbers"):
                _scene_clips(clips, 1)

    def test_reassembly_preserves_sources_and_creates_caption_free_vertical_video(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            clips = project / "flow_clips"
            self.make_video(clips / "scene_01.mp4", color="red")
            self.make_video(clips / "scene_02.mp4", color="blue")
            (project / "episode.json").write_text(
                json.dumps({"scenes": [{"narration": "one"}, {"narration": "two"}]}),
                encoding="utf-8",
            )

            report = reassemble_existing_project(
                "20261203_test_EP01_project", project, width=180, height=320, fps=24
            )

            final_path = Path(report["output"])
            self.assertTrue(final_path.is_file())
            self.assertEqual(report["captions"], "off")
            self.assertEqual(report["scene_count"], 2)
            self.assertFalse(report["source_files_modified"])
            self.assertTrue(report["audio_stream_present"])
            self.assertEqual(report["resolution"], "180x320")
            self.assertEqual(len(list(clips.glob("scene_*.mp4"))), 2)
            self.assertTrue(Path(report["report_path"]).is_file())

    def test_saved_legacy_narration_takes_precedence_over_clip_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            self.make_video(project / "flow_clips" / "scene_01.mp4", with_audio=True)
            audio = project / "audio" / "scene_01.wav"
            audio.parent.mkdir(parents=True)
            _ffmpeg(
                "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=0.8",
                "-c:a", "pcm_s16le", str(audio),
            )
            (project / "audio" / "narration_manifest.json").write_text(
                json.dumps({
                    "audio_pipeline_version": 5,
                    "source": "edge_tts",
                    "scenes": [{"scene_number": 1, "audio_wav": str(audio)}],
                }),
                encoding="utf-8",
            )
            (project / "episode.json").write_text(
                json.dumps({"scenes": [{"narration": "one"}]}), encoding="utf-8"
            )
            report = reassemble_existing_project(
                "20261203_test_EP01_project", project, width=180, height=320
            )
            self.assertEqual(report["source_inventory"][0]["audio_source"], "saved_narration")
            self.assertTrue(Path(report["output"]).is_file())

    def test_flow_native_manifest_keeps_embedded_flow_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            self.make_video(project / "flow_clips" / "scene_01.mp4", with_audio=True)
            audio = project / "audio" / "scene_01.wav"
            audio.parent.mkdir(parents=True)
            _ffmpeg(
                "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=0.8",
                "-c:a", "pcm_s16le", str(audio),
            )
            (project / "audio" / "narration_manifest.json").write_text(
                json.dumps({
                    "audio_pipeline_version": "flow-native-v1",
                    "source": "google_flow_native_audio",
                    "scenes": [{"scene_number": 1, "audio_wav": str(audio)}],
                }),
                encoding="utf-8",
            )
            (project / "episode.json").write_text(
                json.dumps({"scenes": [{"narration": "one"}]}), encoding="utf-8"
            )
            report = reassemble_existing_project(
                "20261203_test_EP01_project", project, width=180, height=320
            )
            self.assertEqual(report["source_inventory"][0]["audio_source"], "embedded")
            self.assertTrue(Path(report["output"]).is_file())

    def test_missing_audio_blocks_reassembly_unless_intentionally_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            self.make_video(project / "flow_clips" / "scene_01.mp4", with_audio=False)
            (project / "episode.json").write_text(
                json.dumps({"scenes": [{"narration": "one"}]}), encoding="utf-8"
            )
            with self.assertRaisesRegex(ReassemblyError, "No embedded or saved narration"):
                reassemble_existing_project("20261203_test_EP01_project", project,
                                            width=180, height=320)

    def test_saved_audio_file_is_used_when_flow_clip_is_silent(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            self.make_video(project / "flow_clips" / "scene_01.mp4", with_audio=False)
            audio = project / "audio" / "scene_01.wav"
            audio.parent.mkdir(parents=True)
            _ffmpeg(
                "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=0.8",
                "-c:a", "pcm_s16le", str(audio),
            )
            (project / "episode.json").write_text(
                json.dumps({"scenes": [{"narration": "one"}]}), encoding="utf-8"
            )
            report = reassemble_existing_project(
                "20261203_test_EP01_project", project, width=180, height=320
            )
            self.assertTrue(Path(report["output"]).is_file())
            self.assertEqual(report["source_inventory"][0]["audio_source"], "saved_narration")


if __name__ == "__main__":
    unittest.main()
