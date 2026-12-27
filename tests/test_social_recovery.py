import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import providers, runtime, social
from getbrolls.acquisition import prepare_source
from getbrolls.cli import main
from getbrolls.commands import _local_playwright
from getbrolls.http import ProviderError
from getbrolls.ledger import Ledger
from getbrolls.media import probe


class SocialRecoveryTests(unittest.TestCase):
    def test_social_urls_have_download_transport_without_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            for url in (
                "https://youtube.com/watch?v=abcdefghijk",
                "https://instagram.com/reel/ABC123/",
                "https://instagram.com/nasajohnson/reel/DcMXl1IPNtB/",
                "https://www.tiktok.com/@fixture/video/12345",
            ):
                c = providers.resolve(url)
                self.assertEqual(c["acquisition"]["method"], "yt-dlp")
                self.assertEqual(c["acquisition"]["status"], "available")
                self.assertEqual(c["approval"]["status"], "pending")
                self.assertNotEqual(c["state"], "reference_only")

    def test_public_tree_is_consolidated_under_getbrolls(self):
        scripts = ROOT / "scripts"
        self.assertEqual(
            ["getbrolls"],
            sorted(
                path.name
                for path in scripts.iterdir()
                if path.is_dir() and path.name != "__pycache__" and not path.name.startswith(".")
            ),
        )
        for path in (
            "scripts/getbrolls/tools/youtube/search.sh",
            "scripts/getbrolls/tools/youtube/contact.sh",
            "scripts/getbrolls/tools/youtube/fetch.sh",
            "scripts/getbrolls/instagram_pairs.py",
            "requirements.txt",
        ):
            self.assertTrue((ROOT / path).is_file(), path)
        self.assertFalse((ROOT / "scripts/broll").exists())
        self.assertFalse((ROOT / "scripts/instagram").exists())

    def test_doctor_checks_download_dependencies(self):

        result = main(["doctor"])
        for name in ("yt-dlp", "curl", "bash"):
            self.assertIn(name, result["executables"])
        self.assertIn("social", result)


if __name__ == "__main__":
    unittest.main()


class RemotePreviewTests(unittest.TestCase):
    def test_local_ytdlp_accepts_windows_and_posix_virtualenv_layouts(self):

        # The suite sets `GB_YTDLP_PATH` to a fake yt-dlp (`_isolation`); this test is about finding it in the venv.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            os.environ.pop("GB_YTDLP_PATH", None)
            root = Path(tmp)
            windows = root / ".venv/Scripts/yt-dlp.exe"
            windows.parent.mkdir(parents=True)
            windows.write_text("fixture", encoding="utf-8")
            self.assertEqual(windows, social.local_ytdlp(root))
            windows.unlink()
            posix = root / ".venv/bin/yt-dlp"
            posix.parent.mkdir(parents=True)
            posix.write_text("fixture", encoding="utf-8")
            self.assertEqual(posix, social.local_ytdlp(root))

    def test_local_playwright_accepts_windows_command_shim(self):

        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / ".tools/node_modules/.bin/playwright-cli.cmd"
            shim.parent.mkdir(parents=True)
            shim.write_text("fixture", encoding="utf-8")
            self.assertTrue(_local_playwright(tmp))

    def test_youtube_search_without_key_uses_ytdlp_metadata(self):

        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(
                social,
                "search",
                return_value=[{"id": "abcdefghijk", "title": "Literal source", "duration": 60, "channel": "Author"}],
            ),
        ):
            c = providers.search("youtube", "test", 1)[0]
            self.assertEqual(c["title"], "Literal source")
            self.assertEqual(c["creator"]["name"], "Author")
            self.assertEqual(c["acquisition"]["method"], "yt-dlp")

    def test_preview_caches_remote_interval_and_fetch_uses_same_bytes(self):

        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "synthetic.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=10:duration=2",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(source),
                ],
                check=True,
            )
            c = main(["resolve", "--url", "https://youtube.com/watch?v=abcdefghijk", "--project", str(root)])
            base = ["--candidate", c["id"], "--project", str(root)]

            def download(url, target, start, end):
                self.assertEqual((start, end), (30, 32))
                shutil.copyfile(source, target)
                return target

            with patch.object(social, "download_segment", side_effect=download) as get:
                c = main(["preview", *base, "--start", "30", "--end", "32"])
                self.assertTrue(c["preview"].get("gif_path"))
                self.assertEqual(c["approval"]["status"], "pending")
                self.assertEqual(c["provider"], "youtube")
                self.assertEqual(c["local_start_s"], 30)
                main(["preview", *base, "--start", "30", "--end", "32"])
                self.assertEqual(get.call_count, 1)
            # Synthetic fixture only, not an approval attributed to a real person.
            main(
                [
                    "approve",
                    *base,
                    "--start",
                    "30",
                    "--end",
                    "32",
                    "--by",
                    "Synthetic test fixture",
                    "--statement",
                    "I approve this synthetic shot.",
                ]
            )
            main(["permit", *base, "--evidence", "Locally generated synthetic test media"])
            c = main(["fetch", *base])
            self.assertAlmostEqual(probe(root / "brolls" / c["output"]["path"])["duration_s"], 2, delta=0.1)
            self.assertEqual(main(["verify", "--project", str(root)])["count"], 1)

    def test_scan_accepts_a_short_ytdlp_download_when_tolerant(self):
        """The scan asks for 0–6 s and yt-dlp delivers 5.5 s: with `tolerant`, that passes."""
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg required")
        for tolerant in (True, False):
            with self.subTest(tolerant=tolerant), tempfile.TemporaryDirectory() as tmp:
                ledger = Ledger(Path(tmp) / "proj")
                c = providers.resolve("https://youtube.com/watch?v=abcdefghijk")
                with patch.object(social, "run", side_effect=ytdlp_delivering(5.5)):
                    if tolerant:
                        prepare_source(ledger, c, 0, 6, tolerant=True, stage="scan")
                        self.assertAlmostEqual(c["local_duration_s"], 5.5, delta=0.2)
                    else:
                        with self.assertRaisesRegex(ValueError, "The original does not contain the requested range"):
                            prepare_source(ledger, c, 0, 6, tolerant=False, stage="scan")

    def test_a_ytdlp_segment_longer_than_asked_is_refused(self):
        """Asked for 2–4 s, yt-dlp delivers 10 s: it may have started before 2 s, and the timeline
        would be shifted. The scan (`tolerant`) starts at 0, so there the longer file passes."""
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "proj")
            c = providers.resolve("https://youtube.com/watch?v=abcdefghijk")
            with patch.object(social, "run", side_effect=ytdlp_delivering(10)):
                with self.assertRaisesRegex(ProviderError, "does not match the requested range"):
                    prepare_source(ledger, c, 2, 4)
                self.assertNotIn("local_path", c)
                prepare_source(ledger, c, 0, 6, tolerant=True, stage="scan")
            self.assertAlmostEqual(c["local_duration_s"], 10, delta=0.2)


def ytdlp_delivering(duration):
    """Fake `social.run`: "yt-dlp" writes a video of `duration` s, whatever range was asked for."""

    def download(args, op=None, **_kwargs):
        del op
        output = args[args.index("-o") + 1]
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=size=160x90:rate=10:duration={duration}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                output,
            ],
            check=True,
        )
        return None, []

    return download


class HelperRuntimeTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Bash helpers are optional on native Windows.")
    def test_original_helper_enables_node_with_and_without_deno(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helpers = root / "scripts/getbrolls/tools/youtube"
            shutil.copytree(ROOT / "scripts/getbrolls/tools/youtube", helpers)
            bindir = root / "bin"
            bindir.mkdir()
            for name in ("yt-dlp", "node"):
                p = bindir / name
                p.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
                p.chmod(0o755)
            (bindir / "dirname").symlink_to("/usr/bin/dirname")
            result = subprocess.run(
                ["/bin/bash", str(helpers / "search.sh"), "literal", "1"],
                env={"PATH": str(bindir)},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--js-runtimes\nnode\n", result.stdout)
            # yt-dlp keeps Deno enabled by default: a Deno that it does not support must not hide Node.
            (bindir / "deno").symlink_to(bindir / "node")
            with_deno = subprocess.run(
                ["/bin/bash", str(helpers / "search.sh"), "literal", "1"],
                env={"PATH": str(bindir)},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(with_deno.returncode, 0, with_deno.stderr)
            self.assertIn("--js-runtimes\nnode\n", with_deno.stdout)

    def test_node_is_enabled_whether_or_not_deno_is_present(self):
        # yt-dlp keeps Deno enabled by default, so only Node needs the option.
        for present, expected in ((("deno", "node"), ["node"]), (("node",), ["node"]), (("deno",), []), ((), [])):
            with (
                self.subTest(present=present),
                patch.object(social, "ytdlp_in_use", return_value=(Path("yt-dlp"), "path")),
                patch.object(social.shutil, "which", side_effect=lambda name, p=present: name if name in p else None),
            ):
                args = social.command()
            enabled = [args[i + 1] for i, arg in enumerate(args) if arg == "--js-runtimes"]
            self.assertEqual(expected, enabled)

    def run_contact(self, *grid):
        """`contact.sh` with fake yt-dlp and FFmpeg: the process, the font, the output and the FFmpeg arguments."""
        # It lives for the whole test; addCleanup removes it.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        helpers = root / "scripts/getbrolls/tools/youtube"
        shutil.copytree(ROOT / "scripts/getbrolls/tools/youtube", helpers)
        bindir = root / "bin"
        bindir.mkdir()
        for name in ("awk", "dirname", "head", "rm"):
            real = shutil.which(name)
            assert real, name
            (bindir / name).symlink_to(real)
        ffmpeg_args = root / "ffmpeg-args.txt"
        font = root / "DejaVuSans.ttf"
        font.write_bytes(b"fixture")
        for name, body in {
            "yt-dlp": (
                '#!/bin/sh\ncase "$*" in *"%(title)s"*) echo "Fixture title";; '
                '*) echo "https://example.org/video.mp4";; esac\n'
            ),
            "mktemp": (
                '#!/bin/sh\ncase "$1" in *XXXXXX) p="${1%XXXXXX}ABC123"; : > "$p"; echo "$p";; *) exit 64;; esac\n'
            ),
            "ffmpeg": '#!/bin/sh\nprintf "%s\\n" "$@" > "$FFMPEG_ARGS_FILE"\nfor last do :; done\n: > "$last"\n',
        }.items():
            path = bindir / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        output = root / "contact.jpg"
        result = subprocess.run(
            ["/bin/bash", str(helpers / "contact.sh"), "abcdefghijk", "00:00-00:02", str(output), *grid],
            env={
                "PATH": str(bindir),
                "TMPDIR": str(root),
                "GB_FONT_FILE": str(font),
                "FFMPEG_ARGS_FILE": str(ffmpeg_args),
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        args = ffmpeg_args.read_text(encoding="utf-8") if ffmpeg_args.exists() else ""
        return result, font, output, args

    @unittest.skipIf(os.name == "nt", "Bash helpers are optional on native Windows.")
    def test_contact_helper_uses_portable_mktemp_and_linux_font(self):
        result, font, output, args = self.run_contact()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())
        self.assertIn(f"drawtext=fontfile={font}", args)
        self.assertIn("text='%{n}'", args)
        self.assertIn("textfile=", args)

    @unittest.skipIf(os.name == "nt", "Bash helpers are optional on native Windows.")
    def test_contact_helper_writes_the_title_as_plain_text(self):
        """The numbers of the cells need `%{n}`; the title is any text, a percent sign included."""
        _, _, _, args = self.run_contact()
        cells, title = args.split("textfile=")
        self.assertNotIn("expansion=none", cells)
        self.assertIn(":expansion=none", title)

    @unittest.skipIf(os.name == "nt", "Bash helpers are optional on native Windows.")
    def test_contact_helper_accepts_only_numbers_for_the_interval_and_the_columns(self):
        for grid in (("1.5",), (".5",), ("2", "4"), ("0.5", "10")):
            with self.subTest(grid=grid):
                result, _, output, args = self.run_contact(*grid)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(output.is_file())
                self.assertIn(f"tile={grid[1] if len(grid) > 1 else 3}x", args)
        for grid, name in (
            (("1+1",), "interval_sec"),
            (("1);x=(1",), "interval_sec"),
            (("0",), "interval_sec"),
            (("0.0",), "interval_sec"),
            (("-1",), "interval_sec"),
            (("1.5", "0"), "cols"),
            (("1.5", "3,negate"), "cols"),
            (("1.5", "2.5"), "cols"),
        ):
            with self.subTest(grid=grid):
                result, _, output, args = self.run_contact(*grid)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"ERROR: {name} must be", result.stderr)
                self.assertEqual("", args)
                self.assertFalse(output.exists())


class InstallerTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows uses scripts/install.ps1.")
    def test_rejects_old_node_before_installing_dependencies(self):

        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp)
            for name in ("bash", "dirname", "python3", "ffmpeg", "ffprobe", "curl", "awk", "npm", "npx"):
                actual = shutil.which(name)
                if actual:
                    (bindir / name).symlink_to(actual)
            node = bindir / "node"
            node.write_text('#!/bin/sh\nprintf "v20.0.0\\n"\n', encoding="utf-8")
            node.chmod(0o755)
            r = subprocess.run(
                ["/bin/bash", str(ROOT / "scripts/install.sh"), "--check"],
                env={"PATH": str(bindir)},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("22", r.stdout + r.stderr)


class SocialErrorTests(unittest.TestCase):
    def test_ip_block_is_reported_without_signed_urls(self):

        with (
            patch.object(social, "command", return_value=["yt-dlp"]),
            patch.object(
                social.subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(
                    1,
                    ["yt-dlp"],
                    stderr="Your IP address is blocked from accessing this post https://cdn.example/?secret=x",
                ),
            ),
        ):
            with self.assertRaisesRegex(Exception, "blocked the IP") as caught:
                social.run([])
            self.assertNotIn("secret", str(caught.exception))


class MetadataWarningTests(unittest.TestCase):
    URL = "https://www.tiktok.com/@fixture/video/12345"

    def metadata_with(self, raw):
        """`social.metadata` with yt-dlp answering `raw`: the result and the warnings the command recorded."""
        event = {"warnings": []}
        token = runtime.ACTIVE.set(event)
        try:
            with patch.object(social, "run", return_value=(raw, [])):
                found = social.metadata(self.URL)
        finally:
            runtime.ACTIVE.reset(token)
        return found, event["warnings"]

    def test_invalid_json_gives_no_metadata_and_a_warning(self):
        for raw in ("not json at all", "", '["a", "list"]', "42"):
            with self.subTest(raw=raw):
                found, warnings = self.metadata_with(raw)
                self.assertEqual({}, found)
                self.assertEqual(["YTDLP_WARNING"], [w["code"] for w in warnings])
                self.assertIn("no metadata came from this page", warnings[0]["message"])

    def test_valid_metadata_records_no_warning(self):
        found, warnings = self.metadata_with('{"title": "T", "duration": 12.5}')
        self.assertEqual("T", found["title"])
        self.assertEqual([], warnings)
