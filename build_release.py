"""Build on the target OS; PyInstaller is a build-only requirement.

python build_release.py --model /path/to/face_landmarker.task
No runtime downloads; bundles model, policies, license notices and a shield icon.
"""
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

VERSION = "1.2.0"
MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"


def target_platform(system=None, machine=None):
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    if system == "win32" and machine in ("amd64", "x86_64"):
        return "windows-x64"
    if system == "darwin" and machine in ("arm64", "aarch64"):
        return "macOS-arm64"
    raise ValueError("Build on 64-bit Windows x64 or an Apple Silicon Mac; cross-compilation is not supported.")


def spec_text(root, model, icon, notices, target):
    mac = target == "macOS-arm64"
    hidden = (["mss.darwin", "pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput._util.darwin"]
              if mac else ["mss.windows", "pystray._win32", "pynput.keyboard._win32", "pynput.mouse._win32"])
    datas = [(str(model), "."), (str(root / "policies.json"), "."),
             (str(root / "LICENSE"), "."), (str(notices), ".")]
    text = f"""from PyInstaller.utils.hooks import collect_all
mp_data, mp_bins, mp_hidden = collect_all('mediapipe', filter_submodules=lambda name: '.test' not in name)
a = Analysis([{str(root / 'main.py')!r}], pathex=[{str(root)!r}],
    binaries=mp_bins, datas=mp_data + {datas!r},
    hiddenimports=mp_hidden + {hidden!r},
    hooksconfig={{'matplotlib': {{'backends': ['Agg']}}}},
    excludes={(['pystray'] if mac else []) + ['pytest', 'IPython', 'tensorflow', 'torch', 'jax']!r},
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='ScreenShield',
    icon={str(icon)!r}, console=False, argv_emulation=False, upx=False,
    manifest={None if mac else str(icon.parent / 'windows.manifest')!r},
    target_arch={'arm64' if mac else None!r}, codesign_identity=None)
coll = COLLECT(exe, a.binaries, a.datas, name='ScreenShield', upx=False)
"""
    if mac:
        text += f"""app = BUNDLE(coll, name='Screen Shield.app', icon={str(icon)!r},
    bundle_identifier='com.kabiranand.screenshield', version={VERSION!r},
    info_plist={{'CFBundleVersion': {VERSION!r}, 'CFBundleDisplayName': 'Screen Shield',
        'LSMinimumSystemVersion': '15.0', 'NSHighResolutionCapable': True,
        'NSCameraUsageDescription': 'Screen Shield uses your webcam locally to detect additional viewers. Video is never saved or uploaded.',
        'NSScreenCaptureUsageDescription': 'Screen Shield captures your primary display in memory to show a frozen blurred privacy cover.'}})
"""
    return text


def write_notices(path):
    sections = ["Screen Shield third-party distribution notices\n",
                "Python license: https://docs.python.org/3/license.html\n",
                "Face Landmarker model: https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker\n"]
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata.get("Name", "")):
        sections.append(f"\n=== {dist.metadata.get('Name')} {dist.version} ===\n")
        for item in dist.files or ():
            name = str(item).lower()
            if ".dist-info/" in name and any(word in name for word in ("license", "copying", "notice")):
                f = Path(dist.locate_file(item))
                if f.is_file():
                    sections.append(f.read_text(encoding="utf-8", errors="replace") + "\n")
    # Include the CPython license itself, not just a reference link.
    for f in [Path(sys.base_prefix) / "LICENSE.txt",
              Path(sys.base_prefix) / "Resources" / "English.lproj" / "License.rtf"]:
        if f.is_file():
            sections.append("\n=== CPython license ===\n" + f.read_text(encoding="utf-8", errors="replace"))
            break
    path.write_text("\n".join(sections), encoding="utf-8")


def clear_finder_metadata(app):
    """Clear build-only Finder metadata, preserving quarantine/provenance."""
    for name in ("com.apple.FinderInfo", "com.apple.ResourceFork"):
        result = subprocess.run(["/usr/bin/xattr", "-dr", name, str(app)], capture_output=True, text=True)
        if result.returncode and "No such xattr" not in result.stderr:
            raise RuntimeError(f"Could not clear build metadata: {result.stderr[:300]}")


def build(model):
    root = Path(__file__).resolve().parent
    target = target_platform()
    model = model.expanduser().resolve()
    if not model.is_file() or hashlib.sha256(model.read_bytes()).hexdigest() != MODEL_SHA256:
        raise ValueError("Missing/unexpected model. Use the official float16 Face Landmarker version 1 model from README.")
    import PyInstaller  # Build environment only.
    from PIL import Image, ImageDraw
    work, dist = root / "build" / target, root / "dist"
    work.mkdir(parents=True, exist_ok=True)
    dist.mkdir(exist_ok=True)
    image = Image.new("RGBA", (1024, 1024))
    draw = ImageDraw.Draw(image)
    draw.polygon([(512, 48), (910, 208), (846, 624), (704, 832),
                  (512, 976), (320, 832), (178, 624), (114, 208)], fill="#26a85b")
    draw.line([(320, 490), (465, 640), (728, 342)], fill="white", width=65)
    icon = work / ("shield.icns" if target == "macOS-arm64" else "shield.ico")
    image.save(icon)
    image.close()
    if target == "windows-x64":
        (work / "windows.manifest").write_text('''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>
    <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
  </requestedPrivileges></security></trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>
    <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
  </application></compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>
    <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
    <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, PerMonitor</dpiAwareness>
  </windowsSettings></application>
</assembly>
''', encoding="utf-8")
    notices = work / "THIRD-PARTY-NOTICES.txt"
    write_notices(notices)
    spec = work / "ScreenShield.spec"
    spec.write_text(spec_text(root, model, icon, notices, target), encoding="utf-8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm",
                    "--distpath", str(dist), "--workpath", str(work / "pyinstaller"), str(spec)], check=True)
    mac = target == "macOS-arm64"
    app = dist / ("Screen Shield.app" if mac else "ScreenShield")
    executable = app / ("Contents/MacOS/ScreenShield" if mac else "ScreenShield.exe")
    if mac:
        # Finder metadata can be inherited from local build inputs and prevents
        # signing. Remove only these two attributes from our generated bundle;
        # preserve quarantine and all other security-related attributes.
        clear_finder_metadata(app)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    # Test the actual frozen app with separate temporary prefs. No camera,
    # screen capture, global input hook, tray, or consent writes occur.
    with tempfile.TemporaryDirectory(prefix="screen-shield-smoke-") as tmp:
        subprocess.run([str(executable), "--smoke-test", "--config", str(Path(tmp) / "config.json")],
                       check=True, timeout=60)
    instructions = ("Drag Screen Shield.app into Applications. This is an ad-hoc-signed, non-notarized preview.\n"
                    "Only open a trusted copy; never disable Gatekeeper globally.\n" if mac else
                    "Extract the whole ZIP to a folder you can keep, then open ScreenShield/ScreenShield.exe.\n"
                    "Keep the _internal folder beside the EXE. No Python installation is needed.\n"
                    "This preview is unsigned; Windows may show a reputation warning. Only open a trusted copy.\n"
                    "Settings > Privacy & security > Camera: enable camera access for desktop apps.\n")
    instructions += ("Read both policies in the app and choose Continue to Screen Shield.\n"
                     "Use the visible buttons to enable, disable, snooze, test Model view, or quit.\n"
                     "Model view intentionally suppresses the privacy cover. Disable/quit releases the camera.\n"
                     "Support: screenshield.riverboat836@silomails.com\n")
    (app / "Install Screen Shield.txt" if not mac else dist / "Install Screen Shield.txt").write_text(instructions, encoding="utf-8")
    stem = f"Screen-Shield-{VERSION}-{target}"
    archive = dist / (stem + ".zip")
    outputs = [archive]
    if mac:
        # Launch Services can add FinderInfo to the bundle/frameworks on their
        # first launch. It isn't signed content, but must be absent to verify.
        clear_finder_metadata(app)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(archive)], check=True)
        with tempfile.TemporaryDirectory(prefix="screen-shield-dmg-") as tmp:
            stage = Path(tmp)
            subprocess.run(["ditto", str(app), str(stage / app.name)], check=True)
            # ditto can copy metadata added after our first-launch test. Check
            # the staged copy as well, before writing the read-only disk image.
            clear_finder_metadata(stage / app.name)
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(stage / app.name)], check=True)
            (stage / "Applications").symlink_to("/Applications")
            (stage / "Install Screen Shield.txt").write_text(instructions, encoding="utf-8")
            dmg = dist / (stem + ".dmg")
            subprocess.run(["hdiutil", "create", "-volname", "Screen Shield", "-srcfolder", str(stage),
                            "-ov", "-format", "UDZO", "-fs", "HFS+", str(dmg)], check=True)
        subprocess.run(["hdiutil", "verify", str(dmg)], check=True)
        with tempfile.TemporaryDirectory(prefix="screen-shield-dmg-check-") as mount:
            subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, str(dmg)],
                           check=True, stdout=subprocess.DEVNULL)
            try:
                subprocess.run(["codesign", "--verify", "--deep", "--strict", str(Path(mount) / app.name)], check=True)
            finally:
                subprocess.run(["hdiutil", "detach", mount], check=True, stdout=subprocess.DEVNULL)
        outputs.append(dmg)
    else:
        shutil.make_archive(str(archive.with_suffix("")), "zip", dist, app.name)
    checksums = "".join(hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name + "\n" for f in outputs)
    (dist / (stem + "-SHA256SUMS.txt")).write_text(checksums, encoding="utf-8")
    print(f"Built {target} with PyInstaller {PyInstaller.__version__}. Native UI smoke test passed.")
    print(checksums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path.home() / ".screen-shield" / "face_landmarker.task")
    args = parser.parse_args()
    try:
        build(args.model)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        parser.exit(1, f"Build failed: {exc}\n")
