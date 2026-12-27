"""Onde mora o clipe final: `broll/` no layout 1, `brolls/clips/` no layout 0.

O manifesto guarda sempre o caminho lógico `clips/<arquivo>`; só `layout` sabe em que
pasta ele está. No layout 1 a leitura procura em `broll/` e, se existir, na pasta
antiga `brolls/clips/` (projeto adotado sem mover nada). O mesmo nome nas duas pastas
nunca vira escolha calada: ou o `sha256` registrado desempata, ou é um problema.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _logs import events
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT  # noqa: F401  (efeito de import: insere scripts/ em sys.path)  # pylint: disable=unused-import

from getbrolls import delivery, layout, logs
from getbrolls.ledger import Ledger, digest
from getbrolls.models import id_stem


def _rows(capture, name):
    return events([record.getMessage() for record in capture.records], name)


def make_layout_one(project):
    """Projeto de layout 1 como o `init` deixa (só o que importa aqui: `project.json` e `broll/`)."""
    project.mkdir(parents=True, exist_ok=True)
    layout.write_project(project, layout.new_project_doc())
    (project / "broll").mkdir(exist_ok=True)


def symlink_or_skip(test, link, target):
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        test.skipTest("este sistema não cria symlink")


class TempProject(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-clips-")).resolve()
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def legacy(self):
        return self.project / "brolls" / "clips"


class LayoutZeroTests(TempProject):
    def test_every_clip_lives_under_brolls_clips(self):
        self.assertEqual(self.legacy(), layout.clips_dir(self.project))
        self.assertEqual((self.legacy(),), layout.clip_roots(self.project))
        self.assertEqual(self.legacy() / "a.mp4", layout.clip_file(self.project, "clips/a.mp4"))
        self.assertEqual(self.legacy() / "a.mp4", layout.clip_file(self.project, "clips/a.mp4", for_write=True))

    def test_a_broll_folder_of_the_person_is_never_read(self):
        """Pasta `broll/` de quem ainda está no layout 0 é da pessoa: nunca vira raiz de clipe."""
        (self.project / "broll").mkdir()
        (self.project / "broll" / "a.mp4").write_bytes(b"da pessoa")
        self.assertEqual(self.legacy() / "a.mp4", layout.clip_file(self.project, "clips/a.mp4"))
        self.assertEqual((self.legacy(),), layout.clip_roots(self.project))

    def test_ledger_still_creates_brolls_clips(self):
        Ledger(self.project)
        self.assertTrue(self.legacy().is_dir())
        self.assertFalse((self.project / "broll").exists())

    def test_output_file_keeps_any_other_logical_path_under_brolls(self):
        self.assertEqual(
            self.project / "brolls" / "previews" / "x.jpg", layout.output_file(self.project, "previews/x.jpg")
        )


class LayoutOneTests(TempProject):
    def setUp(self):
        super().setUp()
        make_layout_one(self.project)

    def test_writes_go_to_broll_and_reads_fall_back_to_the_legacy_folder(self):
        broll = self.project / "broll"
        self.assertEqual(broll, layout.clips_dir(self.project))
        self.assertEqual((broll,), layout.clip_roots(self.project))
        self.legacy().mkdir(parents=True)
        self.assertEqual((broll, self.legacy()), layout.clip_roots(self.project))
        (self.legacy() / "old.mp4").write_bytes(b"old")
        self.assertEqual(self.legacy() / "old.mp4", layout.clip_file(self.project, "clips/old.mp4"))
        self.assertEqual(broll / "old.mp4", layout.clip_file(self.project, "clips/old.mp4", for_write=True))
        self.assertEqual(broll / "new.mp4", layout.clip_file(self.project, "clips/new.mp4"))

    def test_same_name_in_both_folders_is_a_problem_unless_the_hash_decides(self):
        self.legacy().mkdir(parents=True)
        (self.project / "broll" / "x.mp4").write_bytes(b"novo")
        (self.legacy() / "x.mp4").write_bytes(b"antigo")
        with self.assertRaises(layout.ClipConflictError) as context:
            layout.clip_file(self.project, "clips/x.mp4")
        self.assertIn("broll/", str(context.exception))
        self.assertIn("brolls/clips/", str(context.exception))
        legacy_sha = digest(self.legacy() / "x.mp4")
        self.assertEqual(self.legacy() / "x.mp4", layout.clip_file(self.project, "clips/x.mp4", sha256=legacy_sha))
        with self.assertRaises(layout.ClipConflictError):
            layout.clip_file(self.project, "clips/x.mp4", sha256="0" * 64)

    def test_a_conflict_carries_the_cli_code_only_when_the_caller_does_not_handle_it(self):
        """O `clip_conflict` só traz `error_code` quando o erro chega à CLI; quem o trata e segue não."""
        self.legacy().mkdir(parents=True)
        (self.project / "broll" / "x.mp4").write_bytes(b"novo")
        (self.legacy() / "x.mp4").write_bytes(b"antigo")
        with self.assertLogs("getbrolls", "DEBUG") as cm, self.assertRaises(layout.ClipConflictError):
            layout.clip_file(self.project, "clips/x.mp4")
        with (
            self.assertLogs("getbrolls", "DEBUG") as handled,
            self.assertRaises(layout.ClipConflictError),
            logs.handled(),
        ):
            layout.clip_file(self.project, "clips/x.mp4")
        codes = [row["error_code"] for capture in (cm, handled) for row in _rows(capture, "clip_conflict")]
        self.assertEqual(["INVALID_DATA", None], codes)

    def test_identical_copies_in_both_folders_are_not_a_conflict(self):
        self.legacy().mkdir(parents=True)
        (self.project / "broll" / "x.mp4").write_bytes(b"igual")
        (self.legacy() / "x.mp4").write_bytes(b"igual")
        sha = digest(self.legacy() / "x.mp4")
        self.assertEqual(self.project / "broll" / "x.mp4", layout.clip_file(self.project, "clips/x.mp4", sha256=sha))

    def test_existing_clips_lists_both_folders(self):
        self.legacy().mkdir(parents=True)
        (self.project / "broll" / "a-r0.jpg").write_bytes(b"a")
        (self.legacy() / "a-r0.png").write_bytes(b"b")
        (self.legacy() / "b-r0.png").write_bytes(b"c")
        self.assertEqual(["clips/a-r0.jpg", "clips/a-r0.png"], layout.existing_clips(self.project, "a-r0.*"))

    def test_a_linked_broll_folder_is_refused(self):
        outside = Path(tempfile.mkdtemp(prefix="gb-clips-outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (self.project / "broll").rmdir()
        symlink_or_skip(self, self.project / "broll", outside)
        for call in (
            lambda: layout.clips_dir(self.project),
            lambda: layout.clip_roots(self.project),
            lambda: layout.clip_file(self.project, "clips/a.mp4"),
        ):
            with self.assertRaises(ValueError) as context:
                call()
            self.assertIn("The folder broll/ is a link", str(context.exception))

    def test_a_linked_broll_folder_does_not_stop_a_ledger_and_logs_no_error_code(self):
        """Só o `fetch` recusa de fato: o `Ledger` que segue sem pasta de clipes não cita código de erro."""
        outside = Path(tempfile.mkdtemp(prefix="gb-clips-outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (self.project / "broll").rmdir()
        symlink_or_skip(self, self.project / "broll", outside)
        with self.assertLogs("getbrolls", "DEBUG") as cm:
            Ledger(self.project)
        rows = _rows(cm, "layout_refused")
        self.assertEqual([("broll_link", None)], [(row["reason"], row["error_code"]) for row in rows])

    def test_ledger_creates_broll_and_not_brolls_clips(self):
        Ledger(self.project)
        self.assertTrue((self.project / "broll").is_dir())
        self.assertTrue((self.project / "brolls" / "candidates").is_dir())
        self.assertTrue((self.project / "brolls" / "previews").is_dir())
        self.assertFalse(self.legacy().exists())


class BadPathTests(TempProject):
    def test_only_a_plain_clips_path_is_accepted(self):
        for rel in ("previews/a.mp4", "clips/../manifest.json", "clips\\a.mp4", "clips/", "a.mp4", None):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                layout.clip_file(self.project, rel)


class BrokenProjectFileTests(TempProject):
    def test_a_broken_project_json_without_broll_behaves_like_layout_zero(self):
        (self.project / layout.PROJECT_FILE).write_text("{", encoding="utf-8")
        self.assertEqual(self.legacy(), layout.clips_dir(self.project))

    def test_a_broken_project_json_next_to_broll_refuses_to_write(self):
        (self.project / layout.PROJECT_FILE).write_text("{", encoding="utf-8")
        (self.project / "broll").mkdir()
        with self.assertRaises(ValueError) as context:
            layout.clips_dir(self.project)
        self.assertIn(layout.PROJECT_FILE, str(context.exception))


def collect_local(test, project, *, fetch_expect=0):
    """Resolve, prévia, aprovação, permit e fetch de um vídeo sintético; devolve (candidato, fetch)."""
    src = project.parent / (project.name + "-original.mp4")
    synth_video(src, size="320x180", duration=3, rate=10)
    test.addCleanup(src.unlink, missing_ok=True)
    c = run_cli("resolve", "--file", src, "--shot", "abertura", project=project)
    base = ["--candidate", c["id"]]
    run_cli("preview", *base, "--start", 0.5, "--end", 1.5, "--narration", "Linha um", project=project)
    run_cli(
        "approve",
        *base,
        "--start",
        0.5,
        "--end",
        1.5,
        "--by",
        "Fixture",
        "--statement",
        "Aprovo.",
        project=project,
    )
    run_cli("permit", *base, "--evidence", "Vídeo sintético de teste", project=project)
    return c, run_cli("fetch", *base, project=project, expect=fetch_expect)


def manifest_item(project, ident):
    data = json.loads((project / "brolls" / "manifest.json").read_text(encoding="utf-8"))
    return next(item for item in data["items"] if item["id"] == ident)


@skip_unless_ffmpeg
class FetchTests(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="gb-clips-cli-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.project = base / "video"

    def test_layout_one_fetch_lands_in_broll(self):
        make_layout_one(self.project)
        c, _ = collect_local(self, self.project)
        item = manifest_item(self.project, c["id"])
        rel = item["output"]["path"]
        self.assertTrue(rel.startswith("clips/"), rel)
        final = self.project / "broll" / rel.removeprefix("clips/")
        self.assertTrue(final.is_file())
        self.assertEqual(item["output"]["sha256"], digest(final))
        self.assertFalse((self.project / "brolls" / "clips").exists())

    def test_layout_one_refuses_a_revision_already_in_the_legacy_folder(self):
        make_layout_one(self.project)
        legacy = self.project / "brolls" / "clips"
        # O nome planejado depende do id do candidato: resolve primeiro, depois planta a cópia antiga.
        src = self.project.parent / "original.mp4"
        synth_video(src, size="320x180", duration=3, rate=10)
        c = run_cli("resolve", "--file", src, "--shot", "abertura", project=self.project)
        base = ["--candidate", c["id"]]
        run_cli("preview", *base, "--start", 0.5, "--end", 1.5, project=self.project)
        run_cli(
            "approve",
            *base,
            "--start",
            0.5,
            "--end",
            1.5,
            "--by",
            "reviewer",
            "--statement",
            "Ok.",
            project=self.project,
        )
        run_cli("permit", *base, "--evidence", "Sintético", project=self.project)
        revision = manifest_item(self.project, c["id"])["segment"]["revision"]
        stem = id_stem(c["id"]) + f"-r{revision}.mp4"
        legacy.mkdir(parents=True)
        (legacy / stem).write_bytes(b"coletado na 2.5")
        refused = run_cli("fetch", *base, project=self.project, expect=1)
        self.assertIn("clips/" + stem, json.dumps(refused, ensure_ascii=False))
        self.assertFalse((self.project / "broll" / stem).exists())
        self.assertEqual(b"coletado na 2.5", (legacy / stem).read_bytes())

    def test_layout_one_with_a_linked_broll_refuses_to_fetch(self):
        make_layout_one(self.project)
        outside = Path(tempfile.mkdtemp(prefix="gb-clips-outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (self.project / "broll").rmdir()
        symlink_or_skip(self, self.project / "broll", outside)
        _, refused = collect_local(self, self.project, fetch_expect=1)
        self.assertIn("The folder broll/ is a link", json.dumps(refused, ensure_ascii=False))
        self.assertEqual([], list(outside.iterdir()))

    def test_layout_zero_fetch_is_unchanged(self):
        c, _ = collect_local(self, self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        self.assertTrue((self.project / "brolls" / rel).is_file())
        self.assertFalse((self.project / "broll").exists())


def delivered(project):
    """(mídia entregue, texto do ORIGEM.md) do único item de `entrega/`."""
    media = list((project / "entrega").rglob("*.mp4"))
    origin = list((project / "entrega").rglob("ORIGEM.md"))
    assert len(media) == 1 and len(origin) == 1, (media, origin)
    return media[0], origin[0].read_text(encoding="utf-8")


def adopt(project):
    """Layout 1 num projeto de layout 0, sem mover nada (o que a adoção faz): só o `project.json`."""
    data = json.loads((project / "brolls" / "manifest.json").read_text(encoding="utf-8"))
    layout.write_project(project, layout.new_project_doc(project_id=data.get("project_id")))


@skip_unless_ffmpeg
class VerifyAndDeliverTests(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="gb-clips-deliver-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.project = base / "video"

    def test_layout_one_verifies_and_delivers_from_broll(self):
        make_layout_one(self.project)
        c, _ = collect_local(self, self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        final = self.project / "broll" / rel.removeprefix("clips/")
        checked = run_cli("verify", project=self.project)
        self.assertEqual([c["id"]], [entry["id"] for entry in checked["verified"]])
        run_cli("deliver", project=self.project)
        media, origin = delivered(self.project)
        self.assertEqual(final.stat().st_ino, media.stat().st_ino)
        self.assertIn(f"- Canonical original: `broll/{final.name}`", origin)
        self.assertFalse((self.project / "brolls" / "clips").exists())

    def test_layout_one_reads_a_clip_left_in_the_legacy_folder(self):
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        legacy = self.project / "brolls" / rel
        run_cli("verify", project=self.project)
        self.assertTrue(manifest_item(self.project, c["id"])["output"]["verified"])
        run_cli("deliver", project=self.project)
        media, origin = delivered(self.project)
        self.assertEqual(legacy.stat().st_ino, media.stat().st_ino)
        self.assertIn(f"- Canonical original: `brolls/{rel}`", origin)
        self.assertFalse((self.project / "broll" / legacy.name).exists())

    def test_the_recorded_hash_picks_the_right_copy_when_both_folders_have_it(self):
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        (self.project / "broll").mkdir(exist_ok=True)
        (self.project / "broll" / rel.removeprefix("clips/")).write_bytes(b"outro arquivo com o mesmo nome")
        run_cli("verify", project=self.project)
        self.assertTrue(manifest_item(self.project, c["id"])["output"]["verified"])
        run_cli("deliver", project=self.project)
        media, _ = delivered(self.project)
        self.assertEqual((self.project / "brolls" / rel).stat().st_ino, media.stat().st_ino)

    def test_two_different_copies_that_match_nothing_are_reported(self):
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        legacy = self.project / "brolls" / rel
        legacy.chmod(0o644)
        legacy.write_bytes(b"alterado")
        (self.project / "broll").mkdir(exist_ok=True)
        (self.project / "broll" / legacy.name).write_bytes(b"outro")
        refused = run_cli("verify", project=self.project, expect=1)
        text = json.dumps(refused, ensure_ascii=False)
        self.assertIn("broll/", text)
        self.assertIn("brolls/clips/", text)
        self.assertFalse(manifest_item(self.project, c["id"])["output"]["verified"])

    def test_a_clip_conflict_never_empties_entrega(self):
        """verify acha o conflito e derruba `verified`; deliver depois recusa nomeando o clipe e não
        apaga o link que já estava entregue."""
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        run_cli("deliver", project=self.project)
        media, _ = delivered(self.project)
        legacy = self.project / "brolls" / rel
        legacy.chmod(0o644)
        legacy.write_bytes(b"alterado")
        (self.project / "broll").mkdir(exist_ok=True)
        (self.project / "broll" / legacy.name).write_bytes(b"outro")
        run_cli("verify", project=self.project, expect=1)
        refused = run_cli("deliver", project=self.project, expect=1)
        text = json.dumps(refused, ensure_ascii=False)
        self.assertIn(rel, text)
        self.assertIn("brolls/clips/", text)
        self.assertTrue(os.path.lexists(media), "o link entregue sumiu por causa do conflito")
        self.assertTrue(list((self.project / "entrega").rglob("ORIGEM.md")))

    def test_a_conflict_the_dry_run_only_reports_has_no_error_code_in_the_log(self):
        """`deliver --dry-run` lista o conflito e sai 0: a linha do log não cita um código que a CLI não deu."""
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        legacy = self.project / "brolls" / rel
        legacy.chmod(0o644)
        legacy.write_bytes(b"alterado")
        (self.project / "broll").mkdir(exist_ok=True)
        (self.project / "broll" / legacy.name).write_bytes(b"outro")
        run_cli("verify", project=self.project, expect=1)
        log_file = self.project / "brolls" / "getbrolls.log"
        start = len(log_file.read_text(encoding="utf-8").splitlines())
        planned = run_cli("deliver", "--dry-run", project=self.project)
        self.assertEqual(1, len(planned["conflicts"]))
        # O resumo e a linha `deliver` do log contam o conflito que o ensaio listou.
        self.assertIn("1 conflict would make the real delivery fail", planned["summary"]["line"])
        lines = log_file.read_text(encoding="utf-8").splitlines()[start:]
        self.assertEqual("1", events(lines, "deliver")[-1]["conflicts"])
        self.assertTrue(events(lines, "clip_conflict"))
        self.assertEqual({None}, {row["error_code"] for row in events(lines, "clip_conflict")})
        self.assertEqual(("ok", None), tuple(events(lines, "command_end")[-1][k] for k in ("status", "error_code")))
        start = len(log_file.read_text(encoding="utf-8").splitlines())
        run_cli("deliver", project=self.project, expect=1)
        lines = log_file.read_text(encoding="utf-8").splitlines()[start:]
        self.assertEqual("INVALID_DATA", events(lines, "command_end")[-1]["error_code"])

    def test_a_leftover_divergent_copy_is_named_in_a_warning(self):
        c, _ = collect_local(self, self.project)
        adopt(self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        (self.project / "broll").mkdir(exist_ok=True)
        (self.project / "broll" / rel.removeprefix("clips/")).write_bytes(b"sobra diferente")
        done = run_cli("deliver", project=self.project)
        leftovers = [w for w in done.get("warnings", []) if w["code"] == "CLIP_LEFTOVER_COPY"]
        self.assertEqual(1, len(leftovers), done.get("warnings"))
        self.assertIn(f"broll/{rel.removeprefix('clips/')}", leftovers[0]["message"])

    def test_layout_zero_origin_line_is_unchanged(self):
        c, _ = collect_local(self, self.project)
        rel = manifest_item(self.project, c["id"])["output"]["path"]
        run_cli("deliver", project=self.project)
        _, origin = delivered(self.project)
        self.assertIn(f"- Canonical original: `brolls/{rel}`", origin)


class SweepTests(TempProject):
    def test_a_generated_symlink_into_broll_is_ours(self):
        make_layout_one(self.project)
        clip = self.project / "broll" / "x.mp4"
        clip.write_bytes(b"x")
        beat = self.project / "entrega" / "01-abertura"
        beat.mkdir(parents=True)
        link = beat / "01-abertura.mp4"
        try:
            link.symlink_to(clip)
        except OSError:
            self.skipTest("este sistema não cria symlink")
        removed, kept = delivery._sweep(
            self.project / "entrega",
            expected=set(),
            dry_run=True,
            brolls_root=(self.project / "brolls", *layout.clip_roots(self.project)),
        )
        self.assertIn("01-abertura/01-abertura.mp4", removed)
        self.assertEqual([], kept)


if __name__ == "__main__":
    unittest.main()
