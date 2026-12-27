"""Brief/intake: BRIEF.md legível, validação em PT-BR e beats prontos para virar comando."""

import copy
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

# A pasta pessoal da skill vai para um temporário: nenhum teste toca ~/.getbrolls.
import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT, SKILLS, suggested_argv
from _timing import best_of

from getbrolls import brief as brief_module
from getbrolls.cli import SUMMARIES, build_parser
from getbrolls.commands import brief_state
from getbrolls.guidance import next_action
from getbrolls.ledger import Ledger

TEMPLATE = ROOT / "docs" / "BRIEF.md"

VALID = {
    "version": 1,
    "video": {
        "title": "Reels sobre o eclipse",
        "objective": "Explicar por que o eclipse de abril virou notícia",
        "audience": "Quem não acompanha astronomia",
        "delivery": {"format": "native", "duration_s": 45, "platform": "instagram"},
    },
    "rights": {
        "posture": "per_item_evidence",
        "stock_allowed": False,
        "notes": None,
    },
    "defaults": {
        "allowed_sources": ["youtube", "commons", "nasa"],
        "intent": "literal",
        "duration_hint_s": 4,
        "stock": False,
    },
    "beats": [
        {
            "id": "abertura",
            "narration": "Em abril o céu escureceu no meio da tarde.",
            "target": "Registro real do eclipse total",
            "queries": ["eclipse total 2024 registro"],
        },
        {
            "id": "reacao-publico",
            "narration": "Muita gente parou na rua pra olhar.",
            "target": "Pessoas assistindo ao eclipse",
        },
    ],
}


def write_brief(project, data):
    path = Path(project) / "BRIEF.md"
    path.write_text(
        "---\ntype: brief\n---\n\n# Brief\n\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n```\n",
        encoding="utf-8",
    )
    return path


def loaded(data, rules=None):
    return brief_module.validate_brief(copy.deepcopy(data), rules)


class BriefTemplateTests(unittest.TestCase):
    def test_template_has_exactly_one_json_block_and_validates(self):
        raw = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("type: brief", raw)
        self.assertEqual(1, raw.count("```json"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "BRIEF.md").write_text(raw, encoding="utf-8")
            data = brief_module.load_brief(tmp)
        self.assertEqual(1, data["version"])
        self.assertTrue(data["beats"])

    def test_schema_file_documents_version_one(self):
        schema = json.loads((ROOT / "schemas" / "brief.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(1, schema["properties"]["version"]["const"])
        for key in ("video", "rights", "defaults", "beats"):
            self.assertIn(key, schema["properties"])


class LoadBriefTests(unittest.TestCase):
    def test_missing_brief_says_how_to_create_one(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError) as raised:
            brief_module.load_brief(tmp)
        self.assertIn("init-brief", str(raised.exception))
        self.assertIn("/get-brolls:get-brolls-brief", str(raised.exception))

    def test_env_override_points_at_another_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_brief(tmp, VALID)
            other = Path(tmp) / "outro"
            other.mkdir()
            os.environ["GB_BRIEF_FILE"] = str(path)
            try:
                data = brief_module.load_brief(other)
                self.assertEqual("Reels sobre o eclipse", data["video"]["title"])
                os.environ["GB_BRIEF_FILE"] = str(other / "nao-existe.md")
                with self.assertRaises(ValueError) as raised:
                    brief_module.load_brief(other)
                self.assertIn("GB_BRIEF_FILE", str(raised.exception))
            finally:
                os.environ.pop("GB_BRIEF_FILE", None)

    def test_two_json_blocks_are_refused_in_portuguese(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "BRIEF.md").write_text("```json\n{}\n```\n\n```json\n{}\n```\n", encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                brief_module.load_brief(tmp)
        self.assertIn("exactly one ```json block", str(raised.exception))


class NotUtf8Tests(unittest.TestCase):
    """Arquivo salvo em cp1252 (Bloco de Notas antigo): recusa em português, sem texto de codec."""

    @staticmethod
    def save_cp1252(path, source):
        Path(path).write_text(Path(source).read_text(encoding="utf-8"), encoding="cp1252", errors="replace")

    def test_brief_not_in_utf8_is_refused_in_portuguese(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.save_cp1252(Path(tmp) / "BRIEF.md", ROOT / "docs" / "BRIEF.md")
            failed = run_cli("brief", "--validate", "--project", tmp, expect=1)
        self.assertEqual("INVALID_DATA", failed["error_code"])
        self.assertIn("BRIEF.md", failed["error"])
        self.assertIn("UTF-8", failed["error"])
        self.assertNotIn("codec", failed["error"])

    def test_rules_not_in_utf8_is_reported_in_portuguese_by_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            self.save_cp1252(Path(tmp) / "RULES.md", ROOT / "docs" / "RULES.md")
            status = run_cli("status", "--project", tmp)
        self.assertIn("RULES.md", status["rules_error"])
        self.assertIn("UTF-8", status["rules_error"])
        self.assertNotIn("codec", status["rules_error"])


class JsonBlockScanTests(unittest.TestCase):
    """O bloco ```json do BRIEF.md: a mesma leitura da regex antiga, em tempo linear."""

    OLD = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)
    CASES = (
        "# B\n\n```json\n{}\n```\n",
        '```json\n{"a": 1}\n```',
        '```json   \n\n  \n{"a": 1}\n```\n',
        "```json\n\n```",
        "```json\n```",
        "```json\n\n\n```",
        "x```json\n{}\n```python\nresto\n",
        "```json {}\n```\n```json\n[1]\n```\n",
        "```json\n{}\n```\n\n```json\n[]\n```\n",
        "```json\n{}\n",
        "```jsonx\n{}\n```",
        "```json\t\r\n{}\r\n```",
        "```json\n```json\n{}\n```\n",
        "sem bloco nenhum",
        "",
    )

    def test_same_blocks_as_the_old_regex(self):
        for raw in self.CASES:
            with self.subTest(raw=raw):
                expected = [(m.start(1), m.end(1)) for m in self.OLD.finditer(raw)]
                self.assertEqual(expected, brief_module.json_block_spans(raw))

    def test_unclosed_fence_with_many_lines_is_linear(self):
        for unit, count in (("\n", 200_000), ("x\n", 200_000), ("```json \n", 50_000)):
            raw = "```json" + unit * count
            with self.subTest(unit=unit):
                small = "```json" + unit * 50
                self.assertEqual(
                    [(m.start(1), m.end(1)) for m in self.OLD.finditer(small)], brief_module.json_block_spans(small)
                )
                spent, _ = best_of(lambda raw=raw: brief_module.json_block_spans(raw), 0.5)
                self.assertLess(spent, 0.5)

    def test_read_json_block_refuses_a_huge_unclosed_fence_quickly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "BRIEF.md"
            path.write_text("# B\n\n```json" + "\n" * 200_000, encoding="utf-8")

            def refused():
                with self.assertRaises(ValueError) as ctx:
                    brief_module.read_json_block(path, missing="sem bloco", syntax="json ruim")
                self.assertEqual("sem bloco", str(ctx.exception))

            spent, _ = best_of(refused, 0.5)
            self.assertLess(spent, 0.5)


class ValidateBriefTests(unittest.TestCase):
    def test_valid_brief_has_no_conflicts(self):
        data, conflicts = loaded(VALID)
        self.assertEqual([], conflicts)
        self.assertEqual(2, len(data["beats"]))

    def test_beat_id_must_match_the_shot_alphabet_and_be_unique(self):
        bad = copy.deepcopy(VALID)
        bad["beats"][0]["id"] = "Abertura Geral"
        with self.assertRaises(ValueError) as raised:
            loaded(bad)
        self.assertIn("id", str(raised.exception))
        repeated = copy.deepcopy(VALID)
        repeated["beats"][1]["id"] = "abertura"
        with self.assertRaises(ValueError) as raised:
            loaded(repeated)
        self.assertIn("appears more than once", str(raised.exception))

    def test_beat_ids_are_valid_shot_values(self):
        data, _ = loaded(VALID)
        parser = build_parser()
        for beat in data["beats"]:
            args = parser.parse_args(["resolve", "--project", ".", "--url", "https://x/y", "--shot", beat["id"]])
            self.assertEqual(beat["id"], args.shot)

    def test_target_is_required_on_every_beat(self):
        bad = copy.deepcopy(VALID)
        bad["beats"][1].pop("target")
        with self.assertRaises(ValueError) as raised:
            loaded(bad)
        self.assertIn("target", str(raised.exception))

    def test_unknown_source_is_refused_and_unknown_keys_are_ignored(self):
        bad = copy.deepcopy(VALID)
        bad["beats"][0]["allowed_sources"] = ["unknown_source"]
        with self.assertRaises(ValueError) as raised:
            loaded(bad)
        self.assertIn("allowed_sources", str(raised.exception))
        extra = copy.deepcopy(VALID)
        extra["beats"][0]["gosto_pessoal"] = "azul"
        extra["campo_novo"] = 7
        data, conflicts = loaded(extra)
        self.assertEqual([], conflicts)
        self.assertNotIn("gosto_pessoal", data["beats"][0]["resolved"])

    def test_duration_hint_stays_between_half_a_second_and_two_minutes(self):
        for value in (0.1, 240):
            bad = copy.deepcopy(VALID)
            bad["beats"][0]["duration_hint_s"] = value
            with self.assertRaises(ValueError):
                loaded(bad)

    def test_stock_true_without_a_stock_bank_is_an_error(self):
        bad = copy.deepcopy(VALID)
        bad["beats"][0]["stock"] = True
        bad["beats"][0]["allowed_sources"] = ["youtube"]
        with self.assertRaises(ValueError) as raised:
            loaded(bad)
        self.assertIn("stock", str(raised.exception))

    def test_stock_false_with_a_stock_bank_is_an_error(self):
        bad = copy.deepcopy(VALID)
        bad["beats"][0]["allowed_sources"] = ["pexels"]
        with self.assertRaises(ValueError) as raised:
            loaded(bad)
        self.assertIn("pexels", str(raised.exception))

    def test_user_declaration_requires_the_rules_declaration(self):
        data = copy.deepcopy(VALID)
        data["rights"]["posture"] = "user_declaration"
        empty = {
            "video_format": "native",
            "copyright": {
                "mode": "per_item_evidence",
                "responsible_person": None,
                "declaration": None,
            },
        }
        with self.assertRaises(ValueError) as raised:
            loaded(data, empty)
        self.assertIn("RULES.md", str(raised.exception))
        filled = copy.deepcopy(empty)
        filled["copyright"] = {
            "mode": "user_declaration",
            "responsible_person": "reviewer",
            "declaration": "Assumo a responsabilidade pelo uso destes materiais.",
        }
        _, conflicts = loaded(data, filled)
        self.assertEqual([], conflicts)

    def test_user_declaration_is_refused_when_the_rules_cannot_be_read(self):
        # RULES.md ausente/ilegível vira rules=None em brief_report: uma postura que
        # transfere responsabilidade não pode passar por falta de arquivo para conferir.
        data = copy.deepcopy(VALID)
        data["rights"]["posture"] = "user_declaration"
        with self.assertRaises(ValueError) as raised:
            loaded(data, None)
        self.assertIn("RULES.md", str(raised.exception))

    def test_format_divergence_is_a_conflict_not_a_failure(self):
        data = copy.deepcopy(VALID)
        data["video"]["delivery"]["format"] = "reels"
        parsed, conflicts = loaded(data, {"video_format": "horizontal", "copyright": {}})
        self.assertEqual(1, len(conflicts))
        self.assertIn("reels", conflicts[0])
        self.assertIn("horizontal", conflicts[0])
        self.assertEqual("reels", parsed["video"]["delivery"]["format"])


class ResolveBeatTests(unittest.TestCase):
    def test_beat_inherits_the_defaults_it_does_not_declare(self):
        data, _ = loaded(VALID)
        resolved = data["beats"][1]["resolved"]
        self.assertEqual(["youtube", "commons", "nasa"], resolved["allowed_sources"])
        self.assertEqual("literal", resolved["intent"])
        self.assertEqual(4, resolved["duration_hint_s"])
        self.assertFalse(resolved["stock"])
        self.assertEqual([], resolved["queries"])

    def test_declared_values_win_over_the_defaults(self):
        data = copy.deepcopy(VALID)
        data["defaults"]["stock"] = True
        data["defaults"]["allowed_sources"] = ["pexels", "pixabay"]
        data["rights"]["stock_allowed"] = True
        data["beats"][0].update({"intent": "illustrative", "duration_hint_s": 8, "allowed_sources": ["pexels"]})
        parsed, _ = loaded(data)
        resolved = parsed["beats"][0]["resolved"]
        self.assertEqual("illustrative", resolved["intent"])
        self.assertEqual(8, resolved["duration_hint_s"])
        self.assertEqual(["pexels"], resolved["allowed_sources"])
        self.assertTrue(resolved["stock"])


class BeatCommandTests(unittest.TestCase):
    def parsed_commands(self, project, beat):
        commands = brief_module.beat_commands(project, beat)
        parser = build_parser()
        out = {}
        for name, line in commands.items():
            if name == "note":  # prosa para o agente, não comando
                continue
            out[name] = parser.parse_args(suggested_argv(line))
        return commands, out

    def test_every_command_parses_and_carries_the_beat_identity(self):
        data, _ = loaded(VALID)
        with tempfile.TemporaryDirectory() as tmp:
            for beat in data["beats"]:
                commands, parsed = self.parsed_commands(tmp, beat["resolved"])
                self.assertEqual({"search", "resolve", "inspect", "preview"}, set(commands))
                # Analisar vem antes de pré-visualizar, nessa ordem, na resposta.
                self.assertLess(list(commands).index("inspect"), list(commands).index("preview"))
                self.assertEqual("inspect", parsed["inspect"].command)
                self.assertEqual(
                    beat["resolved"].get("narration") or beat["resolved"]["target"],
                    parsed["inspect"].query,
                )
                self.assertEqual("search", parsed["search"].command)
                self.assertEqual(beat["resolved"]["intent"], parsed["search"].intent)
                # O `--shot` prometido pelo brief precisa existir também no `search`:
                # sem ele o candidato nunca se liga ao beat sem re-registro por URL.
                self.assertEqual(beat["id"], parsed["search"].shot)
                self.assertFalse(parsed["search"].dry_run)
                self.assertEqual(beat["id"], parsed["resolve"].shot)
                self.assertEqual("preview", parsed["preview"].command)
                # Intervalo não se inventa no brief: quem vê a fonte é que o define.
                self.assertIsNone(parsed["preview"].start)
                self.assertIsNone(parsed["preview"].end)
                self.assertEqual(Path(tmp).resolve(), Path(parsed["search"].project).resolve())

    def test_narration_travels_verbatim_into_preview(self):
        data, _ = loaded(VALID)
        with tempfile.TemporaryDirectory() as tmp:
            _, parsed = self.parsed_commands(tmp, data["beats"][0]["resolved"])
            self.assertEqual("Em abril o céu escureceu no meio da tarde.", parsed["preview"].narration)

    def test_a_beat_without_a_searchable_source_gets_a_note_instead_of_search(self):
        data = copy.deepcopy(VALID)
        data["beats"][0]["allowed_sources"] = ["instagram", "local"]
        parsed, _ = loaded(data)
        with tempfile.TemporaryDirectory() as tmp:
            commands, _ = self.parsed_commands(tmp, parsed["beats"][0]["resolved"])
            self.assertNotIn("search", commands)
            self.assertIn("instagram", commands["note"])
            self.assertIn("resolve", commands["note"])

    def test_a_beat_without_narration_omits_the_flag(self):
        data = copy.deepcopy(VALID)
        data["beats"][0]["narration"] = None
        parsed, _ = loaded(data)
        with tempfile.TemporaryDirectory() as tmp:
            commands = brief_module.beat_commands(tmp, parsed["beats"][0]["resolved"])
            self.assertNotIn("--narration", commands["preview"])


class BeatProgressTests(unittest.TestCase):
    def test_candidates_link_to_the_beat_by_shot(self):
        data, _ = loaded(VALID)
        items = [
            {"id": "youtube:aaa:shot:abertura", "shot": "abertura"},
            {"id": "youtube:bbb"},
        ]
        progress = brief_module.beat_progress(data["beats"], items)
        self.assertEqual(["youtube:aaa:shot:abertura"], progress["abertura"])
        self.assertEqual([], progress["reacao-publico"])


class BlockedBeatTests(unittest.TestCase):
    """Beat travado espera um fato da pessoa; ele não é "ainda vou buscar"."""

    def blocked(self):
        data = copy.deepcopy(VALID)
        data["beats"][0]["blocked_reason"] = "Falta o link da página que o print tem que mostrar."
        return data

    def test_blocked_reason_is_optional_and_defaults_to_none(self):
        data, _ = loaded(VALID)
        self.assertIsNone(data["beats"][0]["resolved"]["blocked_reason"])

    def test_blocked_reason_has_to_be_text(self):
        data = copy.deepcopy(VALID)
        data["beats"][0]["blocked_reason"] = 7
        with self.assertRaises(ValueError) as caught:
            loaded(data)
        self.assertIn("blocked_reason", str(caught.exception))

    def test_a_blocked_beat_is_neither_covered_nor_missing(self):

        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, self.blocked())
            state = brief_state(tmp, None, [])
        assert state is not None
        missing, blocked = state["missing"], state["blocked"]
        assert isinstance(missing, list) and isinstance(blocked, list)
        self.assertEqual(2, state["beats"])
        self.assertEqual(0, state["covered"])
        self.assertEqual(["reacao-publico"], [b["id"] for b in missing])
        self.assertEqual(["abertura"], [b["id"] for b in blocked])
        self.assertEqual(state["beats"], int(state["covered"]) + len(missing) + len(blocked))

    def test_the_rung_asks_the_human_instead_of_promising_a_search(self):

        state = {
            "project": "/tmp/projeto",
            "counts": dict.fromkeys(("candidates", "previews", "pending", "approved"), 0),
            "brief": {
                "beats": 2,
                "covered": 0,
                "missing": [{"id": "reacao-publico", "search": None}],
                "blocked": [{"id": "abertura", "reason": "Falta o link da página.", "target": "print"}],
                "conflicts": [],
            },
        }
        action = next_action(state)
        self.assertEqual("brief-blocked", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertIn("abertura", action["for_human"])
        self.assertIn("Falta o link", action["for_human"])
        self.assertNotIn("I will search", action["for_human"])
        self.assertIsNone(action["command"])

    def test_status_reports_the_blocked_count(self):

        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            write_brief(tmp, self.blocked())
            payload = run_cli("status", "--project", tmp)
        self.assertEqual({"beats": 2, "covered": 0, "missing": 1, "blocked": 1}, payload["summary"]["brief"])
        self.assertEqual("brief-blocked", payload["summary"]["do"]["step"])

    def test_the_brief_command_lists_the_blocked_beat_as_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, self.blocked())
            payload = run_cli("brief", "--project", tmp)
        self.assertEqual(
            {"beats": 2, "covered": 0, "missing": 1, "blocked": 1},
            payload["coverage"],
        )
        self.assertTrue(any("is blocked, waiting for you" in problem for problem in payload["summary"]["problems"]))


class RejectedCandidatesDoNotCoverABeatTests(unittest.TestCase):
    """Cobertura conta material vivo: todo candidato rejeitado deixa o beat descoberto."""

    def test_beat_progress_skips_rejected_candidates(self):
        data, _ = loaded(VALID)
        items = [
            {"id": "youtube:aaa", "shot": "abertura", "approval": {"status": "rejected"}},
            {"id": "youtube:bbb", "shot": "reacao-publico", "approval": {"status": "approved"}},
        ]
        progress = brief_module.beat_progress(data["beats"], items)
        self.assertEqual([], progress["abertura"])
        self.assertEqual(["youtube:bbb"], progress["reacao-publico"])

    def test_a_beat_whose_candidates_were_all_rejected_goes_back_to_missing(self):

        items = [{"id": "youtube:aaa", "shot": "abertura", "approval": {"status": "rejected"}}]
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            state = brief_state(tmp, None, items)
        assert state is not None
        missing = state["missing"]
        assert isinstance(missing, list)
        self.assertEqual(0, state["covered"])
        self.assertEqual({"reacao-publico", "abertura"}, {b["id"] for b in missing})


class StockOnlyBeatWithoutKeyTests(unittest.TestCase):
    """Sem chave de API o problema é o ambiente; a pergunta certa é pela chave."""

    def setUp(self):
        self.saved = {key: os.environ.pop(key, None) for key in ("PEXELS_API_KEY", "PIXABAY_API_KEY")}

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def brief(self):
        data = copy.deepcopy(VALID)
        data["rights"]["stock_allowed"] = True
        data["beats"][0]["allowed_sources"] = ["pexels", "pixabay"]
        data["beats"][0]["stock"] = True
        return data

    def resolved(self):
        data, _ = loaded(self.brief())
        return data["beats"][0]["resolved"]

    def test_the_beat_reports_which_key_is_missing(self):
        entries = brief_module.missing_provider_keys(self.resolved())
        self.assertEqual(
            [
                {"provider": "pexels", "env_key": "PEXELS_API_KEY"},
                {"provider": "pixabay", "env_key": "PIXABAY_API_KEY"},
            ],
            entries,
        )
        self.assertTrue(brief_module.provider_unavailable(self.resolved()))

    def test_the_commands_drop_search_and_never_suggest_resolve_url(self):
        commands = brief_module.beat_commands("/tmp/projeto", self.resolved())
        self.assertNotIn("search", commands)
        self.assertNotIn("resolve", commands)
        self.assertIn("PEXELS_API_KEY", commands["note"])
        self.assertIn(".env", commands["note"])

    def test_a_configured_key_brings_the_search_back(self):
        os.environ["PEXELS_API_KEY"] = "chave-de-teste"
        commands = brief_module.beat_commands("/tmp/projeto", self.resolved())
        self.assertIn("search", commands)
        self.assertIn("--provider pexels", commands["search"])
        # Continua sem `resolve --url`: banco não tem página para colar.
        self.assertNotIn("resolve", commands)

    def test_validate_warns_without_calling_the_brief_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, self.brief())
            payload = run_cli("brief", "--validate", "--project", tmp)
        self.assertTrue(payload["valid"])
        self.assertTrue(any("pexels" in w and "abertura" in w for w in payload["warnings"]))
        self.assertTrue(any("PEXELS_API_KEY" in w for w in payload["warnings"]))

    def test_the_rung_asks_for_the_key_not_for_the_company_or_the_date(self):

        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            write_brief(tmp, self.brief())
            phrase = run_cli("status", "--project", tmp)["summary"]["do"]["for_human"]
        self.assertIn("PEXELS_API_KEY", phrase)
        self.assertIn(".env", phrase)
        self.assertNotIn("the company", phrase)
        self.assertNotIn("the date", phrase)

    def test_the_beat_view_of_the_brief_says_the_same_thing(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, self.brief())
            payload = run_cli("brief", "--beat", "abertura", "--project", tmp)
        commands = payload["beats"][0]["commands"]
        self.assertNotIn("resolve", commands)
        self.assertIn("PEXELS_API_KEY", commands["note"])
        self.assertIn("PEXELS_API_KEY", payload["summary"]["next"])


class BriefCommandTests(unittest.TestCase):
    def test_both_subcommands_are_summarised_and_take_project(self):
        for name in ("init-brief", "brief"):
            self.assertIn(name, SUMMARIES)
            parser = build_parser()
            args = parser.parse_args([name, "--project", "."])
            self.assertEqual(name, args.command)

    def test_init_brief_copies_the_template_and_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli("init-brief", "--project", tmp)
            self.assertTrue(Path(result["brief"]).is_file())
            self.assertEqual(
                TEMPLATE.read_text(encoding="utf-8"),
                (Path(tmp) / "BRIEF.md").read_text(encoding="utf-8"),
            )
            again = run_cli("init-brief", "--project", tmp, expect=1)
            self.assertIn("already exists", again["error"])

    def test_brief_puts_the_summary_first_and_lists_ready_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            result = run_cli("brief", "--project", tmp)
            self.assertEqual("summary", next(iter(result)))
            self.assertEqual(["line", "problems", "next"], list(result["summary"]))
            # `next` vem da mesma escada de `status` (guidance.next_action): nenhum
            # beat tem candidato ainda, então o passo é buscar pelo primeiro.

            self.assertTrue(result["summary"]["next"])
            self.assertEqual(
                "brief-search",
                next_action(
                    {
                        "project": tmp,
                        "brief": {
                            "beats": 2,
                            "covered": 0,
                            "missing": [{"id": "abertura", "search": None}],
                            "conflicts": [],
                        },
                    }
                )["step"],
            )
            self.assertEqual(2, len(result["beats"]))
            first = result["beats"][0]
            self.assertEqual("abertura", first["id"])
            self.assertIn("resolved", first)
            self.assertIn("--shot abertura", first["commands"]["resolve"])
            self.assertEqual([], first["candidates"])
            self.assertEqual([], result["conflicts"])

    def test_validate_only_reports_health_without_the_command_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            result = run_cli("brief", "--project", tmp, "--validate")
            self.assertTrue(result["valid"])
            self.assertEqual(2, result["beats"])
            broken = copy.deepcopy(VALID)
            broken["beats"][0]["target"] = ""
            write_brief(tmp, broken)
            failure = run_cli("brief", "--project", tmp, "--validate", expect=1)
            self.assertIn("target", failure["error"])

    def test_validate_does_not_call_a_brief_with_problems_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = copy.deepcopy(VALID)
            data["rights"]["stock_allowed"] = False
            data["defaults"]["stock"] = True
            data["defaults"]["allowed_sources"] = ["pexels"]
            write_brief(tmp, data)
            result = run_cli("brief", "--project", tmp, "--validate")
            self.assertTrue(result["summary"]["problems"])
            self.assertNotIn("is valid", result["summary"]["line"])
            self.assertIn("brief --validate", result["summary"]["next"])

    def test_init_brief_writes_the_file_that_brief_will_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "briefs" / "video-01.md"
            result = run_cli("init-brief", "--project", tmp, env={"GB_BRIEF_FILE": str(target)})
            self.assertTrue(target.is_file())
            self.assertFalse((Path(tmp) / "BRIEF.md").exists())
            self.assertEqual(target.resolve(), Path(result["brief"]).resolve())

    def test_beat_filter_selects_one_beat_and_names_the_valid_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            result = run_cli("brief", "--project", tmp, "--beat", "abertura")
            self.assertEqual(1, len(result["beats"]))
            self.assertEqual("abertura", result["beats"][0]["id"])
            missing = run_cli("brief", "--project", tmp, "--beat", "inexistente", expect=1)
            self.assertIn("reacao-publico", missing["error"])

    def test_brief_never_creates_the_project_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            run_cli("brief", "--project", tmp)
            self.assertFalse((Path(tmp) / "brolls").exists())


class BriefDocumentationTests(unittest.TestCase):
    def test_interview_reference_and_slash_command_ship_with_the_plugin(self):
        interview = ROOT / "references" / "interview.md"
        command = ROOT / "commands" / "get-brolls-brief.md"
        self.assertTrue(interview.is_file())
        self.assertTrue(command.is_file())
        body = interview.read_text(encoding="utf-8")
        self.assertIn("type: reference", body)
        self.assertIn("reply-templates.md", body)
        self.assertIn("approve --candidate", body)
        self.assertIn("brief --validate", body)
        head = command.read_text(encoding="utf-8")
        self.assertIn("name: get-brolls-brief", head)
        self.assertIn("references/interview.md", head)

    def test_both_skills_mention_the_interview_before_searching(self):
        for path in SKILLS:
            body = path.read_text(encoding="utf-8")
            self.assertIn("BRIEF.md", body)
            self.assertIn("/get-brolls:get-brolls-brief", body)

    def test_the_lazy_interview_case_is_in_the_eval_corpus(self):
        case = ROOT / "eval/corpus/brief-lazy-interview.md"
        self.assertTrue(case.is_file())
        body = case.read_text(encoding="utf-8")
        self.assertIn("## Script", body)
        self.assertIn("## Answer key", body)
        self.assertIn("stock", body)


if __name__ == "__main__":
    unittest.main()
