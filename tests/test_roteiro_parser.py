"""ROTEIRO.md: restricted frontmatter (a closed subset), scenes, directives and estimate."""

import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import roteiro

VALID_HEAD = [
    "---",
    "type: roteiro",
    "genero: reels",
    'aspecto: "9:16"',
    "duracao_alvo_s: 45",
    'tema: "AI: editing reels #1"',
    "legenda: true",
    "---",
]


class FrontmatterTests(unittest.TestCase):
    def test_valid_frontmatter(self):
        meta, body, errors = roteiro.parse_frontmatter([*VALID_HEAD, "## Hook"])
        self.assertEqual(errors, [])
        self.assertEqual(body, 8)
        self.assertEqual(meta["genero"], "reels")
        self.assertEqual(meta["aspecto"], "9:16")
        self.assertEqual(meta["duracao_alvo_s"], 45)
        self.assertEqual(meta["tema"], "AI: editing reels #1")
        self.assertIs(meta["legenda"], True)
        self.assertEqual(meta["status"], "draft")

    def test_defaults_aspect_from_genre(self):
        head = [line for line in VALID_HEAD if not line.startswith("aspecto")]
        meta, _, errors = roteiro.parse_frontmatter(head)
        self.assertEqual(errors, [])
        self.assertEqual(meta["aspecto"], "9:16")

    def test_comment_lines_are_ignored(self):
        head = [*VALID_HEAD[:2], "# comment", *VALID_HEAD[2:]]
        _, _, errors = roteiro.parse_frontmatter(head)
        self.assertEqual(errors, [])

    def test_a_huge_duration_is_a_field_error_not_an_exception(self):
        for digits in ("9" * 5000, "9" * 12):
            head = [line for line in VALID_HEAD if not line.startswith("duracao")]
            head.insert(4, "duracao_alvo_s: " + digits)
            with self.subTest(digits=len(digits)):
                _, _, errors = roteiro.parse_frontmatter(head)
                self.assertEqual(1, len(errors))
                self.assertIn("duracao_alvo_s", errors[0][1])
                self.assertIn("from 5 to 600", errors[0][1])

    def test_errors_carry_line_numbers(self):
        cases = {
            "genero: vsl": "genero",
            'aspecto: "4:5"': "aspecto",
            "duracao_alvo_s: 3": "duracao_alvo_s",
            "duracao_alvo_s: ²": "duracao_alvo_s",
            "legenda: maybe": "legenda",
            "cliente: Acme Corp": "slug",
            "estilo: ramp_and_whip": "slug",
            "Tema: other": "key `Tema`: use `tema`",
            "  - item": "a list",
            "status: recorded": "status",
        }
        for line, fragment in cases.items():
            with self.subTest(line=line):
                # Takes out the valid line of the same key: the error has to come from the rule of the field,
                # not from "repeated key".
                key = line.split(":", maxsplit=1)[0].strip()
                head = [x for x in VALID_HEAD[:-1] if not x.startswith(key + ":")] + [line, "---"]
                _, _, errors = roteiro.parse_frontmatter(head)
                self.assertTrue(errors, line)
                self.assertEqual(errors[0][0], len(head) - 1)
                self.assertIn(fragment, errors[0][1])
                self.assertNotIn("is repeated", errors[0][1])

    def test_obsidian_properties_are_ignored_with_their_lists(self):
        head = [
            *VALID_HEAD[:-1],
            "created: 2026-09-26",
            "updated: 2026-09-26",
            "tags:",
            "  - get-brolls",
            "  - reels",
            "aliases:",
            "- Script of the reel",
            "",
            "  - another name",
            "cssclasses: [wide]",
            "Data de publicação: 2026-10-01",
            "publish: false",
            "---",
        ]
        meta, body, errors = roteiro.parse_frontmatter([*head, "## Hook"])
        self.assertEqual([], errors)
        self.assertEqual(len(head), body)
        self.assertEqual({"genero", "aspecto", "duracao_alvo_s", "tema", "legenda", "status"}, set(meta))

    def test_typos_of_get_brolls_keys_are_errors_with_a_suggestion(self):
        cases = {
            "Tema: other": "key `Tema`: use `tema`",
            "LEGENDA: false": "key `LEGENDA`: use `legenda`",
            "duração_alvo_s: 30": "key `duração_alvo_s`: use `duracao_alvo_s`",
            "Duracao Alvo S: 30": "key `Duracao Alvo S`: use `duracao_alvo_s`",
            "direção: ramp-and-whip": '"direção" is now called "estilo": replace `direção:` with `estilo:`',
            "legendas: false": "unknown key `legendas`: did you mean `legenda`?",
            'aspeto: "16:9"': "unknown key `aspeto`: did you mean `aspecto`?",
            "client: acme": "unknown key `client`: did you mean `cliente`?",
        }
        for line, message in cases.items():
            with self.subTest(line=line):
                head = [*VALID_HEAD[:-1], line, "---"]
                _, _, errors = roteiro.parse_frontmatter(head)
                self.assertEqual([(len(head) - 1, message)], errors)

    def test_space_before_the_colon_is_the_same_key(self):
        head = [x for x in VALID_HEAD if not x.startswith(("legenda", "aspecto"))]
        head = [*head[:-1], "legenda : false", 'aspecto  : "16:9"', "---"]
        meta, _, errors = roteiro.parse_frontmatter(head)
        self.assertEqual([], errors)
        self.assertEqual((False, "16:9"), (meta["legenda"], meta["aspecto"]))

    def test_blank_or_null_client_and_direction_are_absent(self):
        for value in ("", " null", " ~", ' ""'):
            with self.subTest(value=value):
                meta, _, errors = roteiro.parse_frontmatter([*VALID_HEAD[:-1], f"cliente:{value}", "---"])
                self.assertEqual([], errors)
                self.assertNotIn("cliente", meta)

    def test_a_list_under_a_get_brolls_key_is_still_an_error(self):
        head = [*VALID_HEAD[:-1], "tags: x", "status: draft", "  - item", "---"]
        _, _, errors = roteiro.parse_frontmatter(head)
        self.assertEqual([(len(head) - 1, errors[0][1])], errors)
        self.assertIn("a list", errors[0][1])

    def test_client_and_direction_are_slugs_in_meta(self):
        head = [*VALID_HEAD[:-1], "cliente: acme-corp", 'estilo: "ramp-and-whip"', "---"]
        meta, _, errors = roteiro.parse_frontmatter(head)
        self.assertEqual([], errors)
        self.assertEqual(("acme-corp", "ramp-and-whip"), (meta["cliente"], meta["estilo"]))
        meta, _, _ = roteiro.parse_frontmatter(VALID_HEAD)
        self.assertNotIn("cliente", meta)
        self.assertNotIn("estilo", meta)

    def test_empty_value_is_error(self):
        head = [line for line in VALID_HEAD if not line.startswith("tema")]
        head = [*head[:-1], "tema:", "---"]
        _, _, errors = roteiro.parse_frontmatter(head)
        self.assertIn("needs a value", errors[0][1])

    def test_repeated_key_is_error(self):
        head = [*VALID_HEAD[:-1], "genero: reels", "---"]
        _, _, errors = roteiro.parse_frontmatter(head)
        self.assertIn("is repeated", errors[0][1])

    def test_missing_required_and_missing_fence(self):
        _, _, errors = roteiro.parse_frontmatter(["---", "type: roteiro", "---"])
        messages = " ".join(m for _, m in errors)
        self.assertIn("genero", messages)
        self.assertIn("tema", messages)
        _, _, errors = roteiro.parse_frontmatter(["## Hook"])
        self.assertIn("---", errors[0][1])

    def test_fold(self):
        self.assertEqual(roteiro.fold("  Música ÉPICA "), "musica epica")


# One line stays in Portuguese, with accents: scripts in Portuguese go through the same parser.
BODY = """
## Hook <!-- c01 -->
[A-ROLL]
[LETTERING: "The AI edited | in 3 min" | neon]
Você não precisa passar 4 horas editando.

## Problem <!-- c02 -->
[b-roll: timeline full of cuts]
Everybody gets stuck [laughs] in the same part.
[text](https://example.com) and [[Note]] stay in the line.

## Proof
[FRAME SPLIT: screen of get-brolls | Presenter]
[sfx: whoosh]
[hf:zoom-in: 1.2]
I say the topic and it delivers.
"""


def _doc(body=BODY):
    return "\n".join(VALID_HEAD) + "\n" + body


class SceneTests(unittest.TestCase):
    def test_parses_scenes_directives_and_speech(self):
        doc = roteiro.parse(_doc(), plugins=frozenset({"hf"}))
        self.assertEqual([s.title for s in doc.scenes], ["Hook", "Problem", "Proof"])
        self.assertEqual([s.scene_id for s in doc.scenes], ["c01", "c02", None])
        hook, problem, proof = doc.scenes
        self.assertEqual(hook.layout.kind, "A-ROLL")
        self.assertEqual(hook.layers[0].kind, "LETTERING")
        self.assertEqual(hook.layers[0].args, ("The AI edited | in 3 min", "neon"))
        self.assertEqual(problem.layout.kind, "BROLL")
        self.assertEqual(problem.layout.args, ("timeline full of cuts",))
        self.assertIn("[laughs]", problem.speech)
        self.assertIn("[[Note]]", problem.speech)
        self.assertEqual(proof.layout.kind, "SPLIT")
        self.assertEqual(proof.layout.args, ("screen of get-brolls", "Presenter"))
        self.assertEqual(proof.layers[0].kind, "SFX")
        self.assertEqual(proof.extensions[0].plugin, "hf")
        self.assertEqual(proof.extensions[0].name, "zoom-in")
        self.assertEqual(proof.extensions[0].args, ("1.2",))
        self.assertEqual(proof.line, 20)

    def test_direction_directives_are_reserved(self):
        for line in (
            "[DIRECAO: cut-on-the-beat]",
            "[direção: breath]",
            "[Transição: whip]",
            "[TRANSICAO]",
            "[ritmo: fast]",
            "[VELOCIDADE: 2x]",
            "[direcao:whip]",
        ):
            with self.subTest(line=line), self.assertRaises(roteiro.RoteiroError) as caught:
                roteiro.parse(_doc(f"## A\n[A-ROLL]\n{line}\nHi.\n"), plugins=frozenset())
            self.assertIn("is reserved for the next version", str(caught.exception))

    def test_reserved_names_without_a_colon_are_refused_too(self):
        for line in ("[TRANSIÇÃO whip]", "[velocidade 2x]", "[RITMO — fast]", "[direção breath]"):
            with self.subTest(line=line), self.assertRaises(roteiro.RoteiroError) as caught:
                roteiro.parse(_doc(f"## A\n[A-ROLL]\n{line}\nHi.\n"), plugins=frozenset())
            self.assertIn("is reserved for the next version", str(caught.exception))

    def test_a_note_that_only_starts_like_a_reserved_name_is_still_a_note(self):
        body = "## A\n[A-ROLL]\n[ritmo acelerado aqui]\n[velocidade da luz]\nHi.\n"
        doc = roteiro.parse(_doc(body), plugins=frozenset())
        self.assertEqual(("ritmo acelerado aqui", "velocidade da luz"), doc.scenes[0].notes)

    def test_directive_errors(self):
        cases = {
            "## Nothing on screen\nOnly a line.\n": "layout",
            "## Two\n[A-ROLL]\n[BROLL: x]\n": "more than one layout",
            "## X\n[SPLTI: a | b]\n": "SPLIT",
            "## X\n[SPLIT: one side only]\n": "two sides",
            "## X\n[BROLL]\n": "needs a target",
            "## X\n[A-ROLL]\n[LETTERING: no quotes]\n": "in quotes",
            "## X <!-- c01 -->\n[A-ROLL]\n## Y <!-- c01 -->\n[A-ROLL]\n": "c01",
            "loose words before\n## X\n[A-ROLL]\n": "text outside a scene",
        }
        for body, fragment in cases.items():
            with self.subTest(body=body):
                with self.assertRaises(roteiro.RoteiroError) as ctx:
                    roteiro.parse(_doc("\n" + body))
                self.assertIn(fragment, str(ctx.exception))
                self.assertTrue(all(n > 0 for n, _ in ctx.exception.errors))

    def test_duplicate_id_names_both_lines(self):
        body = "\n## X <!-- c01 -->\n[A-ROLL]\n## Y <!-- c01 -->\n[A-ROLL]\n"
        with self.assertRaises(roteiro.RoteiroError) as ctx:
            roteiro.parse(_doc(body))
        self.assertIn("lines 10 and 12", str(ctx.exception))

    def test_three_digit_ids_and_h1(self):
        doc = roteiro.parse(_doc("\n# Title of the video\n## X <!-- c100 -->\n[A-ROLL]\n"))
        self.assertEqual(doc.scenes[0].scene_id, "c100")

    def test_markdown_lines_are_never_directives(self):
        body = "\n## X\n[A-ROLL]\n- [ ] task\n[link](https://a.b)\n[[Wiki]]\n"
        doc = roteiro.parse(_doc(body))
        self.assertIn("- [ ] task", doc.scenes[0].speech)


class EstimateTests(unittest.TestCase):
    def test_formula_minimum_and_notes(self):
        self.assertEqual(roteiro.estimate(""), (2.0, False))
        self.assertEqual(roteiro.estimate("one word"), (1.5, False))
        self.assertEqual(roteiro.estimate(" ".join(["word"] * 25)), (10.0, False))
        self.assertEqual(roteiro.estimate("two words [laughs] [long pause here]"), (1.5, False))

    def test_cap_and_target_warning(self):
        duration, over = roteiro.estimate(" ".join(["word"] * 400))
        self.assertEqual((duration, over), (120.0, True))
        long_body = "\n## X\n[A-ROLL]\n" + " ".join(["word"] * 400) + "\n"
        doc = roteiro.parse(_doc(long_body))
        text = " ".join(doc.warnings)
        self.assertIn("split the scene", text)
        self.assertIn("duracao_alvo_s", text)


class ObsidianCommentTests(unittest.TestCase):
    """`%%comment%%` vanishes in the reading view of Obsidian: the review would miss text that becomes a line."""

    MESSAGE = "an Obsidian comment (%%) hides text from the review"

    def test_percent_in_the_frontmatter_is_not_a_comment(self):
        text = "\n".join(VALID_HEAD).replace("editing reels #1", "100%% right") + "\n\n## A\n[A-ROLL]\nHi.\n"
        self.assertEqual(roteiro.parse(text, plugins=frozenset()).meta["tema"], "AI: 100%% right")

    def test_percent_comment_anywhere_in_the_body_is_an_error(self):
        cases = {
            "\n## A\n[A-ROLL]\nHi %%hidden%% bye.\n": 12,
            "\n## A\n[A-ROLL]\n%%\nhidden\n%%\n": 12,
            "\n## A %%x%%\n[A-ROLL]\nHi.\n": 10,
            "\n# Title %%x%%\n## A\n[A-ROLL]\n": 10,
        }
        for body, line in cases.items():
            with self.subTest(body=body):
                with self.assertRaises(roteiro.RoteiroError) as ctx:
                    roteiro.parse(_doc(body), plugins=frozenset())
                self.assertIn(f"line {line}: {self.MESSAGE}", str(ctx.exception))


class TakePrefixTests(unittest.TestCase):
    """A take that starts with `a-`/`b-` would collide with the name of the side of the SPLIT (`c03-a-t2`)."""

    def test_take_starting_with_a_side_prefix_is_rejected(self):
        for take in ("a-1", "B-final"):
            with self.subTest(take=take):
                with self.assertRaises(roteiro.RoteiroError) as ctx:
                    roteiro.parse(_doc(f"\n## A\n[A-ROLL: {take}]\n"), plugins=frozenset())
                self.assertIn(f'take "{take.lower()}" starts with "a-" or "b-"', str(ctx.exception))
        self.assertIsNotNone(roteiro.take_problem("a-1"))
        self.assertIsNone(roteiro.take_problem("ab-1"))
        self.assertIsNone(roteiro.take_problem("t-a"))


class ExtensionQuotedTests(unittest.TestCase):
    def test_extension_arguments_keep_their_quoted_flags(self):
        text = _doc('\n## A\n[A-ROLL]\n[hf:zoom-in: "1.2" | strong]\nHi.\n')
        ext = roteiro.parse(text, plugins=frozenset({"hf"})).scenes[0].extensions[0]
        self.assertEqual((ext.args, ext.quoted), (("1.2", "strong"), (True, False)))
