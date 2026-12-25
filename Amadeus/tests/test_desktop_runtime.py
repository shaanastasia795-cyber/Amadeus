"""Compile the real unpacker with a tiny resource, without launching WebView2."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile


CSC = Path(os.environ.get("WINDIR", "")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PROGRAM = Path(__file__).resolve().parents[1] / "desktop/Program.cs"
HARNESS = r"""
using System;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;

class DesktopWindow {
    public DesktopWindow(Form form, Label status) {}
    public Task Start() { throw new NotSupportedException(); }
}
class TestUnpack {
    static int Main(string[] args) {
        Program.Root = args[0];
        try {
            typeof(Program).GetMethod("Unpack", BindingFlags.NonPublic | BindingFlags.Static)
                .Invoke(null, null);
            return 0;
        } catch (TargetInvocationException ex) {
            Console.Error.WriteLine(ex.InnerException);
            return 1;
        }
    }
}
"""


@unittest.skipUnless(os.name == "nt" and CSC.is_file(), "Requires the Windows .NET Framework compiler")
class DesktopRuntimeTests(unittest.TestCase):
    def test_unpack_cleanup_reuse_and_failed_install(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = work / "测试配置"
        runtime = root / "Runtime"
        package = work / "fixture.zip"
        with ZipFile(package, "w") as z:
            z.writestr("Amadeus/desktop/engine.py", b"engine")
            z.writestr("Display/web/index.html", b"page")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        current = runtime / digest[:14]
        stub = work / "fixture.cs"
        stub.write_text(HARNESS + 'static class Package { public const string Id="' + current.name +
                        '"; public const string Hash="' + digest + '"; }', encoding="ascii")
        exe = work / "probe.exe"
        subprocess.run([CSC, "/nologo", "/codepage:65001", "/platform:x64", "/main:TestUnpack",
                        "/r:System.IO.Compression.dll", "/resource:fixture.zip,Amadeus.package",
                        "/out:probe.exe", PROGRAM, stub], cwd=work, check=True, timeout=30)

        def unpack():
            return subprocess.run([exe, root], cwd=work, capture_output=True, timeout=15)

        old = runtime / "0123456789abcd"
        blocked = runtime / "install-busy"
        keep = runtime / "personal"
        for directory in (old, blocked, keep, runtime / "install-stale", runtime / "old.incomplete-1"):
            directory.mkdir(parents=True)
        with (blocked / "busy").open("wb"):
            result = unpack()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(runtime.iterdir()), {current, keep, blocked})
        marker = current / "reuse"
        marker.touch()
        old.mkdir()
        result = unpack()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists())
        self.assertEqual(set(runtime.iterdir()), {current, keep})

        # An empty manifest must not authorize pruning. Force extraction to fail.
        old.mkdir()
        index = current / "contents.tsv"
        index.write_bytes(b"")
        with (current / "Amadeus/desktop/engine.py").open("rb"):
            self.assertNotEqual(unpack().returncode, 0)
            self.assertTrue(old.exists())
        result = unpack()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(index.read_bytes())
        self.assertEqual(set(runtime.iterdir()), {current, keep})
