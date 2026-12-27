"""`Video only, no photos`: a photo that the brief refuses is not a request for one, in English and in Portuguese."""

import copy
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import suggested_argv
from test_brief import VALID, write_brief

from getbrolls import brief, cli
from getbrolls.cli import build_parser

TARGET = "Continuous video of a rocket lifting off"

REFUSED = (
    "Video only, no photos",
    "Video only; the photo on the wall is not the point",
    "no photos",
    "NO PHOTOS!",
    "no  photos, no images",
    "no photos, images or screenshots",
    "no photos/images",
    "no-photo rule",
    "no picture",
    "no stills",
    "Video only, no still",
    "no still or photo",
    "no still frames",
    "no frames or stills",
    "no video stills",
    "no static images",
    "no stock photos",
    "no AI-generated images",
    "no black and white photos",
    "no screenshots, please",
    "no need for photos",
    "no text or images",
    "don't use photos",
    "I don\u2019t want any still photos or screenshots",
    "Do not use any still images",
    "we can't use photos",
    "It should not be a photo",
    "not images or photos",
    "never use photos",
    "avoid still images and photos",
    "exclude photos",
    "skip photos",
    "everything but photos",
    "anything but photos",
    "except photos",
    "zero photos",
    "neither photos nor images",
    "without any photos or images",
    "video instead of photos",
    "prefer video over photos",
    "photos are not allowed",
    "photos - not allowed",
    "photos won't work",
    "Photos can't be used",
    "video only (photos do not work here)",
    "photos are forbidden",
    "PHOTOS: NO. VIDEO: YES",
    "Only moving images, never pictures",
    "real footage only, no stock photos",
    "Apenas vídeo, sem fotos",
    "Quero só vídeo; a foto do site está velha",
    "sem fotos ou imagens",
    "sem imagem parada",
    "sem imagem estática ou foto",
    "sem nenhuma foto",
    "sem usar fotos",
    "sem captura de tela",
    "sem prints",
    "nada de fotos",
    "nenhuma foto",
    "nem fotos nem imagens",
    "não usar fotos",
    "nao usar foto",
    "não quero fotos nem imagens",
    "não pode ser foto",
    "nunca foto",
    "evite fotos",
    "exceto fotos",
    "em vez de fotos",
    "ao invés de fotos",
    "no lugar da foto, um vídeo",
    "prefiro vídeo a fotos",
    "proibido usar foto",
    "fotos: não",
    "vídeo; foto não",
    "foto não serve",
    "fotos e imagens não servem",
    "imagem em movimento",
)
ASKED = (
    "a photo of the rocket, not a video",
    "photos only",
    "nothing but photos",
    "not only photos",
    "not just photos",
    "not a stock photo",
    "image, no text",
    "no video, only photos",
    "no video only photos",
    "no video, photos or images",
    "without video: a photo",
    "avoid video, use photos",
    "photo, not video only",
    "a photo or video only",
    "only video if there is no photo",
    "video except for one photo of the founder",
    "no logo in the photo",
    "no text on the image",
    "don't show the logo; photo of the building",
    "do not crop the photo",
    "don't forget the photo",
    "no blurry photos",
    "no photos of the logo, a photo of the building",
    "a photo with no text or logo",
    "photo of a machine that does not work",
    "a photo not used before",
    "the banned photo",
    "exceptional photo of the launch",
    "photo, no.1 of the series",
    "screenshot, not cropped",
    "foto, não vídeo",
    "foto e não vídeo",
    "não vídeo, foto",
    "sem vídeo, só foto",
    "sem imagem em movimento, só foto",
    "nada de vídeo, quero foto",
    "não só foto, também print",
    "nada além de fotos",
    "pelo menos uma foto",
    "pelo menos fotos do prédio",
    "vídeo, exceto uma foto do fundador",
    "exclusivamente fotos",
    "foto exclusiva do evento",
    "foto sem texto",
    "sem marca d'água na foto",
    "não cortar a foto",
    "não corte o print",
    "foto não pode ter texto",
    "foto não precisa ser nova",
    "foto que não mostre o rosto",
    "foto nítida, nada de foto borrada",
    "foto do aviso proibido estacionar",
    # In Portuguese, `no` means "in the".
    "no print do site aparece o preço",
    "no still de abertura",
    "no screenshot da página aparece o erro",
    "valor que aparece no print",
)


class RefusedPhotoTests(unittest.TestCase):
    def test_a_refused_photo_is_not_a_request_for_one(self):
        for words in REFUSED:
            with self.subTest(words=words):
                self.assertFalse(brief.wants_a_still({"target": TARGET, "notes": words}))
                self.assertFalse(brief.wants_a_still({"target": words}))

    def test_whoever_asks_for_a_photo_still_gets_one(self):
        for words in ASKED:
            with self.subTest(words=words):
                self.assertTrue(brief.wants_a_still({"target": TARGET, "notes": words}))
                self.assertTrue(brief.wants_a_still({"target": words}))

    def test_letters_with_a_separate_accent_read_the_same(self):
        for words, still in (("não usar fotos", False), ("foto, não vídeo", True), ("só vídeo; foto velha", False)):
            with self.subTest(words=words):
                self.assertEqual(still, brief.wants_a_still({"target": unicodedata.normalize("NFD", words)}))

    def test_the_kind_of_the_beat_wins_over_its_words(self):
        self.assertTrue(brief.wants_a_still({"target": TARGET, "notes": "no photos", "asset_type": "image"}))

    def test_the_refused_word_does_not_go_to_the_source(self):
        for target, query in (
            ("rocket on the pad, no photos", "rocket pad"),
            ("Rocket on the pad, No Photos", "Rocket pad"),
            ("filmagem do lançamento, não uma foto", "filmagem lançamento"),
            ("no photos", "photos"),
            ("photo of the rocket, not a video", "photo rocket video"),
        ):
            with self.subTest(target=target):
                self.assertEqual(query, brief.search_query({"target": target}).replace("not ", ""))

    def test_a_long_text_does_not_hold_the_command(self):
        started = time.monotonic()
        for words in ("no ", "photo, ", "not use to ", "still ", "no stock photo, a ", "sem a b ou "):
            brief.wants_a_still({"target": words * 8000})
        self.assertLess(time.monotonic() - started, 20)

    def test_the_command_of_the_beat_searches_for_video(self):
        beat = {"id": "launch", "target": TARGET, "notes": "Video only, no photos", "narration": "Launch"}
        for notes, provider, media in ((beat["notes"], "youtube", "any"), ("A photo is fine", "commons", "image")):
            with self.subTest(notes=notes), tempfile.TemporaryDirectory() as tmp:
                data = copy.deepcopy(VALID)
                data["beats"] = [{**beat, "notes": notes, "allowed_sources": ["local", "youtube", "commons"]}]
                write_brief(Path(tmp), data)
                shown = cli.main(["brief", "--beat", "launch", "--project", tmp])
                parsed = build_parser().parse_args(suggested_argv(shown["beats"][0]["commands"]["search"]))
                self.assertEqual((provider, media), (parsed.provider, parsed.media or "any"))


if __name__ == "__main__":
    unittest.main()
