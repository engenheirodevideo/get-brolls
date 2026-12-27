"""Pino de caracterização de `read_json_block` e dos dois chamadores que ele substitui.

`getbrolls.brief.load_brief` e `getbrolls.rules.read_rules_block` compartilham a mesma
extração de "exatamente um bloco ```json", mas com textos de erro diferentes. Este
teste fixa tipo de exceção + mensagem, caractere a caractere, para os dois chamadores
nos três modos de falha (nenhum bloco, JSON inválido, e — só em `rules` — bloco que não
é objeto) e para o caminho de sucesso, para garantir que a extração do helper
compartilhado não mudou nenhum comportamento observável.
"""

import os
import tempfile
import unittest
from pathlib import Path

# A pasta pessoal da skill vai para um temporário: nenhum teste toca ~/.getbrolls.
import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (efeito de import: insere scripts/ em sys.path)  # pylint: disable=unused-import

from getbrolls import brief as brief_module
from getbrolls import rules as rules_module

BRIEF_MISSING = (
    "BRIEF.md must have exactly one ```json block. Delete the extra blocks, "
    "or run `init-brief` in a clean folder to start from a template."
)
BRIEF_SYNTAX = (
    "The json block in BRIEF.md has a typing mistake (an extra comma or quote). "
    "Fix that line and run `brief --validate` again."
)
RULES_MISSING = (
    "RULES.md must have exactly one ```json block. Delete the extra blocks, "
    "or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
RULES_SYNTAX = (
    "The json block in RULES.md has a typing mistake (an extra comma or quote). "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
RULES_NOT_OBJECT = (
    "The json block in RULES.md must be an object in braces. "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class LoadBriefJsonBlockTests(unittest.TestCase):
    """`getbrolls.brief.load_brief`, isolado da checagem de existência do arquivo."""

    def setUp(self):

        # Ciclo de vida cobre o teste (ou a classe) inteiro; a limpeza já é feita via addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "BRIEF.md"

    def _load(self):
        # load_brief() lê `brief_path(project)`; usamos GB_BRIEF_FILE para apontar
        # direto ao arquivo do teste sem depender do layout de projeto.

        old = os.environ.get("GB_BRIEF_FILE")
        os.environ["GB_BRIEF_FILE"] = str(self.path)
        try:
            return brief_module.load_brief(str(self.path.parent))
        finally:
            if old is None:
                os.environ.pop("GB_BRIEF_FILE", None)
            else:
                os.environ["GB_BRIEF_FILE"] = old

    def test_no_block_raises_missing_message(self):
        write(self.path, "# Brief\n\nSem bloco nenhum.\n")
        with self.assertRaises(ValueError) as context:
            self._load()
        self.assertEqual(BRIEF_MISSING, str(context.exception))

    def test_two_blocks_raises_missing_message(self):
        write(
            self.path,
            '# Brief\n\n```json\n{"a": 1}\n```\n\nOutro:\n\n```json\n{"b": 2}\n```\n',
        )
        with self.assertRaises(ValueError) as context:
            self._load()
        self.assertEqual(BRIEF_MISSING, str(context.exception))

    def test_invalid_json_raises_syntax_message(self):
        write(self.path, '# Brief\n\n```json\n{"a": 1,}\n```\n')
        with self.assertRaises(ValueError) as context:
            self._load()
        self.assertEqual(BRIEF_SYNTAX, str(context.exception))

    def test_success_returns_the_decoded_value(self):
        write(self.path, '# Brief\n\n```json\n{"a": 1, "b": [1, 2]}\n```\n')
        self.assertEqual({"a": 1, "b": [1, 2]}, self._load())


class ReadRulesBlockTests(unittest.TestCase):
    """`getbrolls.rules.read_rules_block` recebe o path direto, sem passos extras."""

    def setUp(self):

        # Ciclo de vida cobre o teste (ou a classe) inteiro; a limpeza já é feita via addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "RULES.md"

    def test_no_block_raises_missing_message(self):
        write(self.path, "# Regras\n\nSem bloco nenhum.\n")
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_MISSING, str(context.exception))

    def test_two_blocks_raises_missing_message(self):
        write(
            self.path,
            '# Regras\n\n```json\n{"a": 1}\n```\n\nOutro:\n\n```json\n{"b": 2}\n```\n',
        )
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_MISSING, str(context.exception))

    def test_invalid_json_raises_syntax_message(self):
        write(self.path, '# Regras\n\n```json\n{"a": 1,}\n```\n')
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_SYNTAX, str(context.exception))

    def test_non_object_raises_not_object_message(self):
        write(self.path, "# Regras\n\n```json\n[1, 2, 3]\n```\n")
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_NOT_OBJECT, str(context.exception))

    def test_success_returns_the_decoded_object(self):
        write(self.path, '# Regras\n\n```json\n{"a": 1, "b": [1, 2]}\n```\n')
        self.assertEqual({"a": 1, "b": [1, 2]}, rules_module.read_rules_block(self.path))


if __name__ == "__main__":
    unittest.main()
