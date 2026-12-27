"""Smoke test of triggering: the description of SKILL.md covers the words that a
person really uses.

It does not simulate the skill router. It only makes sure that, for each typical phrase
of the corpus, its trigger word is written in the description. Without it, the best
flow in the world never gets to run.
"""

import re
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import SKILLS

# (phrase that the person writes, trigger word that must be in the description)
PHRASES = [
    ("preciso de uns vídeos de apoio pro meu Reel", "vídeos de apoio"),
    ("me acha um corte do CEO falando sobre Marte", "corte do X falando Y"),
    ("quero um print da tela do site deles", "print da tela"),
    ("junta umas imagens de apoio pra essa aula", "imagens de apoio"),
    ("coleta b-roll pro vídeo novo", "b-roll"),
    ("preciso de footage de enchente em São Paulo", "footage"),
    ("arruma cutaways pra essa entrevista", "cutaways"),
    ("preciso de inserts pra cobrir o corte", "inserts"),
    ("baixa um stock video de café", "stock video"),
    ("pega umas screen grabs da matéria", "screen grabs"),
    ("collect some b-roll for the new video", "b-roll"),
    ("I need supporting footage for this lesson", "supporting footage"),
    ("find me a clip of the CEO talking about chips", "a clip of X talking about Y"),
    ("get a screenshot of a website for the intro", "a screenshot of a website"),
    ("grab images of the news story", "a news story"),
]

# The boundary is a trigger too: without it the skill is called to edit the video. From
# 2.6.0 on the skill also writes and organizes scripts, so the boundary can no longer
# say "does not assemble": only that it never renders or edits the final video.
BOUNDARY = "Does not render or edit the finished video"
BOUNDARY_PT = "Não renderiza nem edita o vídeo final."
ROTEIRO_TRIGGERS = ("roteiros de reels", "writes and organizes reels scripts")
EXPORT_TRIGGERS = ("exporta o projeto", "exports the project")


def description(path):
    match = re.search(r"\A---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL)
    assert match, f"{path} without frontmatter"
    for line in match.group(1).splitlines():
        if line.strip().startswith("description:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError(f"{path} without a description")


class DescriptionTriggerTests(unittest.TestCase):
    def test_every_phrase_has_its_trigger_word_in_the_description(self):
        for path in SKILLS:
            text = description(path).lower()
            for phrase, trigger in PHRASES:
                self.assertIn(
                    trigger.lower(),
                    text,
                    f'{path.name}: missing trigger for "{phrase}" → {trigger}',
                )

    def test_description_states_what_the_skill_is_not_for(self):
        for path in SKILLS:
            self.assertIn(BOUNDARY, description(path))
            self.assertIn(BOUNDARY_PT, description(path))

    def test_description_also_triggers_on_roteiro_and_export(self):
        """ "Write a script" and "export the project" ask for the same skill as "collect B-roll": a new
        trigger must not erase the other one."""
        for path in SKILLS:
            text = description(path).lower()
            for trigger in (*ROTEIRO_TRIGGERS, *EXPORT_TRIGGERS):
                self.assertIn(trigger, text)
            # The delivery to HyperFrames comes through the official bridge.
            self.assertNotRegex(text, r"plugins? \(hyperframes\)")
            self.assertIn("b-roll", text)

    def test_descriptions_match_between_root_and_mirror(self):
        self.assertEqual(description(SKILLS[0]), description(SKILLS[1]))


if __name__ == "__main__":
    unittest.main()
