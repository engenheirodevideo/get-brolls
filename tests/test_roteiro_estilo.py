"""Header key `estilo:` (it was `direcao:`): the refusal of the old name gives the new one; the plan goes to shape 3."""

import unittest

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import roteiro_frontmatter, roteiro_plan
from getbrolls.sdk import schemas

HEAD = ["---", "type: roteiro", "genero: reels", "tema: x"]


class EstiloTests(unittest.TestCase):
    def test_direcao_points_to_estilo(self):
        meta, _, errors = roteiro_frontmatter.parse_frontmatter([*HEAD, "direcao: ramp-and-whip", "---"])
        self.assertNotIn("direcao", meta)
        self.assertIn((5, '"direcao" is now called "estilo": replace `direcao:` with `estilo:`'), errors)
        _, _, errors = roteiro_frontmatter.parse_frontmatter([*HEAD, "Direção: ramp", "---"])
        self.assertIn((5, '"Direção" is now called "estilo": replace `Direção:` with `estilo:`'), errors)

    def test_estilo_is_a_slug_key(self):
        meta, _, errors = roteiro_frontmatter.parse_frontmatter([*HEAD, "estilo: tight-pacing", "---"])
        self.assertEqual(([], "tight-pacing"), (errors, meta["estilo"]))
        _, _, errors = roteiro_frontmatter.parse_frontmatter([*HEAD, "estilo: Tight Pacing", "---"])
        self.assertTrue(any('"estilo" must be a slug' in message for _, message in errors), errors)

    def test_the_plan_and_export_versions(self):
        self.assertEqual(
            (3, 1, 2), (roteiro_plan.plan_version(), roteiro_plan.HASH_VERSION, schemas.version("export_plan"))
        )
        self.assertEqual("estilo", roteiro_plan.META_KEYS[-1])
        self.assertNotIn("direcao", roteiro_plan.META_KEYS)
