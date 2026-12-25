"""Check offline build inputs without touching the real staged runtime."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from desktop import build, prepare_ui, runtime


class PackagingTests(unittest.TestCase):
    def test_ui_keeps_javascript_intact_and_adapts_desktop_html(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(prepare_ui, "TARGET", Path(tmp)):
            prepare_ui.prepare()
            for source in ("app.js", "audio.js", "transport.js"):
                self.assertEqual((Path(tmp) / source).read_bytes(), (prepare_ui.WEB / source).read_bytes())
            self.assertEqual((Path(tmp) / "bridge.js").read_bytes(), (build.HERE / "bridge.js").read_bytes())
            html = (Path(tmp) / "index.html").read_text(encoding="utf-8")
            self.assertIn("connect-src 'self' blob:", html)
            self.assertIn("%LOCALAPPDATA%/Amadeus/api.json", html)

    def test_reuse_requires_matching_previous_package_and_only_reuses_python(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(build, "BUILD", root))
        private = self.enterContext(patch.object(build, "PRIV"))
        private.iterdir.side_effect = PermissionError
        archive = root / "resources.zip"
        with ZipFile(archive, "w") as output:
            output.writestr("Amadeus/python/python.exe", b"fixture")
            output.writestr("Amadeus/python/msvcp140.dll", b"obsolete")
            output.writestr("Amadeus/server.py", b"obsolete")
        (root / "Package.cs").write_text(f'const string Hash="{build.digest(archive)}";', encoding="ascii")
        with build.python_payload(True) as folder:
            self.assertEqual((folder / "python.exe").read_bytes(), b"fixture")
            self.assertFalse((folder / "msvcp140.dll").exists())
            self.assertFalse((folder.parent / "server.py").exists())
        archive.write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "校验失败"), build.python_payload(True):
            self.fail("accepted a modified package")

    def test_lock_includes_runtime_and_direct_dependencies(self):
        def pins(filename):
            lines = (build.APP / filename).read_text(encoding="utf-8").splitlines()
            return dict(line.split("==") for line in lines if line and not line.startswith(("#", "-r ")))

        locked = pins("requirements.lock")
        self.assertLessEqual(runtime.PACKAGES, locked.keys())
        for path in ("requirements.txt", "requirements-dev.txt"):
            self.assertLessEqual(pins(path).items(), locked.items())
