"""No-camera tests shared by the Mac and Windows build jobs."""
import ast
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import build_release
from detector import DEFAULT_CONFIG, Detection, Detector, Face
import main


class DesktopPaths(unittest.TestCase):
    def test_native_preference_locations(self):
        with patch.object(main.sys, "platform", "win32"), patch.dict(os.environ, {"APPDATA": "C:/Users/Test/AppData/Roaming"}):
            self.assertEqual(main.app_data_dir(), Path("C:/Users/Test/AppData/Roaming/Screen Shield"))
        with patch.object(main.sys, "platform", "darwin"):
            self.assertEqual(main.app_data_dir(), Path.home() / "Library/Application Support/Screen Shield")

    def test_frozen_config_is_writable_and_model_is_bundled(self):
        for system in ("win32", "darwin"):
            with self.subTest(system=system), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                bundle, support = base / "bundle", base / "prefs"
                bundle.mkdir()
                (bundle / "face_landmarker.task").write_bytes(b"test fixture, not a real model")
                with patch.object(main.sys, "platform", system), patch.object(main.sys, "frozen", True, create=True), \
                     patch.object(main.sys, "_MEIPASS", str(bundle), create=True), \
                     patch.object(main, "app_data_dir", return_value=support), patch.dict(os.environ):
                    cfg = main.runtime_config()
                    self.assertTrue((support / "config.json").is_file())
                    self.assertFalse((bundle / "config.json").exists())
                    self.assertEqual(cfg["model_path"], str(bundle / "face_landmarker.task"))
                    # An explicit custom model is never replaced by the bundle.
                    custom = support / "custom.task"
                    values = dict(DEFAULT_CONFIG, model_path=str(custom))
                    (support / "config.json").write_text(json.dumps(values), encoding="utf-8")
                    self.assertEqual(main.runtime_config()["model_path"], str(custom))

    def test_windowed_streams_do_not_crash_libraries(self):
        with patch.object(main.sys, "stdout", None), patch.object(main.sys, "stderr", None):
            main.prepare_desktop_runtime()
            try:
                main.sys.stdout.write("no camera data")
                main.sys.stderr.flush()
            finally:
                main.sys.stdout.close()
                main.sys.stderr.close()

    def test_windows_permission_button(self):
        app = object.__new__(main.ScreenShield)
        with patch.object(main.sys, "platform", "win32"), patch.object(main.os, "startfile", create=True) as start:
            app.open_permissions()
            start.assert_called_once_with("ms-settings:privacy-webcam")

    def test_visible_controls_on_both_platforms(self):
        for system in ("win32", "darwin"):
            with self.subTest(system=system), patch.object(main.sys, "platform", system):
                app = SimpleNamespace(root=SimpleNamespace(protocol=lambda *a: None, after=lambda *a: None),
                    callback_error=lambda *a: None, request_quit=lambda *a: None,
                    create_control_window=unittest.mock.Mock(), start_hotkey=lambda: None,
                    start_tray=lambda: None, config={"start_enabled": False}, poll=lambda: None)
                main.ScreenShield.start(app)
                app.create_control_window.assert_called_once()


def face(index, width, center=.5, yaw=0):
    box = (center-width/2, .25, center+width/2, .6)
    return Face(index, tuple(int(v*640) for v in box), width, width*.35, yaw, 0, 100, box)


class DetectionRegression(unittest.TestCase):
    def test_owner_and_preview_colors_unchanged(self):
        detector = Detector(dict(DEFAULT_CONFIG), load_model=False, emit_transitions=False)
        observation = detector.process_observation([face(0, .18), face(1, .13, .8), face(2, .13, .2, 70)], 0)
        self.assertEqual(observation.owner_index, 0)
        self.assertEqual(observation.viewer_indices, (1,))
        self.assertEqual([main.model_face_annotation(f, observation)[0] for f in observation.faces],
                         ["#26ce75", "#f4515c", "#f4c344"])

    def test_unoccupied_owner_zone_and_retention(self):
        detector = Detector(dict(DEFAULT_CONFIG), load_model=False, emit_transitions=False)
        self.assertIsNone(detector.process_observation([face(0, .13)], 0).owner_index)
        self.assertEqual(detector.process_observation([face(0, .17)], .1).owner_index, 0)
        self.assertEqual(detector.process_observation([face(0, .145)], .2).owner_index, 0)
        self.assertIsNone(detector.process_observation([face(0, .13)], .3).owner_index)

    def test_preview_does_not_cover_even_fail_closed(self):
        class Overlay:
            def __init__(self, *args):
                self.show = unittest.mock.Mock()
            def is_visible(self): return False
            def is_snoozed(self): return False
            def hide(self): pass
        with patch.object(main, "Overlay", Overlay):
            root = SimpleNamespace(after=lambda *a: None)
            app = main.ScreenShield(root, dict(DEFAULT_CONFIG, fail_closed=True))
            app.phase, app.state, app.feed_lost = "enabled", "INTRUDER", True
            app.model_view = object()
            app.poll()
            app.overlay.show.assert_not_called()
            app.model_view = None
            app.poll()
            app.overlay.show.assert_called_once()
            app.close()

    def test_worker_releases_camera_and_model(self):
        stop, requested = threading.Event(), threading.Event()
        requested.set()
        packets, events = queue.Queue(maxsize=1), queue.Queue()
        camera = SimpleNamespace(isOpened=lambda: True, set=lambda *a: None,
            read=lambda: (True, np.zeros((20, 30, 3), dtype=np.uint8)), release=unittest.mock.Mock())
        fake = SimpleNamespace(cv2=SimpleNamespace(VideoCapture=lambda *a: camera,
            CAP_PROP_FRAME_WIDTH=1, CAP_PROP_FRAME_HEIGHT=2, CAP_PROP_FPS=3),
            last_detection=Detection(False, False, "safe", (), None, ()),
            process_frame=lambda frame: "SAFE", close=unittest.mock.Mock())
        with patch.object(main, "Detector", return_value=fake):
            worker = threading.Thread(target=main.detector_loop,
                args=(dict(DEFAULT_CONFIG, process_fps=120), stop, events, 4, None, requested, packets))
            worker.start()
            try:
                generation, _, _ = packets.get(timeout=3)
                self.assertEqual(generation, 4)
            finally:
                stop.set()
                worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            camera.release.assert_called_once()
            fake.close.assert_called_once()


class ReleaseBuild(unittest.TestCase):
    def test_native_build_targets(self):
        self.assertEqual(build_release.target_platform("win32", "AMD64"), "windows-x64")
        self.assertEqual(build_release.target_platform("darwin", "arm64"), "macOS-arm64")
        with self.assertRaises(ValueError):
            build_release.target_platform("linux", "x86_64")

    def test_each_spec_collects_native_backends_and_resources(self):
        for target in ("windows-x64", "macOS-arm64"):
            spec = build_release.spec_text(Path("/project"), Path("/model.task"), Path("/icon"), Path("/notices"), target)
            ast.parse(spec)
            self.assertIn("policies.json", spec)
            self.assertIn("model.task", spec)
            self.assertIn("mss.windows" if target == "windows-x64" else "mss.darwin", spec)
            self.assertIn("pystray._win32" if target == "windows-x64" else "BUNDLE(", spec)


if __name__ == "__main__":
    unittest.main()
