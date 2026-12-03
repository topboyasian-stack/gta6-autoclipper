from __future__ import annotations
import hashlib, shutil, subprocess, tempfile, unittest, zipfile
from pathlib import Path
from pipeline.pip_drive_bridge import create_review_bundle, scene_number_from_filename, scan_scene_clips

class PipDriveBridgeTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(scene_number_from_filename("scene_01.mp4"), 1)
        self.assertEqual(scene_number_from_filename("scene-12_take2.mov"), 12)
        self.assertEqual(scene_number_from_filename("scene_01 (1).mp4"), 1)
        self.assertIsNone(scene_number_from_filename("scene_intro.mp4"))
        self.assertIsNone(scene_number_from_filename("final_explainer_short.mp4"))
        self.assertIsNone(scene_number_from_filename("scene_01_notes.txt"))

    def test_inventory_is_read_only_and_finds_gaps_and_duplicates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "flow_clips"
            root.mkdir()
            paths = [root / "scene_01.mp4", root / "scene_01_take2.mp4", root / "scene_03.mp4", root / "music.mp4"]
            for path in paths: path.write_bytes(b"fixture-source-bytes")
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            def fake_probe(path):
                return {"duration_seconds": 4.2, "width": 1080, "height": 1920, "video_codec": "h264", "has_audio": path.name != "scene_03.mp4"}
            result = scan_scene_clips(root, expected_scene_count=3, probe=fake_probe)
            self.assertEqual(result["status"], "REVIEW_REQUIRED")
            self.assertEqual(result["missing_scenes"], [2])
            self.assertEqual(result["duplicate_scenes"], [1])
            self.assertEqual(result["unexpected_scenes"], [])
            self.assertEqual(result["valid_clip_count"], 3)
            self.assertEqual({p.name: p.read_bytes() for p in root.iterdir()}, before)
            self.assertTrue(all("sha256" in row for row in result["clips"]))

    def test_corrupt_media_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "scene_02.mp4").write_bytes(b"not-a-video")
            def fail_probe(_path): raise ValueError("bad media")
            result = scan_scene_clips(root, expected_scene_count=2, probe=fail_probe)
            self.assertEqual(result["invalid_clip_count"], 1)
            self.assertEqual(result["clips"][0]["status"], "invalid")
            self.assertIn("bad media", result["clips"][0]["error"])
            self.assertEqual(result["missing_scenes"], [1, 2])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
    def test_bundle_does_not_change_originals_and_preserves_embedded_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); clips = root / "flow_clips"; clips.mkdir()
            with_audio = clips / "scene_01.mp4"; silent = clips / "scene_02.mp4"
            subprocess.run(["ffmpeg","-y","-f","lavfi","-i","color=c=red:s=360x640:d=1.5:r=15","-f","lavfi","-i","sine=frequency=440:duration=1.5","-shortest","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",str(with_audio)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["ffmpeg","-y","-f","lavfi","-i","color=c=blue:s=360x640:d=1.5:r=15","-c:v","libx264","-pix_fmt","yuv420p",str(silent)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in clips.iterdir()}
            reference = root / "episode.json"; reference.write_text('{"topic":"test"}', encoding="utf-8")
            result = create_review_bundle(project_id="test-project", clips_dir=clips, output_root=root / "review_output", expected_scene_count=2, reference_files=[reference])
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in clips.iterdir()}
            self.assertEqual(before, after)
            self.assertFalse(result["source_files_modified"])
            self.assertEqual(result["status"], "READY")
            for key in ("review_reel", "contact_sheet", "bundle_zip"):
                self.assertTrue(Path(result[key]).is_file())
                self.assertGreater(Path(result[key]).stat().st_size, 0)
            with zipfile.ZipFile(result["bundle_zip"]) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.endswith("references/episode.json") for name in names))
                self.assertTrue(any("scene_01" in name and name.endswith(".mp4") for name in names))

if __name__ == "__main__":
    unittest.main()
