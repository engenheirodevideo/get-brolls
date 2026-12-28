"""Choose the existing B-roll or supplied composition for the review preview."""

# pylint: disable=missing-function-docstring
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import errno
import hashlib
import json

from ._paths import strict_is_file
from .file_type import refuse_photo_as_video
from .ledger import digest
from .media import image_preview, review_preview
from .models import id_stem, shown_title


def original_digest(c):
    """The hash of the working file of `c`; when the file is gone, the error says how to bring it back."""
    src = c["local_path"]
    try:
        # A FIFO would make the read wait for ever, and a folder has no bytes: the file is not there.
        if not strict_is_file(src):
            raise FileNotFoundError(errno.ENOENT, "not a file", src)
        return digest(src)
    except FileNotFoundError as exc:
        fix = (
            "if you moved it, run `resolve --file` with the new path and the same options as the first time, such as "
            "--shot and --source-url; if the file has a new name and had no --title, add --title with the old name"
            if c["provider"] == "local"
            else "run `preview` again to bring the working copy back"
        )
        raise FileNotFoundError(exc.errno, f"the file is no longer there; {fix}", src) from exc


def _check_auxiliary_files(c):
    """Refuse the frame of the person or the composition of `c` when it is gone or changed since `resolve`."""
    for name, option in (("context_image", "--context-image"), ("full_preview", "--full-preview-file")):
        if not c.get(name + "_path"):
            continue
        try:
            changed = digest(c[name + "_path"]) != c[name + "_sha256"]
        except FileNotFoundError as error:
            raise ValueError(
                f"The file given with {option} is no longer where it was. "
                "Put it back, or run `resolve` again with the new path and the same options as the first time."
            ) from error
        if changed:
            raise ValueError("The context/composition file changed. Import it with another --shot and review it again.")


def prepare_preview(ledger, c, start, end, config):
    src = c["local_path"]
    if original_digest(c) != c["local_sha256"]:
        raise ValueError("The local original changed: import it again.")
    _check_auxiliary_files(c)
    if c.get("media", {}).get("kind") != "image":
        refuse_photo_as_video(c, src)
        start -= c.get("local_start_s", 0)
        end -= c.get("local_start_s", 0)
    scope = config["scope"]
    if c["media"].get("kind") == "image":
        scope = "broll"
    if scope == "full":
        if not c.get("full_preview_path"):
            raise ValueError(
                "GB_GIF_SCOPE=full needs --full-preview-file with the composition of the insert. "
                "Give that file or use GB_GIF_SCOPE=broll."
            )
        duration = c["full_preview_media"]["duration_s"]
        gap = abs(duration - (end - start))
        if gap > 0.25:  # noqa: PLR2004 - 0.25 s tolerance vs. the segment length
            raise ValueError("The composition must contain only the same insert and be as long as the selected range.")
        src = c["full_preview_path"]
        start = 0
        end = duration
    c["preview_scope"] = scope
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:8]
    stem = id_stem(c["id"]) + f"-r{c['segment']['revision']}-{config_hash}"
    if c["media"].get("kind") == "image":
        result = image_preview(src, ledger.root / "previews", stem)
    else:
        result = review_preview(
            src,
            ledger.root / "previews",
            stem,
            start,
            end,
            config,
            # Labels and cell times in source time, not in the time of the working file.
            label={
                "title": shown_title(c),
                "id": c["id"],
                "offset": c["segment"]["start_s"] - start,
                "duration": c["media"].get("duration_s"),
            },
        )
    if c.get("context_image_path"):
        ctx = image_preview(c["context_image_path"], ledger.root / "previews", stem + "-context")
        result["context_path"] = ctx["poster_path"]
    result["scope"] = scope
    c["preview"].update(result)
