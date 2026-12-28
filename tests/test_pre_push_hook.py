"""`scripts/pre-push.sh`: a push only goes out with content that passed the checks of the repository."""

import os
import shutil
import subprocess
import tempfile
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


class CheckReceiptTests(unittest.TestCase):
    def test_check_leaves_the_receipt_that_the_hook_reads_after_the_last_step(self):
        check = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
        self.assertIn("getbrolls-checked/", HOOK.read_text(encoding="utf-8"))
        self.assertLess(check.index("unittest discover -s tests"), check.index("getbrolls-checked"))
        # Uncommitted files, a missing gitleaks or a change during the run leave no receipt.
        self.assertIn("git status --porcelain", check)
        self.assertIn('CHECKED=""', check)
        self.assertIn('[ "$CHECKED" = "$(content)" ]', check)


if __name__ == "__main__":
    unittest.main()
