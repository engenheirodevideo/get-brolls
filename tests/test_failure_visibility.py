"""Regression tests for the failure-visibility polish pass.

Covers: rules.py fail-closed on a corrupted GLOBAL RULES.md, http.py download()
no longer misclassifying programming bugs as provider errors, library.py hints()
surfacing a corrupted index instead of swallowing it, health.py live_checks()
distinguishing bug signatures from provider/network failures, POSIX permissions
on the private sources cache and the diagnostics log, and runtime.redact()'s
extended scrubbing (home dir, sensitive headers, key/token-style query values).
"""

import argparse
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _fake_secrets import joined
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _timing import best_of

from getbrolls import acquisition, health, http, library, runtime
from getbrolls.http import ProviderError

skip_on_windows = unittest.skipIf(os.name == "nt", "POSIX permission bits do not exist on Windows")


# --- http.download() must not reclassify programming bugs -------------------------


class DownloadDoesNotMisclassifyBugsTests(unittest.TestCase):
    @patch.object(http, "_safe_network")
    @patch.object(http.urllib.request, "build_opener")
    def test_key_error_propagates_instead_of_becoming_provider_error(self, builder, safe):
        builder.return_value.open.side_effect = KeyError("boom")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.mp4"
            with self.assertRaises(KeyError):
                http.download("https://example.org/video.mp4", target)
            self.assertFalse(target.exists())

    @patch.object(http, "_safe_network")
    @patch.object(http.urllib.request, "build_opener")
    def test_type_error_propagates_instead_of_becoming_provider_error(self, builder, safe):
        builder.return_value.open.side_effect = TypeError("bad arg")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.mp4"
            with self.assertRaises(TypeError):
                http.download("https://example.org/video.mp4", target)

    @patch.object(http, "_safe_network")
    @patch.object(http.urllib.request, "build_opener")
    def test_attribute_error_propagates_instead_of_becoming_provider_error(self, builder, safe):
        builder.return_value.open.side_effect = AttributeError("no such attr")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.mp4"
            with self.assertRaises(AttributeError):
                http.download("https://example.org/video.mp4", target)

    @patch.object(http, "_safe_network")
    @patch.object(http.urllib.request, "build_opener")
    def test_real_os_error_still_becomes_a_provider_error(self, builder, safe):
        # A genuine transport failure must keep working exactly as before.
        builder.return_value.open.side_effect = ConnectionResetError("reset by peer")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.mp4"
            with self.assertRaises(ProviderError) as ctx:
                http.download("https://example.org/video.mp4", target)
        self.assertIn("ConnectionResetError", str(ctx.exception))


# --- library.hints() must surface a corrupted index, not swallow it ---------------


class LibraryHintsCorruptedIndexTests(unittest.TestCase):
    def setUp(self):
        # The lifetime covers the whole test (or class); the cleanup is already done through addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        for key in ("GB_HOME", "GB_LIBRARY"):
            old = os.environ.get(key)
            self.addCleanup(
                lambda k=key, v=old: os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None)
            )
            os.environ.pop(key, None)
        os.environ["GB_HOME"] = self.tmp.name

    def test_corrupted_index_returns_no_hints_but_records_a_warning_naming_the_file(self):
        index_path = library.index_path()
        index_path.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text("not valid json {{{", encoding="utf-8")
        event = {"warnings": [], "state_committed": False}
        token = runtime.ACTIVE.set(event)
        try:
            result = library.hints("cats")
        finally:
            runtime.ACTIVE.reset(token)
        self.assertEqual(result, [])
        self.assertTrue(any(w["code"] == "LIBRARY_INDEX_UNREADABLE" for w in event["warnings"]))
        message = next(w["message"] for w in event["warnings"] if w["code"] == "LIBRARY_INDEX_UNREADABLE")
        self.assertIn("/library/index.json", message)
        self.assertNotIn(str(index_path.parent), message)

    def test_a_healthy_missing_library_is_silent_as_before(self):
        event = {"warnings": [], "state_committed": False}
        token = runtime.ACTIVE.set(event)
        try:
            result = library.hints("cats")
        finally:
            runtime.ACTIVE.reset(token)
        self.assertEqual(result, [])
        self.assertEqual([], event["warnings"])


# --- health.live_checks() must distinguish bugs from provider failures ------------


class LiveChecksClassificationTests(unittest.TestCase):
    def setUp(self):
        for key in ("PEXELS_API_KEY", "PIXABAY_API_KEY"):
            os.environ.pop(key, None)

    def test_network_failure_detail_names_the_exception_class(self):
        def fake_search(provider, query, limit=1, media="any"):
            if provider == "commons":
                raise OSError("network down")
            return []

        with patch.object(health.providers, "search", side_effect=fake_search):
            result = health.live_checks()
        entry = next(c for c in result["checks"] if c["provider"] == "commons")
        self.assertEqual(entry["status"], "failed")
        self.assertIn("OSError", entry["detail"])

    def test_bug_signature_is_reported_distinctly_from_a_provider_failure(self):
        def fake_search(provider, query, limit=1, media="any"):
            if provider == "nasa":
                raise KeyError("missing_field")
            return []

        with patch.object(health.providers, "search", side_effect=fake_search):
            result = health.live_checks()
        entry = next(c for c in result["checks"] if c["provider"] == "nasa")
        self.assertEqual(entry["status"], "failed")
        self.assertIn("KeyError", entry["detail"])
        self.assertIn("bug", entry["detail"].lower())
        # Must not read like the network/provider branch's wording (config/connectivity check).
        self.assertNotIn("Check the configuration, the connection", entry["detail"])

    def test_missing_key_is_not_tested_and_never_calls_search(self):
        with patch.object(health.providers, "search", return_value=[]) as search_mock:
            result = health.live_checks()
        pexels_entry = next(c for c in result["checks"] if c["provider"] == "pexels")
        self.assertEqual(pexels_entry["status"], "not_tested_missing_key")
        self.assertEqual(pexels_entry["env_key"], "PEXELS_API_KEY")
        called_providers = {call.args[0] for call in search_mock.call_args_list}
        self.assertNotIn("pexels", called_providers)

    def test_successful_search_reports_ok_for_every_reachable_provider(self):
        with patch.object(health.providers, "search", return_value=[]):
            result = health.live_checks()
        for entry in result["checks"]:
            if entry["status"] != "not_tested_missing_key":
                self.assertIn(entry["status"], ("search_ok", "search_ok_empty"))


# --- POSIX permissions on the private sources cache and diagnostics log -----------


class PrivateSourcesCachePermissionTests(unittest.TestCase):
    @skip_on_windows
    def test_cache_direct_media_creates_the_cache_dir_0700_and_the_file_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project" / "brolls"
            root.mkdir(parents=True)
            ledger = MagicMock()
            ledger.root = root
            candidate = {"id": "abc123", "media_url": "https://example.org/x.mp4"}
            with (
                patch("getbrolls.http.download") as download_mock,
                patch.object(acquisition, "probe", return_value={"duration_s": 1.0}),
                patch.object(acquisition, "digest", return_value="deadbeef"),
            ):
                download_mock.side_effect = lambda url, target: Path(target).write_bytes(b"x")
                acquisition.cache_direct_media(ledger, candidate, refresh=False)
            cache = root.parent / ".getbrolls-sources"
            self.assertEqual(0o700, stat.S_IMODE(cache.stat().st_mode))
            media_files = [p for p in cache.iterdir() if p.suffix == ".mp4"]
            self.assertEqual(1, len(media_files))
            self.assertEqual(0o600, stat.S_IMODE(media_files[0].stat().st_mode))

    @skip_on_windows
    def test_an_existing_looser_cache_dir_is_tightened_on_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project" / "brolls"
            root.mkdir(parents=True)
            cache = root.parent / ".getbrolls-sources"
            cache.mkdir(mode=0o755)
            cache.chmod(0o755)  # mkdir's mode= is masked by umask; force the loose bit
            self.assertEqual(0o755, stat.S_IMODE(cache.stat().st_mode))
            acquisition._ensure_private_cache_dir(cache)
            self.assertEqual(0o700, stat.S_IMODE(cache.stat().st_mode))


class DiagnosticsLogPermissionTests(unittest.TestCase):
    @skip_on_windows
    def test_diagnostics_log_is_created_0600(self):

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            args = argparse.Namespace(command="status", project=str(project))
            runtime.audited(args, lambda a: {"ok": True})
            log = project / "brolls" / "diagnostics.jsonl"
            self.assertTrue(log.is_file())
            self.assertEqual(0o600, stat.S_IMODE(log.stat().st_mode))

    @skip_on_windows
    def test_an_existing_looser_diagnostics_log_is_tightened(self):

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            log = project / "brolls" / "diagnostics.jsonl"
            log.write_text("", encoding="utf-8")
            log.chmod(0o644)
            self.assertEqual(0o644, stat.S_IMODE(log.stat().st_mode))
            args = argparse.Namespace(command="status", project=str(project))
            runtime.audited(args, lambda a: {"ok": True})
            self.assertEqual(0o600, stat.S_IMODE(log.stat().st_mode))


# --- runtime.redact() extended scrubbing ------------------------------------------


class RedactExtendedScrubbingTests(unittest.TestCase):
    def setUp(self):
        self.home = str(Path.home())

    def test_table(self):
        cases = [
            ("Authorization: Bearer sekret-token-xyz", "[REDACTED]", "sekret-token-xyz"),
            ("Cookie: session=sekret-cookie-abc", "[REDACTED]", "sekret-cookie-abc"),
            ("Set-Cookie: session=sekret-cookie-abc; Path=/", "[REDACTED]", "sekret-cookie-abc"),
            ("Cookie" + " " * 30 + ": session=sekret-cookie-abc", "[REDACTED]", "sekret-cookie-abc"),
            ('"Cookie"' + " " * 30 + ':  "session=sekret-cookie-abc"', "[REDACTED]", "sekret-cookie-abc"),
            (joined("X-Api-Key: ", "sekret-api-key-123"), "[REDACTED]", "sekret-api-key-123"),
            ("provider call failed with token=sekret-plain-token in the body", "[REDACTED]", "sekret-plain-token"),
            ("signature sig=sekret-signature-value invalid", "[REDACTED]", "sekret-signature-value"),
            ("key=sekret-bare-key with no URL at all", "[REDACTED]", "sekret-bare-key"),
        ]
        for text, expect_present, expect_absent in cases:
            with self.subTest(text=text):
                result = runtime.redact(text)
                self.assertIn(expect_present, result)
                if expect_absent:
                    self.assertNotIn(expect_absent, result)

    def test_table_widened_query_and_header_patterns(self):
        """The `\\b` anchor used to miss a keyword-suffixed identifier
        (`access_token=`, `api_key=`, `apikey=`), and header redaction used to miss
        a JSON/dict-rendered header name and a bare `Bearer <token>`."""
        cases = [
            ("access_token=ya29.SECRETVALUE in the body", "[REDACTED]", "ya29.SECRETVALUE"),
            ("apikey=SECRETVALUE without a separator", "[REDACTED]", "SECRETVALUE"),
            ("api_key=SECRETVALUE with an underscore", "[REDACTED]", "SECRETVALUE"),
            ("client_secret=SECRETVALUE oauth", "[REDACTED]", "SECRETVALUE"),
            ("password=SECRETVALUE login", "[REDACTED]", "SECRETVALUE"),
            ("X-Amz-Signature=SECRETVALUE signed", "[REDACTED]", "SECRETVALUE"),
            ("Key-Pair-Id=SECRETVALUE cloudfront", "[REDACTED]", "SECRETVALUE"),
            ("Policy=SECRETVALUE cloudfront", "[REDACTED]", "SECRETVALUE"),
            ('{"Authorization": "Bearer SECRETVALUE"}', "[REDACTED]", "SECRETVALUE"),
            ("{'Authorization': 'Bearer SECRETVALUE'}", "[REDACTED]", "SECRETVALUE"),
            ("headers={'X-Api-Key': 'SECRETVALUE'}", "[REDACTED]", "SECRETVALUE"),
            ("Bearer SECRETVALUE12 with no header name", "[REDACTED]", "SECRETVALUE12"),
        ]
        for text, expect_present, expect_absent in cases:
            with self.subTest(text=text):
                result = runtime.redact(text)
                self.assertIn(expect_present, result)
                self.assertNotIn(expect_absent, result)

    def test_prose_mentioning_token_or_key_with_no_value_stays_intact(self):
        """A widened pattern must not fire on ordinary prose that merely contains
        one of the trigger words without an `=`/`:` value attached."""
        cases = [
            "this token has no value here, only the word",
            "change the key of the door before you leave",
            '--statement "I approve this, even with token and key in the text"',
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(text, runtime.redact(text))

    def test_redact_stays_linear_on_a_large_adversarial_string(self):
        """No nested quantifiers were introduced: the widened patterns must stay
        linear, not blow up on a 100k-char string engineered to maximize
        backtracking attempts."""

        adversarial = "key" * 20000 + "token=" * 10000 + "Bearer " * 10000 + "a" * 30000
        elapsed, _ = best_of(lambda: runtime.redact(adversarial), 1.0)
        self.assertLess(elapsed, 1.0, f"redact() took {elapsed:.3f}s on a 100k-char input")

    def test_existing_provider_key_and_url_redaction_still_works(self):
        with patch.dict(os.environ, {"PEXELS_API_KEY": "pexels-secret-key"}):
            result = runtime.redact("key pexels-secret-key in the URL https://example.org/x?key=1")
        self.assertNotIn("pexels-secret-key", result)
        self.assertNotIn("example.org", result)

    def test_static_url_placeholders_in_our_own_messages_survive(self):
        # Our help text cites the URL shape ("https://…", "URL https://, git@…"), not a URL:
        # there is no host to hide, and "[URL omitted]" there makes the hint unreadable.
        for text in (
            "--source must be a local folder or a git URL (https://… or git@host:path).",
            "a git repository (an https:// URL, git@host:path or a local folder with .git)",
            "Use https://<host>/<path>.",
        ):
            with self.subTest(text=text):
                self.assertEqual(text, runtime.redact(text))

    def test_urls_from_data_are_still_hidden(self):
        for text in (
            "git failed: https://user:tok@example.org/idx.git",
            "fetch https://example.org/repo.git failed",
            "https://cdn.example/secret?oh=1",
        ):
            with self.subTest(text=text):
                result = runtime.redact(text)
                self.assertIn("[URL omitted]", result)
                self.assertNotIn("example", result)

    def test_idempotent(self):
        text = "Authorization: Bearer abc, https://example.org/x?token=def, key=ghi loose"
        once = runtime.redact(text)
        twice = runtime.redact(once)
        self.assertEqual(once, twice)

    def test_never_raises_on_weird_input(self):
        for value in (None, 123, b"bytes", ["a", "list"], {"a": 1}):
            with self.subTest(value=value):
                runtime.redact(value)  # must not raise

    def test_the_character_before_the_name_survives_redaction(self):
        self.assertEqual("Set PEXELS_API_KEY=[REDACTED] in .env", runtime.redact("Set PEXELS_API_KEY=yourkey in .env"))

    def test_words_that_merely_end_in_a_secret_word_are_left_alone(self):
        text = "monkey=banana and turkey=1 and hotkey=ctrl"
        self.assertEqual(text, runtime.redact(text))

    def test_glued_spellings_are_still_caught(self):
        result = runtime.redact("apikey=aaa111 accesstoken=bbb222 api_key=ccc333 access_token=ddd444")
        for secret in ("aaa111", "bbb222", "ccc333", "ddd444"):
            self.assertNotIn(secret, result)

    def test_a_long_run_of_separators_before_a_secret_name_stays_linear(self):
        # An unbounded name prefix rescans the rest of the text from every `-`: quadratic.
        for shape in (("-" * 100_000) + "key=x", ("_.-" * 33_000) + "sig=x"):
            started = time.perf_counter()
            runtime.redact(shape)
            self.assertLess(time.perf_counter() - started, 5.0)

    def test_redact_leaves_paths_intact_so_the_message_stays_actionable(self):
        # The person (or the agent driving the CLI) copies paths out of error
        # messages; `~` inside quotes is not expanded by a shell.
        message = f"Cache written to {self.home}/.getbrolls-sources/clip.mp4"
        self.assertEqual(message, runtime.redact(message))

    def test_scrub_home_replaces_the_prefix_and_keeps_the_rest_legible(self):
        message = f"Cache written to {self.home}/.getbrolls-sources/clip.mp4"
        self.assertEqual("Cache written to ~/.getbrolls-sources/clip.mp4", runtime.scrub_home(message))

    def test_scrub_home_also_matches_a_json_escaped_prefix(self):
        home = "C:\\Users\\Reviewer"
        with patch.object(runtime.Path, "home", return_value=Path(home)):
            line = json.dumps({"traceback": home + "\\proj\\x.py"})
            self.assertNotIn("Reviewer", runtime.scrub_home(line))

    def test_scrub_home_hides_a_non_ascii_windows_home(self):
        # diagnostics.jsonl is written with `ensure_ascii=False`: the "ã" comes out raw, only the
        # backslashes are escaped. The form `\\u00e3` (ensure_ascii=True) does not appear in the line.
        home = "C:\\Users\\Revisão"
        with patch.object(runtime.Path, "home", return_value=Path(home)):
            line = json.dumps({"traceback": home + "\\proj\\x.py", "repr": home}, ensure_ascii=False)
            self.assertNotIn("Revisão", runtime.scrub_home(line))
            self.assertNotIn("Revis\\u00e3o", runtime.scrub_home(json.dumps({"t": home})))
            self.assertNotIn("Revisão", runtime.scrub_home(home + "\\proj"))

    def test_scrub_home_replaces_only_the_whole_home_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "reviewer"
            home.mkdir()
            with patch.object(runtime.Path, "home", return_value=home):
                text = f"{tmp}/reviewerx/a {home}/b '{home}' {home}. /prefix{home}/c {home}"
                self.assertEqual(f"{tmp}/reviewerx/a ~/b '~' ~. /prefix{home}/c ~", runtime.scrub_home(text))

    def test_scrub_home_on_a_windows_home_ignores_case_and_keeps_a_longer_name(self):
        home = "C:\\Users\\Reviewer"
        with patch.object(runtime.Path, "home", return_value=Path(home)):
            self.assertEqual("~\\proj", runtime.scrub_home("c:\\users\\REVIEWER\\proj"))
            self.assertEqual("C:\\Users\\Reviewer2\\x", runtime.scrub_home("C:\\Users\\Reviewer2\\x"))
            line = json.dumps({"t": home + "\\proj", "u": "C:\\Users\\Reviewer2"})
            self.assertEqual(json.dumps({"t": "~\\proj", "u": "C:\\Users\\Reviewer2"}), runtime.scrub_home(line))

    def test_scrub_home_matches_the_resolved_spelling_of_a_linked_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(os.path.realpath(tmp)) / "real-home"
            real.mkdir()
            link = Path(tmp) / "home"
            try:
                link.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("no permission to create a symbolic link")
            with patch.object(runtime.Path, "home", return_value=link):
                self.assertEqual("~/x and ~/y", runtime.scrub_home(f"{real}/x and {link}/y"))

    def test_scrub_home_never_raises(self):
        with patch.object(runtime.Path, "home", side_effect=RuntimeError):
            self.assertEqual("text", runtime.scrub_home("text"))
        for value in (None, 123, ["a"]):
            runtime.scrub_home(value)  # must not raise

    def test_the_error_envelope_and_the_diagnostics_file_name_the_project_by_label(self):
        with tempfile.TemporaryDirectory(dir=self.home) as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(_args):
                raise ValueError(f"file missing in {project}/x.mp4")

            args = argparse.Namespace(project=str(project), command="fetch")
            with self.assertRaises(runtime.OperationError) as caught:
                runtime.audited(args, boom)
            # docs/CLI_CONTRACT.md, "No machine paths": the message names the folder by its label, not by its path.
            self.assertEqual("file missing in <project>/x.mp4", caught.exception.payload["message"])
            logged = (project / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8")
            self.assertNotIn(self.home, logged)
            self.assertIn("~", logged)

    def test_diagnostics_hide_secrets_inside_dict_reprs(self):
        # `repr` and `traceback` show the dict as Python writes it (`{'access_token': '…'}`),
        # with no `=` and no header: the secret used to go straight into diagnostics.jsonl.
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(_args):
                raise KeyError({"access_token": joined("abc12345", "6789"), "beat": "opening"})

            args = argparse.Namespace(project=str(project), command="fetch")
            with self.assertRaises(runtime.OperationError) as caught:
                runtime.audited(args, boom)
            event = json.loads((project / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8"))
            for field in ("repr", "traceback"):
                with self.subTest(field=field):
                    self.assertNotIn("abc123456789", event[field])
                    self.assertIn("opening", event[field])
                    self.assertIn("access_token", event[field])
            self.assertNotIn("abc123456789", json.dumps(caught.exception.payload))

    def test_quoted_secret_pass_keeps_ordinary_values_and_json_quotes(self):
        text = '{"client_secret": "s3cr3t-value", "title": "Stage"} and {\'sig\': b\'xyz987\'}'
        hidden = runtime.redact_diagnostic(text)
        self.assertNotIn("s3cr3t-value", hidden)
        self.assertNotIn("xyz987", hidden)
        self.assertIn('"title": "Stage"', hidden)
        self.assertIn('"client_secret": "[REDACTED]"', hidden)
        self.assertEqual(hidden, runtime.redact_diagnostic(hidden))
        started = time.perf_counter()
        runtime.redact_diagnostic("'token': '" * 50_000)
        self.assertLess(time.perf_counter() - started, 5.0)


if __name__ == "__main__":
    unittest.main()
