"""Condições genéricas por fonte para `permit --preset`.

Um preset **não é licença**: ele grava o que a fonte costuma dizer e obriga quem
assina a conferir a página do item, porque só ela diz a condição real daquele
vídeo. Por isso todo texto termina em "check the source page: <url>" e
`fetch` continua exigindo a aprovação humana separada.
"""

PERMIT_PRESETS = {
    "youtube": {
        "url": "https://www.youtube.com/t/terms",
        "text": (
            "General conditions of YouTube: each video can be under the standard license "
            "(all rights reserved) or Creative Commons CC BY. The real license appears "
            "on the page of the video itself; check the source page: "
            "https://www.youtube.com/t/terms"
        ),
    },
    "nasa": {
        "url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "text": (
            "General conditions of NASA: the material is usually in the public domain for "
            "non-commercial use, but there are exceptions (logos, trademarks, images of "
            "people and third-party material); check the source page: "
            "https://www.nasa.gov/nasa-brand-center/images-and-media/"
        ),
    },
    "commons": {
        "url": "https://commons.wikimedia.org/wiki/Commons:Licensing",
        "text": (
            "General conditions of Wikimedia Commons: each file has its own free license "
            "(CC BY, CC BY-SA, public domain) that requires credit and, sometimes, "
            "share-alike; check the source page: "
            "https://commons.wikimedia.org/wiki/Commons:Licensing"
        ),
    },
    "pexels": {
        "url": "https://www.pexels.com/license/",
        "text": (
            "General conditions of Pexels: free use, including commercial use, with no "
            "credit required, but you may not resell the file as it is or use "
            "identifiable people and brands in an offensive way; check the source page: "
            "https://www.pexels.com/license/"
        ),
    },
    "pixabay": {
        "url": "https://pixabay.com/service/license-summary/",
        "text": (
            "General conditions of Pixabay: free use, including commercial use, with no "
            "credit required, but you may not redistribute the file as it is or use "
            "identifiable people and brands in an offensive way; check the source page: "
            "https://pixabay.com/service/license-summary/"
        ),
    },
}


def register_builtins(registry):
    """Registra cada preset embutido de permit no registro do SDK."""
    for name, row in PERMIT_PRESETS.items():
        registry.add_preset(name, row["url"], row["text"])


def names():
    """Nomes aceitos por `permit --preset`. Lê os manifestos dos plugins habilitados,
    sem executar código deles: a CLI monta o parser antes de qualquer comando."""
    from .sdk import loader

    try:
        extra = loader.declared("presets")
    except (ValueError, OSError):
        extra = []
    return sorted(set(PERMIT_PRESETS) | set(extra))


def get(name):
    """`{"url", "text"}` do preset. Preset de plugin: o texto sai saneado e marcado como
    informado pelo plugin — nunca uma declaração ou outra evidência forjada."""
    from .sdk import registry_state
    from .sdk.contracts import CORE

    registry = registry_state.get()
    preset = registry.preset(name)
    if preset is None:
        raise ValueError(f"Unknown preset: {name}. Use one of: {', '.join(names())}.")
    owner = registry.owner("preset", name)
    if owner in (None, CORE):
        return {"url": preset.url, "text": preset.text}
    from .http import public_url
    from .sdk.guard import PRESET_EVIDENCE_LABEL, plugin_evidence

    return {
        "url": public_url(preset.url, strict=True),
        "text": plugin_evidence(PRESET_EVIDENCE_LABEL, owner, preset.text),
    }
