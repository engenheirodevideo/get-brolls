"""Generic conditions per source for `permit --preset`.

A preset **is not a license**: it records what the source usually says and requires whoever
signs to check the page of the item, because only that page states the real condition of that
video. That is why every text ends with "check the source page: <url>" and
`fetch` still requires the separate human approval.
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
    """Register each built-in `permit` preset in the SDK registry."""
    for name, row in PERMIT_PRESETS.items():
        registry.add_preset(name, row["url"], row["text"])


def names():
    """Names accepted by `permit --preset`. It reads the manifests of the enabled plugins,
    without running their code: the CLI builds the parser before any command."""
    from .sdk import loader

    try:
        extra = loader.declared("presets")
    except (ValueError, OSError):
        extra = []
    return sorted(set(PERMIT_PRESETS) | set(extra))


def get(name):
    """`{"url", "text"}` of the preset. Plugin preset: the text comes out sanitized and marked as
    reported by the plugin, never as a declaration or other forged evidence."""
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
