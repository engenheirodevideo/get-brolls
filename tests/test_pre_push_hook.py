"""`scripts/pre-push.sh`: a push only goes out with content that passed the checks of the repository."""

import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

HOOK = ROOT / "scripts/pre-push.sh"
TOOLS = ("bash", "git", "grep", "iconv", "sed")


@unittest.skipIf(os.name == "nt", "the hook is checked by the Unix jobs")
class PrePushHookTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.repo = self.base / "work"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        # Only these tools on the PATH: a gitleaks of the machine must not answer for the stand-in.
        for name in TOOLS:
            (self.bin / name).symlink_to(shutil.which(name) or name)
        self.gitleaks(0)
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.base),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            **{f"GIT_{who}_{key}": "reviewer" for who in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")},
        }
        self.git("init", "-q", "--bare", str(self.base / "remote.git"), cwd=self.base)
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.base)
        self.git("remote", "add", "origin", str(self.base / "remote.git"))
        hook = self.repo / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        shutil.copyfile(HOOK, hook)
        hook.chmod(0o755)

    def gitleaks(self, code):
        tool = self.bin / "gitleaks"
        tool.write_text(f"#!{shutil.which('bash')}\nexit {code}\n", encoding="utf-8")
        tool.chmod(0o755)

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            env=self.env,
            check=check,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def commit(self, text="one\n", message="docs: add a line"):
        (self.repo / "file.txt").write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def receipt(self):
        folder = self.repo / ".git/getbrolls-checked"
        folder.mkdir(exist_ok=True)
        (folder / self.git("rev-parse", "HEAD^{tree}").stdout.strip()).write_text("ok\n", encoding="utf-8")

    def assert_refused(self, reason, *refs):
        done = self.git("push", "origin", *(refs or ("main",)), check=False)
        self.assertNotEqual(0, done.returncode)
        self.assertIn(reason, done.stderr)
        self.assertEqual("", self.git("ls-remote", "origin").stdout)

    def test_checked_content_goes_out(self):
        self.commit()
        self.receipt()
        self.git("push", "origin", "main")
        self.assertIn("refs/heads/main", self.git("ls-remote", "origin").stdout)

    def test_a_finding_of_gitleaks_stops_the_push(self):
        self.commit()
        self.receipt()
        self.gitleaks(1)
        self.assert_refused("gitleaks did not pass on main")

    def test_without_gitleaks_nothing_goes_out(self):
        self.commit()
        self.receipt()
        (self.bin / "gitleaks").unlink()
        self.assert_refused("gitleaks is not installed")

    def test_content_that_was_not_checked_stops_the_push(self):
        self.commit()
        self.receipt()
        self.commit("two\n")
        self.assert_refused("run bash scripts/check.sh")

    def test_one_unchecked_ref_stops_all_of_them(self):
        self.commit()
        self.receipt()
        self.git("branch", "checked")
        self.commit("two\n")
        self.assert_refused("run bash scripts/check.sh", "checked", "main")

    def test_a_tag_needs_the_same_checks_as_its_commit(self):
        self.commit()
        self.git("tag", "-a", "v1.0.0", "-m", "v1.0.0")
        self.assert_refused("run bash scripts/check.sh", "v1.0.0")
        self.receipt()
        self.git("push", "origin", "v1.0.0")

    def test_a_merge_that_changes_nothing_uses_the_receipt_of_the_branch(self):
        self.commit()
        self.git("checkout", "-q", "-b", "topic")
        self.commit("two\n")
        self.receipt()
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge the topic", "topic")
        self.git("push", "origin", "main")

    def test_a_machine_path_or_a_tool_signature_in_a_message_stops_the_push(self):
        local = "/" + "Users/reviewer/notes.txt"
        for message in (f"docs: copy {local}", "docs: add a line\n\nCo-Authored-By: tool <tool@example.org>"):
            with self.subTest(message=message):
                self.commit(message, message)
                self.receipt()
                self.assert_refused("a machine path or a tool signature")

    def test_a_machine_path_in_a_file_is_not_a_message(self):
        """The content of the files is for gitleaks and the private list: this rule itself has such a text."""
        self.commit("/" + "Users/reviewer/notes.txt\nCo-Authored-By: tool\n")
        self.receipt()
        self.git("push", "origin", "main")

    def test_a_commit_that_removes_a_private_word_goes_out(self):
        self.commit("Footage of Acme Studio\n")
        self.receipt()
        self.git("push", "origin", "main")
        self.private_words("acme studio\n")
        self.commit("Footage\n")
        self.receipt()
        self.git("push", "origin", "main")

    def test_a_private_word_in_a_new_commit_stops_the_push(self):
        self.private_words("acme (tv|studio)\n")
        self.commit("Footage of Acme Studio\n")
        self.commit("Footage\n")  # a later commit that removes the word does not take it out of the history
        self.receipt()
        self.assert_refused("a private word of this machine")

    def private_words(self, text):
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/private-words").write_text(text, encoding="utf-8")

    def test_an_accented_private_word_is_found_in_capital_letters(self):
        self.private_words("estúdio são joão\n")
        self.commit("Footage of ESTÚDIO SÃO JOÃO\n")
        self.receipt()
        self.assert_refused("a private word of this machine")

    def test_bytes_that_are_not_text_neither_hide_a_word_nor_stop_a_clean_push(self):
        self.private_words("estúdio\n")
        (self.repo / "frame.bin").write_bytes(b"\xff\xfe\x00\x9f\n\xc3\n")
        self.commit()
        self.receipt()
        self.git("push", "origin", "main:clean")
        self.git("push", "origin", "--delete", "clean")
        (self.repo / "frame.bin").write_bytes(b"\xff\xfe \xc3\x89 EST\xc3\x9aDIO \x9f\n")
        self.commit("two\n")
        self.receipt()
        self.assert_refused("a private word of this machine")

    def test_a_private_word_in_a_name_stops_the_push(self):
        self.private_words("acme studio\nespaço\n")
        self.commit()
        cases = {
            "renamed": lambda: self.git("mv", "file.txt", "acme studio.txt"),
            "empty": (self.repo / "Acme Studio.txt").touch,
            "accented": (self.repo / "ESPAÇO.txt").touch,
        }
        for case, change in cases.items():
            with self.subTest(case=case):
                self.git("checkout", "-q", "-b", case, "main")
                change()
                self.git("add", "-A")
                self.git("commit", "-q", "-m", "docs: rename a file")
                self.receipt()
                self.assert_refused("a private word of this machine", case)
        self.git("checkout", "-q", "main")
        self.private_words("acme.studio\n")
        self.receipt()
        self.assert_refused("a private word of this machine", "main:refs/heads/acme-studio")

    def test_the_message_of_a_tag_is_read_too(self):
        self.commit()
        self.receipt()
        self.git("tag", "-a", "v1.0.0", "-m", "from /" + "Users/reviewer")
        self.assert_refused("a machine path or a tool signature", "v1.0.0")
        self.private_words("acme studio\n")
        self.git("tag", "-a", "v1.0.1", "-m", "Acme Studio")
        self.assert_refused("a private word of this machine", "v1.0.1")

    def test_a_tag_of_a_tag_is_read_to_the_end(self):
        self.commit()
        self.receipt()
        self.git("tag", "-a", "inner", "-m", "from /" + "Users/reviewer")
        self.git("tag", "-a", "outer", "-m", "v1", "inner")
        self.assert_refused("a machine path or a tool signature", "outer")

    def test_the_author_of_a_commit_that_only_deletes_is_read_too(self):
        self.private_words("acme studio\n")
        self.commit()
        self.git("rm", "-q", "file.txt")
        self.git("commit", "-q", "-m", "docs: remove a file", "--author", "Acme Studio <reviewer@example.org>")
        self.receipt()
        self.assert_refused("a private word of this machine")

    def test_the_author_of_a_merge_without_changes_of_its_own_is_read_too(self):
        self.private_words("acme studio\n")
        self.commit()
        self.git("checkout", "-q", "-b", "topic")
        self.commit("two\n")
        self.git("checkout", "-q", "main")
        self.env["GIT_COMMITTER_NAME"] = "Acme Studio"
        self.git("merge", "-q", "--no-ff", "-m", "Merge the topic", "topic")
        self.receipt()
        self.assert_refused("a private word of this machine")

    def test_a_private_word_that_only_a_merge_brings_stops_the_push(self):
        self.private_words("acme studio\n")
        self.commit()
        self.git("checkout", "-q", "-b", "topic")
        self.commit("two\n")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-commit", "topic")
        self.commit("Footage of Acme Studio\n", "Merge the topic")
        self.receipt()
        self.assert_refused("a private word of this machine")

    def test_a_private_list_that_grep_cannot_read_stops_the_push(self):
        self.private_words("acme (studio\n")
        self.commit()
        self.receipt()
        self.assert_refused("a search failed")

    def test_every_scan_reads_what_a_merge_changed(self):
        for name in ("scripts/pre-push.sh", "scripts/check.sh", "scripts/check.ps1", ".github/workflows/test.yml"):
            self.assertRegex((ROOT / name).read_text(encoding="utf-8"), r"--log-opts=\"?--remerge-diff ", name)

    def test_deleting_a_remote_branch_needs_no_check(self):
        self.commit()
        self.receipt()
        self.git("push", "origin", "main:old")
        self.gitleaks(1)
        self.git("push", "origin", "--delete", "old")


@unittest.skipIf(os.name == "nt", "the script is checked by the Unix jobs")
class CheckReceiptTests(unittest.TestCase):
    """`scripts/check.sh` with stand-ins for every tool: only what decides the receipt is real."""

    # Each stand-in writes down its call and answers with the code of `<name>.exit`, when that file exists.
    STAND_IN = """#!{bash}
printf '%s\\n' "$*" >> "{base}/$(basename "$0").calls"
case "$*" in --version) cat "{base}/$(basename "$0").version" 2>/dev/null || echo 'Python 3.14.2'; exit 0;; esac
case "$*" in '-c import coverage') exit "$(cat "{base}/$(basename "$0").import" 2>/dev/null || echo 0)";; esac
case "$*" in *unittest*|*check_coverage*) printf 'output of %s\\n' "$(basename "$0")";; esac
exit "$(cat "{base}/$(basename "$0").exit" 2>/dev/null || echo 0)"
"""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        # Only these tools on the PATH: a Python 3.11 of the machine must not answer for the stand-in.
        for name in ("bash", "basename", "cat", "dirname", "git", "mkdir", "mktemp", "rm"):
            (self.bin / name).symlink_to(shutil.which(name) or name)
        for name in ("ruff", "pyright", "pylint", "gitleaks", "python3", "python3.11"):
            tool = self.bin / name
            text = self.STAND_IN.format(bash=shutil.which("bash"), base=self.base)
            tool.write_text(text, encoding="utf-8")
            tool.chmod(0o755)
        self.repo = self.base / "work"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copyfile(ROOT / "scripts/check.sh", self.repo / "scripts/check.sh")
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.base),
            "TMPDIR": str(self.base),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            **{f"GIT_{who}_{key}": "reviewer" for who in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")},
        }
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "docs: start")):
            subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True)

    def check(self):
        """Run the script; return its exit code, what it printed and how many receipts it left."""
        done = subprocess.run(
            ["bash", "scripts/check.sh"],
            cwd=self.repo,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        return done.returncode, done.stdout, len(list((self.repo / ".git").glob("getbrolls-checked/*")))

    def test_the_receipt_needs_both_suites_and_has_the_id_that_the_hook_reads(self):
        code, output, receipts = self.check()
        self.assertEqual((0, 1), (code, receipts), output)
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()
        self.assertTrue((self.repo / ".git/getbrolls-checked" / tree).is_file())
        self.assertIn('"$COMMON/getbrolls-checked/$tree"', HOOK.read_text(encoding="utf-8"))
        self.assertIn("unittest discover -s tests", (self.base / "python3.calls").read_text(encoding="utf-8"))
        self.assertIn("scripts/check_coverage.py\n", (self.base / "python3.11.calls").read_text(encoding="utf-8"))
        # The output of the suite that runs in the background is not lost.
        self.assertIn("output of python3.11", output)

    def test_a_suite_that_fails_on_either_python_leaves_no_receipt(self):
        for name in ("python3.11", "python3"):
            with self.subTest(failed=name):
                failed = self.base / f"{name}.exit"
                failed.write_text("1", encoding="utf-8")
                code, output, receipts = self.check()
                self.assertEqual((1, 0), (code, receipts), output)
                failed.unlink()

    def test_without_the_oldest_python_or_its_coverage_the_script_says_so_and_leaves_no_receipt(self):
        (self.base / "python3.11.import").write_text("1", encoding="utf-8")
        without_coverage = self.check()
        (self.bin / "python3.11").unlink()
        for code, output, receipts in (without_coverage, self.check()):
            self.assertEqual((0, 0), (code, receipts), output)
            self.assertIn("python3.11 -m pip install -r requirements-dev.txt", output)
            self.assertIn("no receipt", output.splitlines()[-1])

    def test_a_python3_that_is_not_the_newest_leaves_no_receipt(self):
        for version in ("3.11.9", "3.13.7", "3.1.4"):
            with self.subTest(version=version):
                (self.base / "python3.version").write_text(f"Python {version}\n", encoding="utf-8")
                code, output, receipts = self.check()
                self.assertEqual((0, 0), (code, receipts), output)
                self.assertIn(f"python3 is Python {version}, not Python 3.14", output)
                self.assertIn("no receipt", output.splitlines()[-1])

    def test_uncommitted_files_a_missing_gitleaks_or_a_change_during_the_run_leave_no_receipt(self):
        (self.repo / "new.txt").write_text("x", encoding="utf-8")
        self.assertEqual((0, 0), self.check()[::2])
        (self.repo / "new.txt").unlink()
        (self.bin / "gitleaks").unlink()
        self.assertEqual((0, 0), self.check()[::2])
        check = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
        self.assertIn('[ "$CHECKED" = "$(content)" ]', check)

    def test_the_two_pythons_are_the_ends_of_what_ci_runs_and_the_oldest_is_the_one_that_the_package_declares(self):
        check = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
        found = re.search(r'(?m)^OLDEST="python(3\.\d+)"$', check)
        assert found is not None
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertTrue(project["requires-python"].startswith(f">={found.group(1)},"))
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertIn(f"python-version: '{found.group(1)}'\n            coverage: true\n", workflow)
        newest = re.search(r'(?m)^NEWEST="(3\.\d+)"$', check)
        assert newest is not None
        in_ci = {int(minor) for minor in re.findall(r"python-version: '3\.(\d+)'", workflow)}
        self.assertEqual([found.group(1), newest.group(1)], [f"3.{end(in_ci)}" for end in (min, max)])


if __name__ == "__main__":
    unittest.main()
