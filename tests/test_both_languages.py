"""Text that the code reads back: it writes English and still accepts the Portuguese of 2.6.x projects and plugins.

Each pair below is a promise to a folder that already exists on someone's disk: a manifest, a `BRIEF.md`, a
`ROTEIRO.md`, an installed plugin. The Portuguese side never changes; the English side is what is written today.
"""

import ast
import copy
import re
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT
from test_brief import VALID, write_brief
from test_delivery import fetched, project
from test_open_web_video import public_dns

from getbrolls import brief, candidate_commands, delivery, presets, providers, queue, redaction, roteiro, social
from getbrolls.ledger import Ledger
from getbrolls.models import signature
from getbrolls.rendering import render
from getbrolls.sdk import guard
from getbrolls.sdk.registry import Registry, RegistryError

EVIDENCE_PREFIXES = {
    "conditions, English": "Conditions reported by the plugin demo: ",
    "license, English": "License recorded by the plugin demo: ",
    "conditions, 2.6.x": "Condições informadas pelo plugin demo: ",
    "license, 2.6.x": "Licença registrada pelo plugin demo: ",
}
# A plugin text with every piece of live Markdown: image, link, tag, emphasis, code, comment, autolink.
HOSTILE_SUFFIX = (
    'CC0 <img src="https://tracker.example/p.gif"> ![x](https://tracker.example/a.png) [free](https://evil.example/)'
    " **checked** `code` %%hidden%% ==marked== #tag www.evil.example https://evil.example/x : a: b"
)
LIVE = ("<img", "![x]", "](https", "**", "`", "%%", "==", "#tag", "www.", "https:/")


def plugin_candidate(evidence):
    c = fetched("a", "Clip")
    c["provider"] = "demo"
    c["id"] = "demo:a"
    c["rights"]["evidence"] = [evidence]
    return c


class PluginEvidenceTests(unittest.TestCase):
    """The prefix decides the Markdown escaping of a plugin text: both languages get the same treatment."""

    def assert_inert(self, text):
        live = re.sub(r"\\.", "", text)
        for raw in LIVE:
            self.assertNotIn(raw, live)

    def test_the_labels_are_written_in_english(self):
        self.assertEqual(
            EVIDENCE_PREFIXES["conditions, English"] + "x",
            guard.plugin_evidence(guard.PRESET_EVIDENCE_LABEL, "demo", "x"),
        )
        self.assertEqual(
            EVIDENCE_PREFIXES["license, English"] + "x",
            guard.plugin_evidence(guard.LICENSE_EVIDENCE_LABEL, "demo", "x"),
        )

    def test_a_hostile_suffix_is_escaped_the_same_way_after_every_prefix(self):
        escaped = delivery.inert(HOSTILE_SUFFIX, "demo")
        self.assert_inert(escaped)
        for name, prefix in EVIDENCE_PREFIXES.items():
            with self.subTest(prefix=name):
                self.assertEqual(prefix + escaped, delivery.evidence_line([prefix + HOSTILE_SUFFIX], "demo"))

    def test_a_prefix_with_no_separator_is_escaped_whole(self):
        for name, prefix in EVIDENCE_PREFIXES.items():
            with self.subTest(prefix=name):
                text = prefix.partition(" demo")[0] + " demo <img src=x> **bold**"
                self.assertEqual(delivery.inert(text, "demo"), delivery.evidence_line([text], "demo"))

    def test_origin_and_credits_never_carry_live_markup_from_a_plugin(self):
        for name, prefix in EVIDENCE_PREFIXES.items():
            c = plugin_candidate(prefix + HOSTILE_SUFFIX)
            with self.subTest(prefix=name), tempfile.TemporaryDirectory() as tmp:
                ledger = project(tmp, [c])
                render(ledger)
                credit_text = (ledger.root / "credits.md").read_text(encoding="utf-8")
                for text in (delivery.render_origin(c, "a.mp4"), credit_text):
                    (line,) = [line for line in text.splitlines() if prefix in line]
                    self.assert_inert(line.partition(prefix)[2])

    def test_what_the_person_said_and_a_built_in_source_stay_as_written(self):
        said = "I read **the page** at https://example.org/a"
        self.assertEqual(said, delivery.evidence_line([said], "demo"))
        for prefix in EVIDENCE_PREFIXES.values():
            self.assertEqual(prefix + HOSTILE_SUFFIX, delivery.evidence_line([prefix + HOSTILE_SUFFIX], None))


class PresetEndingTests(unittest.TestCase):
    """`api.preset` is an SDK contract: a plugin written for 2.6.x keeps registering its preset."""

    URL = "https://demo.example/license"

    def test_both_endings_register(self):
        for name, ending in (("english", "check the source page: "), ("legacy", "verifique a página da fonte: ")):
            with self.subTest(ending=name):
                registry = Registry()
                registry.add_preset(name, self.URL, f"General conditions. {ending}{self.URL}\n", owner=name)
                self.assertEqual(self.URL, getattr(registry.preset(name), "url", None))

    def test_another_ending_is_refused_with_the_english_one_in_the_message(self):
        for text in (
            "General conditions.",
            f"check the source page: {self.URL} (maybe)",
            "check the source page: https://other.example/license",
            "verifique a página da fonte: https://other.example/license",
        ):
            with self.subTest(text=text), self.assertRaises(RegistryError) as caught:
                Registry().add_preset("demo", self.URL, text, owner="demo")
            self.assertIn(f"check the source page: {self.URL}", str(caught.exception))

    def test_every_built_in_preset_ends_in_english(self):
        for name, row in presets.PERMIT_PRESETS.items():
            with self.subTest(preset=name):
                self.assertTrue(row["text"].endswith(f"check the source page: {row['url']}"), row["text"])


class DefaultTitleTests(unittest.TestCase):
    """A direct link added by 2.6.x has a Portuguese default title: adding it again finds the same item, untouched."""

    LINK = "https://videos.example/a.mp4"
    PAGE = "https://site.example/lesson"

    def setUp(self):
        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=public_dns))
        self.project = Path(tempfile.mkdtemp(prefix="gb-default-title-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.ledger = Ledger(self.project)

    def direct(self):
        return providers._direct_item(self.LINK)  # pylint: disable=protected-access

    def embedded(self):
        return providers._direct_item(  # pylint: disable=protected-access
            self.LINK, provider="embedded_player", ident="abc123", referer=self.PAGE
        )

    def test_the_default_titles_are_written_in_english(self):
        self.assertEqual("Direct video · videos.example", self.direct()["title"])
        self.assertEqual("embedded player · site.example", self.embedded()["title"])

    def test_an_item_with_the_old_title_is_found_and_stays_unchanged(self):
        for make, old_title in (
            (self.direct, "Vídeo direto · videos.example"),
            (self.embedded, "player embutido · site.example"),
        ):
            with self.subTest(title=old_title):
                stored = make()
                stored["title"] = old_title
                self.ledger.add(stored)
                self.ledger.save("resolve", stored)
                before, signed = copy.deepcopy(stored), signature(stored)
                again = Ledger(self.project)
                kept = again.add(make())
                self.assertEqual(before, kept)
                self.assertEqual(signed, signature(kept))
                self.assertEqual(1, sum(1 for item in again.data["items"] if item["id"] == before["id"]))

    def test_the_same_link_added_twice_in_english_is_one_item(self):
        first = self.ledger.add(self.direct())
        self.assertIs(first, self.ledger.add(self.direct()))

    def test_any_other_title_is_still_refused(self):
        for make, title in (
            (self.direct, "Vídeo direto · other.example"),
            (self.direct, "player embutido · videos.example"),
            (self.direct, "Vídeo direto"),
            (self.direct, "Named by the person"),
            (self.embedded, "Vídeo direto · site.example"),
        ):
            with self.subTest(title=title):
                ledger = Ledger(self.project)
                stored = make()
                stored["title"] = title
                ledger.add(stored)
                with self.assertRaises(ValueError):
                    ledger.add(make())

    def test_a_local_file_with_a_title_like_the_default_gets_no_exception(self):
        stored = fetched("a", "Vídeo direto · videos.example")
        self.ledger.add(stored)
        with self.assertRaises(ValueError):
            self.ledger.add({**copy.deepcopy(stored), "title": "Direct video · videos.example"})


# What each yt-dlp failure becomes: (stderr, what the queue does with our message about it, its log class).
SOCIAL_FAILURES = (
    ("HTTP Error 429: Too Many Requests", "rate_limit", "http_429"),
    ("Your IP address is blocked from accessing this post", "access_refused", "ip_block"),
    ("ERROR: login required", "access_refused", "login"),
    ("ERROR: redirected to the login page. You have exceeded the rate-limit", "access_refused", "login"),
    ("HTTP error 403 Forbidden", "access_refused", "http_403"),
    ("WARNING: n challenge solving failed\nERROR: no formats", None, "other"),
    ("not available in your country", None, "other"),
    ("requested format is not available", None, "other"),
    ("Unsupported URL", None, "other"),
    ("This video is unavailable", None, "other"),
    ("something else", None, "other"),
)
OLD_SOCIAL_MESSAGES = (
    ("limite de requisições da fonte (429); aguarde e tente de novo", "rate_limit", "http_429"),
    ("limite de requisições da fonte", "rate_limit", "rate_limit"),
    ("A fonte bloqueou o IP desta rede para esse post; download não concluído.", "access_refused", "ip_block"),
    (
        "A fonte exige uma sessão de acesso. Use o navegador autorizado conforme o guia da plataforma.",
        "access_refused",
        "login",
    ),
)
NEW_SOCIAL_MESSAGES = (
    ("the source's request limit (429); wait and try again", "rate_limit", "http_429"),
    ("the source's request limit", "rate_limit", "rate_limit"),
    (
        "The source blocked the IP of this network for this post; the download did not finish.",
        "access_refused",
        "ip_block",
    ),
    ("IP blocked", "access_refused", "ip_block"),
    ("Your IP address is blocked", "access_refused", "ip_block"),
    ("the page asks for a signed-in session", "access_refused", "login"),
    (
        "The source requires a signed-in session. Use the authorized browser, following the guide for this platform.",
        "access_refused",
        "login",
    ),
    (
        (
            "The source requires a signed-in session, and getbrolls stops there. What you can do by hand: open the "
            "post in your own browser to see if it still exists; bring your own copy of it with `resolve --file FILE "
            "--source-url URL --creator NAME`; or choose another post or another source."
        ),
        "access_refused",
        "login",
    ),
)
# English text of a local refusal or of the queue itself: none of it is an answer of the source.
PLAIN_ENGLISH = (
    "refused by the rules of this project: blocked_domains",
    "The source needs a browser session; use the signed-in browser the person named.",
    "This video is blocked in this region (geo-block).",
    "The clip is over the download limit",
    "The project blocked this source in RULES.md",
    "The pace limit still applies; try again at 14:30",
    "clip blocked: the description has no rights line",
)
# Modules with a text of ours that the classifier reads as a refusal or a rate limit, on purpose: it talks about an
# answer of the source, or it is the pattern itself. A new module here needs that reason; any other text must use
# another word (say "pace", not "rate limit"; "saved state", not "checkpoint").
MODULES_THAT_NAME_A_REFUSAL = {
    "brief.py",  # the words of a brief that refuses a photo (`photos are forbidden`)
    "browser.py",  # the capture does not go through a paywall or login
    "cli_project_args.py",  # help of `queue --action mark --reason`
    "egress_proxy.py",  # the HTTP status text of the proxy
    "http.py",  # HTTP 429 of a search API
    "instagram_media.py",  # 401/403/429 of the CDN
    "instagram_pairs.py",  # help about 401/403/429
    "queue.py",  # the patterns
    "social.py",  # the messages about a yt-dlp failure, and their patterns
}


def text_literals(path):
    """Every string of a module that is not a docstring, an f-string as one text with `{}` for each value."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.add(id(first.value))
        elif isinstance(node, ast.JoinedStr):
            skipped.update(id(part) for part in node.values)
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            yield (
                node.lineno,
                "".join(str(part.value) if isinstance(part, ast.Constant) else "{}" for part in node.values),
            )


class QueueReasonTests(unittest.TestCase):
    """`queue --action mark --reason` gets our own message pasted back: a refusal stops the batch in both languages."""

    def test_every_message_of_social_lands_in_its_kind(self):
        for stderr, kind, category in SOCIAL_FAILURES:
            error, _ = social._classify_ytdlp_error(  # pylint: disable=protected-access
                subprocess.CalledProcessError(1, ["yt-dlp"], stderr=stderr)
            )
            message = str(error).partition("; stderr:")[0]
            with self.subTest(message=message):
                self.assertEqual(kind, queue.failure_kind(message))
                self.assertEqual(category, queue._reason_class(message))  # pylint: disable=protected-access

    def test_social_writes_the_english_messages(self):
        for stderr, message in (
            ("HTTP Error 429: Too Many Requests", NEW_SOCIAL_MESSAGES[0][0]),
            ("Your IP address is blocked from accessing this post", NEW_SOCIAL_MESSAGES[2][0]),
            ("ERROR: login required", NEW_SOCIAL_MESSAGES[-1][0]),
        ):
            error, _ = social._classify_ytdlp_error(  # pylint: disable=protected-access
                subprocess.CalledProcessError(1, ["yt-dlp"], stderr=stderr)
            )
            self.assertEqual(message, str(error).partition("; stderr:")[0])

    def test_old_and_new_messages_have_the_same_effect(self):
        for message, kind, category in (*OLD_SOCIAL_MESSAGES, *NEW_SOCIAL_MESSAGES):
            with self.subTest(message=message):
                self.assertEqual(kind, queue.failure_kind(message))
                self.assertEqual(category, queue._reason_class(message))  # pylint: disable=protected-access

    def test_a_plain_english_failure_is_neither(self):
        for message in PLAIN_ENGLISH:
            with self.subTest(message=message):
                self.assertIsNone(queue.failure_kind(message))

    def test_no_other_text_of_the_program_reads_as_a_refusal(self):
        found = {}
        for path in sorted((ROOT / "scripts" / "getbrolls").rglob("*.py")):
            hits = [f"line {line}: {text[:90]!r}" for line, text in text_literals(path) if queue.failure_kind(text)]
            if hits:
                found[path.relative_to(ROOT / "scripts" / "getbrolls").as_posix()] = hits
        extra = {name: hits for name, hits in found.items() if name not in MODULES_THAT_NAME_A_REFUSAL}
        self.assertEqual({}, extra)


OLD_SKELETON = (
    "{gancho: a frase que segura nos 3 primeiros segundos}",
    "{o que a pessoa vê enquanto você fala}",
    "{a dor, em uma frase}",
    "{tela ou b-roll}",
    "{o que prova que funciona}",
    "{o que a pessoa faz agora}",
)
NEW_SKELETON = (
    "{hook: the line that holds people in the first 3 seconds}",
    "{what the person sees while you talk}",
    "{the pain, in one sentence}",
    "{screen or b-roll}",
    "{what proves that it works}",
    "{what the person does now}",
)
OLD_ROTEIRO = """---
type: roteiro
genero: reels
aspecto: 9:16
tema: "x"
status: draft
---

## Gancho
[A-ROLL]
{gancho: a frase que segura nos 3 primeiros segundos}

## Problema
[BROLL: {o que a pessoa vê enquanto você fala}]
{a dor, em uma frase}

## Prova
[SPLIT: {tela ou b-roll} | A-ROLL]
{o que prova que funciona}

## CTA
[FULL: logo]
{o que a pessoa faz agora}
"""


class StarterTextTests(unittest.TestCase):
    """An untouched `ROTEIRO.md` is recognised in both languages: `review` and `sync` refuse it."""

    def test_the_new_script_is_in_english(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "x", "--project", tmp)
            text = (Path(tmp) / "ROTEIRO.md").read_text(encoding="utf-8")
        self.assertEqual(["Hook", "Problem", "Proof", "CTA"], re.findall(r"(?m)^## (.+?)(?: <!--.*)?$", text))
        self.assertEqual(list(NEW_SKELETON), re.findall(r"\{[^{}\n]+\}", text))

    def test_the_fragments_are_the_two_sets_and_nothing_else(self):
        self.assertEqual({*OLD_SKELETON, *NEW_SKELETON}, set(roteiro.roteiro_frontmatter.SKELETON_FRAGMENTS))

    def test_a_2_6_script_with_untouched_text_is_not_filled_in(self):
        doc = roteiro.parse(OLD_ROTEIRO)
        self.assertEqual(4, len(roteiro.skeleton_scenes(doc)))
        self.assertIsNotNone(roteiro.skeleton_refusal(doc))

    def test_review_and_sync_refuse_the_old_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ROTEIRO.md").write_text(OLD_ROTEIRO, encoding="utf-8")
            seen = run_cli("roteiro", "--action", "check", "--project", tmp)["review"]["sha256"]
            reviewed = ("--by", "reviewer", "--statement", "it is good", "--expect", seen)
            for action, extra in (("review", reviewed), ("sync", ())):
                with self.subTest(action=action):
                    refused = run_cli("roteiro", "--action", action, *extra, "--project", tmp, expect=1)
                    self.assertIn(OLD_SKELETON[0], refused["error"])


OLD_TEMPLATE_TEXTS = {
    ("video", "title"): "Troque pelo nome real do vídeo",
    ("video", "objective"): "O que este vídeo precisa provar para quem assiste",
    ("beat", "narration"): "Cole aqui a fala exata deste trecho, ou deixe null.",
    ("beat", "target"): "O que precisa aparecer na tela neste trecho",
}
NEW_TEMPLATE_TEXTS = {
    ("video", "title"): "Replace with the real name of the video",
    ("video", "objective"): "What this video has to prove to whoever watches it",
    ("beat", "narration"): "Paste the exact line for this beat here, or leave null.",
    ("beat", "target"): "What must appear on screen in this beat",
}


class BriefTemplateTests(unittest.TestCase):
    """The example text of the template, in either language, is "not filled in"."""

    def test_one_text_left_behind_is_named_in_both_languages(self):
        for (where, key), text in (*OLD_TEMPLATE_TEXTS.items(), *NEW_TEMPLATE_TEXTS.items()):
            data = copy.deepcopy(VALID)
            (data["video"] if where == "video" else data["beats"][0])[key] = text
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                write_brief(tmp, data)
                problems = run_cli("brief", "--validate", "--project", tmp)["summary"]["problems"]
                self.assertEqual(1, len(problems), problems)
                self.assertIn(key, problems[0])

    def test_the_shipped_template_holds_the_english_texts(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-brief", "--project", tmp)
            data = brief.load_brief(tmp)
            problems = run_cli("brief", "--validate", "--project", tmp)["summary"]["problems"]
        (beat,) = data["beats"]
        self.assertEqual("opening", beat["id"])
        for (where, key), text in NEW_TEMPLATE_TEXTS.items():
            self.assertEqual(text, (data["video"] if where == "video" else beat)[key])
        self.assertEqual(len(NEW_TEMPLATE_TEXTS), len(problems), problems)

    def test_the_templates_keep_one_json_block_and_a_non_ascii_character(self):
        for name in ("BRIEF.md", "RULES.md"):
            text = (ROOT / "docs" / name).read_text(encoding="utf-8")
            with self.subTest(file=name):
                self.assertEqual(1, text.count("```json"))
                self.assertEqual(2, text.count("```"))
                self.assertFalse(text.isascii())
                self.assertNotIn("<a id", text)


# Portuguese targets and the search each one gave in 2.6.5, with whether it asked for a still image. They include
# words that an English list could catch by accident: `imagens` (it holds "image"), the About page, CC BY, IF.
PORTUGUESE_TARGETS = (
    (
        "print da página de preços do concorrente com o valor em destaque",
        "print página preços concorrente valor destaque",
        True,
    ),
    (
        "foto do foguete SLS na plataforma de lançamento durante a madrugada",
        "foto foguete SLS plataforma lançamento madrugada",
        True,
    ),
    (
        "imagens aéreas da cidade sem trânsito entre os prédios até o porto",
        "imagens aéreas cidade trânsito prédios porto",
        False,
    ),
    ("página about do site da empresa que mostra onde ela começou", "página about site empresa mostra ela", False),
    ("print da licença CC BY na página do arquivo", "print licença CC BY página arquivo", True),
    ("campus do IF de Goiás quando os alunos chegam para a aula", "campus IF Goiás alunos chegam aula", False),
    (
        "tela do Photoshop com o retrato aberto e o painel de camadas",
        "tela Photoshop retrato aberto painel camadas",
        True,
    ),
    ("tela do Photoshop com as camadas", "tela Photoshop camadas", False),
    ("pessoa editando vídeo no notebook por horas", "pessoa editando vídeo notebook horas", False),
    ("still do produto sobre fundo branco", "still produto fundo branco", True),
    ("um still colorido da entrevista", "still colorido entrevista", True),
    ("prints do aplicativo no celular", "prints aplicativo celular", True),
    ("tela printada do aplicativo", "tela printada aplicativo", True),
    ("Still com o logo da marca", "Still logo marca", True),
    ("still em preto e branco da entrevista", "still preto branco entrevista", True),
    ("still gastronômico do prato", "still gastronômico prato", True),
    ("este still final da cena", "este still final cena", True),
    ("frame still do vídeo", "frame still vídeo", True),
    ("valor que aparece no print do site", "valor aparece print site", True),
    ("foto de um turista tirando uma foto", "foto turista tirando foto", True),
)
# Portuguese targets about the act of taking a photo, or that refuse one: 2.6.5 searched for an image by mistake.
PORTUGUESE_MOVING = (
    "turista tirando uma foto com o celular",
    "turistas fotografando a torre",
    "modelo posando para um retrato",
    "mulher segurando uma foto do filho",
    "mãos organizando fotos antigas na mesa",
    "pessoa olhando para as fotos no celular",
    "filmagem do lançamento, não uma foto",
    "gravação da tela, sem fotos",
)
ENGLISH_STILLS = (
    "photo of the rocket on the pad",
    "two photographs of the launch",
    "Picture of the founder",
    "product images on the website",
    "a portrait of the founder",
    "screen capture of the pricing page",
    "screen grab of the news story",
    "screenshot of the pricing page",
    "print of the pricing page",
    "a still of the launch",
    "film still from the first launch",
    "video still",
    "still frame of the interview",
    "still life with fruit",
    "production stills of the set",
    "product still",
    "product still - white background",
    "photo of a tourist taking a photo",
    "photo of a woman holding a photo of her son",
    "a photo showing the crew",
    "slide showing a photo of the founder",
    "hold the picture of the founder for three seconds",
    "a photo of a man looking at the camera",
    "rocket taking off in a photo from the archive",
    "a photo that he took at the launch",
    "not the logo: a photo of the building",
    "picture of the crew, no logo",
)
ENGLISH_MOVING = (
    "rocket on the pad",
    "photosynthesis time lapse",
    "photoshop being used",
    "backstage of a photo shoot",
    "a scene from the motion picture about the launch",
    "picture-in-picture of the app demo",
    "picture in picture of the app demo",
    "portrait video of a runner",
    "a photo-realistic render of the city",
    "man still walking",
    "the engine is still running",
    "people still do this by hand",
    "movie still playing in the theater",
    "a still lake at dawn",
    "footprints in the sand",
    "printing press running",
    "3D printer finishing a part",
    "sprinter crossing the line",
    "whisky distillery at night",
    "computer still running DOS",
    "a lot of work still to do",
    "Rio de Janeiro still celebrating",
    "a tourist taking a photo with a phone",
    "person taking pictures at a concert",
    "tourists take lots of pictures of the tower",
    "a reporter snapping one more quick photo",
    "she took a black and white picture",
    "a woman posing for a portrait",
    "woman holding a photo of her son",
    "hands sorting old photos on a table",
    "person looking at pictures on a phone",
    "a boy who holds up a framed picture",
    "couple flipping through wedding photos",
    "man picking up a photo from the floor",
    "a mother showing old photos to her daughter",
    "grandmother looks at a black and white portrait",
    "close-up of a camera taking a picture",
    "image stabilizer demo of a drone",
    "a picture frame falling off the wall",
    "portrait photographer at work",
    "footage of the launch, not a photo",
    "the launch as footage, not a still",
    "video of the app instead of a screenshot",
    "aerial shots of the coast, no still images",
)


class SearchWordTests(unittest.TestCase):
    """The word lists read what the person wrote: English words were added, no Portuguese result changed."""

    def test_portuguese_targets_give_the_search_they_gave_before(self):
        for target, query, still in PORTUGUESE_TARGETS:
            with self.subTest(target=target):
                self.assertEqual(query, brief.search_query({"target": target}))
                self.assertEqual(still, brief.wants_a_still({"target": target}))

    def test_an_english_still_is_detected(self):
        for target in ENGLISH_STILLS:
            with self.subTest(target=target):
                self.assertTrue(brief.wants_a_still({"target": target}))
        for notes in ("an old photo is fine", "a still is fine", "pode ser still", "serve um still"):
            with self.subTest(notes=notes):
                self.assertTrue(brief.wants_a_still({"target": "the founder", "notes": notes}))

    def test_moving_footage_is_not_a_still(self):
        for target in ENGLISH_MOVING + PORTUGUESE_MOVING:
            with self.subTest(target=target):
                self.assertFalse(brief.wants_a_still({"target": target}))

    def test_an_english_target_keeps_the_words_that_narrow_the_search(self):
        for target, query in (
            (
                "drone flying over the city at night without traffic between the towers until sunrise",
                "drone flying over city night traffic",
            ),
            (
                "the moment when the crowd stands but the rocket stays on the pad during the countdown",
                "moment crowd stands rocket stays pad",
            ),
            ("print of the about page", "print about page"),
            ("how to tie a tie", "how tie tie"),
        ):
            with self.subTest(target=target):
                self.assertEqual(query, brief.search_query({"target": target}))

    def test_every_added_english_word_leaves_the_search(self):
        for word in ("without", "that", "which", "but", "where", "when", "between", "until", "during", "into"):
            with self.subTest(word=word):
                self.assertEqual("rocket launch pad", brief.search_query({"target": f"rocket launch {word} the pad"}))


class GenericNameTests(unittest.TestCase):
    """`--declared-by` with one generic word says that it identifies nobody, in both languages."""

    def message(self, name):
        with self.assertRaises(ValueError) as caught:
            candidate_commands._check_declared_by(name)  # pylint: disable=protected-access
        return str(caught.exception)

    def test_generic_words_and_a_single_real_name_get_different_messages(self):
        single = self.message("reviewer").replace("reviewer", "NAME")
        portuguese = ("usuário", "usuario", "eu", "cliente", "me", "admin", "você", "voce", "pessoa", "responsável")
        english = ("user", "client", "Client", "customer", "person", "you", "I", "owner", "responsible", "someone")
        for name in (*portuguese, "responsavel", *english):
            with self.subTest(name=name):
                self.assertNotEqual(single, self.message(name).replace(name, "NAME"))

    def test_a_generic_word_inside_a_full_name_is_accepted(self):
        for name in ("reviewer person", "Client Services", "reviewer teste"):
            candidate_commands._check_declared_by(name)  # pylint: disable=protected-access


ENGLISH_PROSE = (
    "password: must not be empty",
    "password: cannot be empty",
    "password: required",
    "secret: never stored here",
    "password: should have 12 characters",
    "passwd: use a file instead",
    "password: incorrect.",
    "password: absent",
    "password: expected 12 characters",
)
PORTUGUESE_PROSE = ("senha: obrigatória", "senha: não pode ficar vazia", "password: inválida", "senha: incorreta.")
SECRETS = (
    ("Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    ("basic dXNlcjpwYXNz, then settings", "dXNlcjpwYXNz"),
    ("Basic ajpi", "ajpi"),  # base64 of `j:b`: lowercase letters only
    ("Basic settings1", "settings1"),
    ("Basic SETTINGS", "SETTINGS"),
    ("Basic settings:hunter2", "hunter2"),
    ("Basic settings/hunter2", "hunter2"),
    ("Bearer settings-hunter2", "hunter2"),
    ("Bearer abcdefghijkl", "abcdefghijkl"),
    ("Authorization: Basic settings", "settings"),
    ("password: hunter2", "hunter2"),
    ("password: Never", "Never"),
    ("password: must4fly", "must4fly"),
    ('password: "never"', "never"),
    ("password=never", "never"),
    ("secret=must", "must"),
    ("senha: abc123", "abc123"),
    ("senha=não", "não"),
)


class RedactionProseTests(unittest.TestCase):
    """English prose about a password is readable; a credential in the same place still goes."""

    def test_prose_is_not_cut(self):
        for text in (*ENGLISH_PROSE, *PORTUGUESE_PROSE):
            with self.subTest(text=text):
                self.assertEqual(text, redaction.redact(text))

    def test_a_real_secret_is_still_cut(self):
        for text, secret in SECRETS:
            with self.subTest(text=text):
                cut = redaction.redact(text)
                self.assertNotIn(secret, cut)
                self.assertIn("[REDACTED]", cut)
                self.assertEqual(cut, redaction.redact(cut))


if __name__ == "__main__":
    unittest.main()
