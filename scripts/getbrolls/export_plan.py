"""Export plan: the reviewed script and the project's media in a JSON that the exporter reads without touching disk.

Input: the scene plan (`roteiro_plan.scene_plan`), the candidates of the manifest and the
numbered folder chosen by the core. Output: `(plan, sources)`. The plan carries logical
media ids (`clip:…`, `aroll:…`, `asset:…`, `plugin:…`), global time per scene and
per layer, and never an absolute path; `sources` stays in the core (real path,
`st_dev`/`st_ino`, planned method) and never goes to the plugin. All the text of the plan is
raw and untrusted, including `credit`: the exporter escapes it for its own format.

The plugin media resolver is injected (`resolve_media(kind, name, extensions)
-> (hit | None, warnings)`): only `sfx`/`musica` pending in the project and in the personal
library reach it, and without it nothing from a plugin is queried.
"""

import hashlib
import json
import re
import stat
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import __version__, assets, delivery
from .export_voice import ProbeMissingError, probe_voice, timed_words
from .models import shown_title
from .roteiro import END_ANCHOR, fold
from .roteiro_plan import plan_version
from .runtime import one_line
from .sdk import schemas

OUT_DIR_RE = re.compile(r"exports/([a-z][a-z0-9_]{1,31})/([0-9]{3,})")
# `clip:<candidate>`, `aroll:<name>`, `asset:<kind>:<name>`, `plugin:<id>:<kind>:<name>`:
# no slash, space or control character.
MEDIA_ID_RE = re.compile(r"(?:clip|aroll|asset|plugin):[^\s/\\\x00-\x1f\x7f]+")
MEDIA_ID_MAX = 200
CREDIT_MAX = 300
RESOLVABLE = ("sfx", "musica")
SLOT_KEYS = ("slot", "role", "text", "beat_id", "take", "prompt")
_LAYER_COMPONENT = {"SFX": "sfx", "MUSICA": "musica", "COMP": "composicao", "LETTERING": "lettering"}
_EXPECTED_VIDEO = "(" + "|".join(ext.lstrip(".") for ext in assets.VIDEO) + ")"
_ID_HASH_CHARS = 12
# It goes into the exported plan, which leaves this machine: the subcommand alone, never the path of the program.
NO_FFPROBE = (
    "ffprobe not found: install FFmpeg/ffprobe or set GB_FFMPEG_PATH/GB_FFPROBE_PATH; "
    "check with `doctor`; the durations are estimated"
)
# Absolute path in plugin text (POSIX, `~/`, `C:\`, `\\server`, `file:`): it becomes `<path>`.
_ABS_PATH_RE = re.compile(r"file:/+[^\s\"'<>|]*|(?<![\w.~:/\\-])(?:~?/|[A-Za-z]:[\\/]|\\\\)[^\s\"'<>|]+")


def valid_media_id(value):
    """True when `value` is a media id within the grammar (`clip:`/`aroll:`/`asset:`/`plugin:`) and the size limit."""
    return isinstance(value, str) and len(value) <= MEDIA_ID_MAX and MEDIA_ID_RE.fullmatch(value) is not None


def id_name(name):
    """Component name inside a media id: folded, with space and `%` escaped (`my track` →
    `my%20track`); a non-Latin letter stays as it is (the grammar accepts it)."""
    folded = fold(unicodedata.normalize("NFC", name))
    return "".join("%25" if ch == "%" else (quote(ch) if ch.isspace() else ch) for ch in folded)


def named_id(prefix, name):
    """`prefix` + component name; over the limit of the grammar, the name is cut and gets a stable `~<hash>`."""
    part = id_name(name)
    if len(prefix) + len(part) <= MEDIA_ID_MAX:
        return prefix + part
    digest = hashlib.sha256(part.encode("utf-8")).hexdigest()[:_ID_HASH_CHARS]
    kept = part[: MEDIA_ID_MAX - len(prefix) - _ID_HASH_CHARS - 1]
    cut = kept.rfind("%", len(kept) - 2)
    if cut != -1:  # does not leave half of a `%XX`
        kept = kept[:cut]
    return f"{prefix}{kept}~{digest}"


def _scrub_paths(text):
    return _ABS_PATH_RE.sub("<path>", text)


def _media_kind(ext):
    if ext in assets.AUDIO:
        return "audio"
    return "image" if ext in assets.IMAGE else "video"


def _row(kind, source, **values):
    row = {
        "kind": kind, "source": source, "store": "getbrolls", "origin": None, "ext": None, "available": False,
        "problem": None, "has_audio": None, "sha256": None, "duration_s": None, "width": None, "height": None,
        "credit": None, "expected": None,
    }  # fmt: skip
    return {**row, **values}


def _credit(text):
    """Raw credit on one line (never escaped here, from any source): the exporter escapes it for its own format."""
    return one_line(text)[:CREDIT_MAX] if text else None


# Schemes that go into the credit as a link; `javascript:`, `data:`, `file:` and the rest become plain text.
_LINK_SCHEMES = ("http", "https")


def _is_web_link(url):
    try:
        return urlsplit(url).scheme.lower() in _LINK_SCHEMES
    except ValueError:
        return False


def _clip_credit(c):
    title = one_line(shown_title(c) or c["id"])
    url = c.get("source_url")
    if not url:
        where = "local original"
    elif _is_web_link(url):
        where = one_line(url)
    else:
        where = "link without http/https omitted"
    return _credit(f"{title} — {c.get('provider') or 'source'} ({where})")


def _license_credit(info):
    if not info:
        return None
    return _credit(f"{info['credito']} — {info['licenca']} ({info['origem']})")


def at_seconds(placed, words, window):
    """Global time of a layer/extension: proportional to its position in the script line, never outside the scene."""
    start, duration = window
    if placed["anchor"] == END_ANCHOR:
        return round(start + duration, 3)
    if not words:
        return round(start, 3)
    return round(start + duration * min(placed["word_offset"] / words, 1), 3)


class _Collector:
    """Table of media and sources of the core, built scene by scene; an id shows up once."""

    def __init__(self, project, resolve_media):
        self.project = Path(project).expanduser().resolve()
        self.resolve_media = resolve_media
        self.media = {}
        self.sources = {}
        self.warnings = []
        self.resolved = {}

    def _linked_dir(self, relative):
        """First folder of `relative` (inside the project) that is a link or junction, or None."""
        # Late import, as in sdk.resolvers: the plan does not load the SDK for nothing.
        from .sdk.loader import _is_link

        here = self.project
        for part in Path(relative).parts:
            here /= part
            if _is_link(here):
                return here.relative_to(self.project).as_posix()
        return None

    def _link_warning(self, label, linked):
        self.warnings.append(
            f"{label}: the folder {linked}/ is a link: the export does not follow links; "
            "replace it with the real folder"
        )

    def _source(self, media_id, path, method):
        info = path.lstat()
        self.sources[media_id] = {
            "path": str(path), "st_dev": info.st_dev, "st_ino": info.st_ino, "st_mtime_ns": info.st_mtime_ns,
            "st_size": info.st_size, "method": method,
        }  # fmt: skip

    def _entry(self, kind, name):
        """(file without following a link, origin, folder) of the component; the same search as `assets.resolve`."""
        spec = assets.ASSET_KINDS[kind]
        key = fold(unicodedata.normalize("NFC", name))
        # Same search as `assets.resolve` (roots and grouping), but it returns the entry without resolving the link.
        for origin, root in assets.component_roots(self.project, spec):
            matches = assets.component_entries(root, spec).get(key)
            if matches:
                return matches[0], origin, root
        return None, None, None

    def _where(self, origin, root, path):
        if origin == "project":
            return path.relative_to(self.project).as_posix()
        if origin == "client":
            slug, _ = assets.project_client(self.project)
            return f"client {slug}: {root.name}/{path.name}"
        return f"personal library: {root.name}/{path.name}"

    # --- clips --------------------------------------------------------------

    @staticmethod
    def _clip_method(info):
        """`"hardlink"` only when the clip is already frozen (read-only, as `deliver` leaves it).

        A clip that is still writable (no `deliver` went over it, or the `chmod` failed and left
        a warning) comes out as `"clone"`, the same method as A-ROLL and components: the
        original in `brolls/clips/` is never exposed to a write through the
        hardlink of the export.

        This decision belongs only to the plan (dry-run shows it and stops): unlocking the clip
        after the plan does not change what `--dry-run` reports. `export_place.place`
        checks "frozen" again when it places the file, with a more complete `lstat`
        (mode and `os.access`), and falls back to clone/copy if the clip is no longer frozen.
        """
        frozen = not stat.S_IMODE(info.st_mode) & stat.S_IWUSR
        return "hardlink" if frozen else "clone"

    def _clip_file(self, c, rel):
        """(file, clip folder where it is, None) by the layout of the project, or (None, None, problem)."""
        from . import layout, logs

        try:
            with logs.handled():  # the clip leaves the plan with the reason; the `export` goes on
                roots = layout.clip_roots(self.project)
                path = layout.clip_file(self.project, rel, sha256=(c.get("output") or {}).get("sha256"))
        except layout.ClipConflictError:
            return None, None, "the same name in broll/ and in brolls/clips/"
        except ValueError:
            # The clip folder of layout 1 was refused: `broll/` is a link.
            linked = self._linked_dir(layout.CLIP_FOLDER)
            return None, None, f"the folder {linked}/ is a link" if linked else "path outside clips/"
        return path, next(root for root in roots if path.is_relative_to(root)), None

    def _clip_problem(self, c):
        rel = (c.get("output") or {}).get("path")
        if not isinstance(rel, str) or not rel.startswith("clips/"):
            return None, "path outside clips/"
        path, root, problem = self._clip_file(c, rel)
        if path is None or root is None:
            return None, problem
        return path, self._clip_file_problem(path, root) or self._clip_bytes_problem(c, path)

    @staticmethod
    def _clip_bytes_problem(c, path):
        """Only the approved cut goes to the editor: a file with other bytes than the collected ones stays out."""
        from .ledger import digest

        recorded = c["output"].get("sha256")
        if not recorded:
            return "its record has no sha256: run `verify`, which says how to collect the clip again"
        if digest(path) == recorded:
            return None
        return "the file changed after it was collected: run `verify`, which says how to bring the clip back"

    def _clip_file_problem(self, path, root):
        """What stops the export from using `path` (inside the clip folder `root`), or None."""
        from . import layout

        linked = self._linked_dir(path.parent.relative_to(self.project))
        if linked:
            return f"the folder {linked}/ is a link"
        if layout.is_linked_file(path):
            return "is a link"
        try:
            real = path.resolve(strict=True)
            info = path.lstat()
            clips_root = root.resolve()
        except (FileNotFoundError, NotADirectoryError):
            # Only a real absence counts as "missing"; a folder without permission goes up as IO_ERROR.
            return "the file is missing"
        if not real.is_relative_to(clips_root) or not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            return f"not a file of {root.relative_to(self.project).as_posix()}/"
        return None

    def _deliverable(self, items):
        """The clips that `deliver` would take; each one that it leaves out becomes a warning with the same reason."""
        retired: list[dict] = []
        collected, skipped = delivery.deliverable(self.project, items, retired, log_event="export_skipped")
        shots = {c["id"]: c.get("shot") for c in items}
        for row in skipped + retired:
            self.warnings.append(
                f"{shots[row['id']] or 'no beat'}: clip {row['id']} left out of the export ({row['reason']})"
            )
        return collected

    def clips_by_beat(self, items):
        """{beat: [clip ids]} in the order of the manifest: first the ones that exist, then the ones that changed."""
        good, changed = {}, {}
        for c in self._deliverable(items):
            media_id = f"clip:{c['id']}"
            shot = c.get("shot")
            if not valid_media_id(media_id):
                self.warnings.append(
                    f"{shot or 'no beat'}: the id of clip {c['id']} does not follow the pattern: "
                    "it is left out of the export"
                )
                continue
            path, problem = self._clip_problem(c)
            if problem or path is None:
                self.warnings.append(f"{shot or 'no beat'}: clip {c['id']} left out of the export ({problem})")
                self.media[media_id] = _row(
                    "video", "clip", problem="link" if problem and problem.endswith("is a link") else "changed"
                )
                changed.setdefault(shot, []).append(media_id)
                continue
            ext = path.suffix.lower()
            output_media = c.get("output_media") or {}
            kind = "image" if c.get("asset_type") == "image" else _media_kind(ext)
            self.media[media_id] = _row(
                kind, "clip", ext=ext, available=True, sha256=(c.get("output") or {}).get("sha256"),
                duration_s=output_media.get("duration_s"), width=output_media.get("width"),
                height=output_media.get("height"), credit=_clip_credit(c),
            )  # fmt: skip
            self._source(media_id, path, self._clip_method(path.lstat()))
            good.setdefault(shot, []).append(media_id)
        return {beat: good.get(beat, []) + changed.get(beat, []) for beat in {*good, *changed}}

    # --- A-ROLL and narration -----------------------------------------------

    def aroll(self, name, label):
        """Id `aroll:<name>`, always with a row in the table (available or not)."""
        media_id = f"aroll:{name}"
        if media_id not in self.media:
            linked = self._linked_dir("aroll")
            if linked:  # the folder has to be real: neither the video nor the sidecar is read through the link
                self._link_warning(label, linked)
                self.media[media_id] = _row("video", "aroll", problem="link")
            else:
                self._aroll_file(media_id, name, label)
        return media_id

    def _aroll_file(self, media_id, name, label):
        expected = f"aroll/{name}.{_EXPECTED_VIDEO}"
        try:
            found = assets.resolve(self.project, "aroll", name)
        except ValueError:
            self.warnings.append(f"{label}: aroll/{name}.* is ambiguous or points outside aroll/: keep only one file")
            self.media[media_id] = _row("video", "aroll", problem="unreadable")
            return
        entry, _, _ = self._entry("aroll", name) if found["status"] == "found" else (None, None, None)
        if entry is None:
            self.media[media_id] = _row("video", "aroll", problem="missing", expected=expected)
            return
        ext = entry.suffix.lower()
        # lenient: link refusal: the export never follows links; probing the file raises if locked
        if entry.is_symlink():
            self.warnings.append(
                f"{label}: aroll/{entry.name} is a link: the export does not follow links; replace it with the file"
            )
            self.media[media_id] = _row("video", "aroll", ext=ext, problem="link")
            return
        try:
            info = probe_voice(entry)
        except ProbeMissingError:
            # A single warning, about the tool; the video exists, but it is not measured: the scene keeps the estimate.
            self.warnings.append(NO_FFPROBE)
            self.media[media_id] = _row("video", "aroll", ext=ext, problem="no_ffprobe")
            return
        except ValueError:
            self.warnings.append(f"{label}: could not read aroll/{entry.name} (ffprobe): check the file")
            self.media[media_id] = _row("video", "aroll", ext=ext, problem="unreadable")
            return
        self.media[media_id] = _row(
            "video", "aroll", origin="project", ext=ext, available=True, has_audio=info["has_audio"],
            duration_s=info["duration_s"], width=info["width"], height=info["height"],
        )  # fmt: skip
        self._source(media_id, entry, "clone")

    # --- components ---------------------------------------------------------

    def asset(self, kind, row, label):
        """Id of a media component (`marca`/`sfx`/`musica`); None when there is nothing to put in the export."""
        name = row["name"]
        media_id = named_id(f"asset:{kind}:", name)
        if media_id in self.media:
            return media_id
        if row["status"] == "found":
            entry, origin, root = self._entry(kind, name)
            if entry is not None:
                return self._found_asset(media_id, (entry, origin, root), row, label)
        if row["status"] == "pending" and kind in RESOLVABLE and self.resolve_media is not None:
            return self.plugin(kind, name, label)
        if kind == "marca":
            expected = (
                f"assets/marca/{name}.<{'|'.join(e.lstrip('.') for e in assets.ASSET_KINDS['marca'].extensions)}>"
            )
            self.media[media_id] = _row("image", "asset", problem="missing", expected=expected)
            return media_id
        return None

    def _found_asset(self, media_id, located, row, label):
        entry, origin, root = located
        ext = entry.suffix.lower()
        media_kind = _media_kind(ext)
        # The project's folder has to be real; the personal library may be a link (external disk): it is copied.
        linked = self._linked_dir(entry.parent.relative_to(self.project)) if origin == "project" else None
        if linked:
            self._link_warning(label, linked)
            self.media[media_id] = _row(media_kind, "asset", origin=origin, ext=ext, problem="link")
            return media_id
        # lenient: link refusal: the export never follows links; probing the file raises if locked
        if entry.is_symlink():
            where = self._where(origin, root, entry)
            self.warnings.append(
                f"{label}: {where} is a link: the export does not follow links; replace it with the file"
            )
            self.media[media_id] = _row(media_kind, "asset", origin=origin, ext=ext, problem="link")
            return media_id
        self.media[media_id] = _row(
            media_kind, "asset", origin=origin, ext=ext, available=True,
            has_audio=True if media_kind == "audio" else None, credit=_license_credit(row.get("license")),
        )  # fmt: skip
        self._source(media_id, entry, "clone")
        return media_id

    def plugin(self, kind, name, label):
        """Ask the plugin resolvers (injected); a hit becomes `plugin:<id>:<kind>:<name>`."""
        if self.resolve_media is None:
            return None
        key = (kind, id_name(name))
        if key not in self.resolved:  # one question per (kind, name); the warnings come out in the first scene
            hit, warnings = self.resolve_media(kind, name, assets.ASSET_KINDS[kind].extensions)
            self.warnings.extend(dict.fromkeys(f"{label}: {_scrub_paths(w)}" for w in warnings))
            self.resolved[key] = hit
        hit = self.resolved[key]
        if hit is None:
            return None
        store = hit["store"]
        media_id = named_id(f"plugin:{store}:{kind}:", name)
        if not valid_media_id(media_id):
            self.warnings.append(
                f"{label}: the answer from the plugin {store} was ignored (its id does not follow the pattern)"
            )
            return None
        if media_id not in self.media:
            license_text = hit.get("license")
            shown = one_line(license_text) if license_text else "not provided"
            self.media[media_id] = _row(
                "audio", "plugin_store", store=store, ext=Path(hit["path"]).suffix.lower(), available=True,
                has_audio=True, credit=_credit(f"License reported by the plugin {store}: {shown}"),
            )  # fmt: skip
            self.sources[media_id] = {
                "path": hit["path"], "st_dev": hit["st_dev"], "st_ino": hit["st_ino"], "st_mtime_ns": None,
                "st_size": hit["st_size"], "method": "plugin", "store": store, "resolver": hit["resolver"],
            }  # fmt: skip
        return media_id

    # --- scenes -------------------------------------------------------------

    def _slot_media(self, scene, slot, clips):
        """(media_id, extras) of a slot; B-roll without a clip and A-ROLL without a file become a warning."""
        label = scene["id"]
        if slot["role"] == "broll":
            found = clips.get(slot["beat_id"], [])
            if not any(self.media[m]["available"] for m in found):
                self.warnings.append(f"{label}: B-roll without a collected clip (beat {slot['beat_id']})")
            return (found[0] if found else None), found[1:]
        if slot["component"] is None:
            return None, []
        row = scene["components"][slot["component"]]
        if slot["role"] == "presenter":
            media_id = self.aroll(row["name"], label)
            if self.media[media_id]["problem"] == "missing":
                self.warnings.append(f"{label}: A-ROLL not recorded (record {self.media[media_id]['expected']})")
            return media_id, []
        media_id = self.asset("marca", row, label)
        if media_id is not None and self.media[media_id]["problem"] == "missing":
            expected = self.media[media_id]["expected"]
            self.warnings.append(f'{label}: brand "{row["name"]}" is pending (put the file in {expected})')
        return media_id, []

    def _voices(self, scene, slots):
        label = scene["id"]
        presenters = [s["media_id"] for s in slots if s["role"] == "presenter" and s["media_id"]]
        if len(presenters) > 1:
            self.warnings.append(f"{label}: two voices in the same scene: only the left side has sound")
            return presenters[:1], presenters
        if presenters:
            return presenters, presenters
        if scene["words"] <= 0:
            return [], []
        narration = self.aroll(scene["id"], label)
        if self.media[narration]["problem"] == "missing":
            self.warnings.append(
                f"{label}: script line without a recorded narration (record aroll/{scene['id']}.mp4|mov|m4v)"
            )
        return [narration], [narration]

    def _layer(self, scene, layer, window):
        kind = layer["kind"]
        component = next(
            (r for r in scene["components"] if r["line"] == layer["line"] and r["directive"] == kind), None
        )
        name = layer["args"][0] if kind != "LETTERING" else (layer["args"][1] if len(layer["args"]) > 1 else None)
        media_id = None
        if component is not None and kind in ("SFX", "MUSICA"):
            media_id = self.asset(_LAYER_COMPONENT[kind], component, scene["id"])
            if media_id is None:
                self.warnings.append(
                    f'{scene["id"]}: {kind} "{name}" is pending (not found in {_LAYER_COMPONENT[kind]})'
                )
        return {
            "kind": kind, "args": list(layer["args"]), "quoted": list(layer["quoted"]), "line": layer["line"],
            "anchor": layer["anchor"], "word_offset": layer["word_offset"],
            "at_s": at_seconds(layer, scene["words"], window),
            "text": layer["args"][0] if kind == "LETTERING" else None,
            "name": name, "media_id": media_id, "component_status": component["status"] if component else None,
            "ref": None,
        }  # fmt: skip

    def _extension(self, scene, ext, window, exporter):
        if ext["plugin"] != exporter:
            self.warnings.append(
                f"{scene['id']}: the directive [{ext['plugin']}:{ext['name']}] is not handled "
                f"by the exporter {exporter}"
            )
        return {
            "plugin": ext["plugin"], "name": ext["name"], "args": list(ext["args"]), "quoted": list(ext["quoted"]),
            "line": ext["line"], "anchor": ext["anchor"], "word_offset": ext["word_offset"],
            "at_s": at_seconds(ext, scene["words"], window),
        }  # fmt: skip

    def _words(self, scene, voice_ids, window):
        """(caption source, global words) from the voice that plays; a warning for a voice without an audio track."""
        label = scene["id"]
        voice = self.media[voice_ids[0]] if voice_ids else None
        if voice is None or not voice["available"]:
            return "estimate", None
        name = Path(self.sources[voice_ids[0]]["path"]).name
        if not voice["has_audio"]:
            self.warnings.append(f"{label}: aroll/{name} has no audio track")
            return "estimate", None
        found, warnings = timed_words(
            self.sources[voice_ids[0]]["path"], voice["duration_s"], window, label, project=self.project
        )
        self.warnings.extend(warnings)
        return ("transcript", found) if found else ("estimate", None)

    def _slots(self, scene, clips):
        """Slots of the scene's layout, each one with the chosen (or pending) media and the extras."""
        slots = []
        for slot in scene["layout"]["slots"]:
            media_id, extra = self._slot_media(scene, slot, clips)
            slots.append({**{k: slot[k] for k in SLOT_KEYS}, "media_id": media_id, "extra_media_ids": extra})
        return slots

    def scene(self, scene, clips, start, exporter):
        """Row of the export plan for one scene: time, slots, voices, layers and extensions."""
        slots = self._slots(scene, clips)
        voice_ids, timed = self._voices(scene, slots)
        seen = [self.media[m]["duration_s"] for m in timed if self.media[m]["available"]]
        duration = round(max(seen), 3) if seen else scene["duration_s"]
        window = (round(start, 3), duration)
        source, words_timed = self._words(scene, voice_ids, window)
        return {
            "id": scene["id"], "title": scene["title"], "line": scene["line"], "start_s": window[0],
            "duration_s": duration, "duration_source": "aroll" if seen else "estimate",
            "estimate_s": scene["duration_s"], "words": scene["words"],
            "layout": {
                "kind": scene["layout"]["kind"], "args": list(scene["layout"]["args"]),
                "quoted": list(scene["layout"]["quoted"]), "full_role": scene["layout"]["full_role"], "slots": slots,
            },
            "voice_media_ids": voice_ids, "words_source": source, "words_timed": words_timed,
            "layers": [self._layer(scene, layer, window) for layer in scene["layers"]],
            "extensions": [self._extension(scene, ext, window, exporter) for ext in scene["extensions"]],
            "direction": [],
            "speech_clean": scene["speech_clean"], "notes": list(scene["notes"]), "content_hash": scene["content_hash"],
        }  # fmt: skip


def _timing(scenes):
    sources = {s["duration_source"] for s in scenes}
    if sources == {"aroll"}:
        return "aroll"
    return "mixed" if len(sources) > 1 else "estimate"


def check_refs(plan):
    """Consistency problems of the plan: a media id outside the grammar or a reference without a row in `media`."""
    media = plan.get("media") or {}
    problems = [
        f"the media id does not follow the pattern: {media_id!r}" for media_id in media if not valid_media_id(media_id)
    ]
    for scene in plan.get("scenes") or []:
        refs = [*scene["voice_media_ids"], *(layer["media_id"] for layer in scene["layers"])]
        for slot in scene["layout"]["slots"]:
            refs += [slot["media_id"], *slot["extra_media_ids"]]
        problems += [
            f"{scene['id']}: the media {ref!r} is not in the table" for ref in refs if ref and ref not in media
        ]
    return problems


def _meta(plan, project_id):
    """`meta` of the scene plan plus the ids and the time base: already named, `null` while there is no value."""
    meta = plan["meta"]
    base = {key: value for key, value in meta.items() if key not in ("cliente", "estilo")}
    return {
        **base, "projeto_id": project_id, "cliente": meta.get("cliente"), "estilo": meta.get("estilo"),
        "fps": None, "canvas": None,
    }  # fmt: skip


def _build_scenes(collector, clips, plan, exporter):
    """Row of the plan for each scene, in script order, with the accumulated time cursor."""
    scenes, cursor = [], 0.0
    for scene in plan["scenes"]:
        row = collector.scene(scene, clips, cursor, exporter)
        scenes.append(row)
        cursor = round(cursor + row["duration_s"], 3)
    return scenes, cursor


def build(  # noqa: PLR0913 - keyword-only project id on top of the build inputs
    project, plan, items, out_dir, resolve_media=None, *, project_id=None
):  # pylint: disable=too-many-arguments,too-many-positional-arguments  # keyword-only project id on top of the build inputs
    """(export plan, core sources) for the numbered folder `out_dir` (`exports/<exporter>/<NNN>`).

    `plan` is the `scene_plan` of a reviewed and synced script (every scene with an id);
    `items` are the candidates of the manifest (read without recovery); `project_id` is the
    id of the project (`brolls/manifest.json`), or None.
    """
    match = OUT_DIR_RE.fullmatch(out_dir or "")
    if match is None:
        raise ValueError(f"the export folder is not valid: {out_dir!r}")
    exporter = match.group(1)
    collector = _Collector(project, resolve_media)
    clips = collector.clips_by_beat(items)
    scenes, cursor = _build_scenes(collector, clips, plan, exporter)
    result = {
        "export_version": schemas.version("export_plan"), "exporter": exporter, "out_dir": out_dir,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "getbrolls_version": __version__,
        "plan_version": plan_version(), "meta": _meta(plan, project_id), "total_s": cursor, "timing": _timing(scenes),
        "scenes": scenes, "media": collector.media, "warnings": list(dict.fromkeys(collector.warnings)),
    }  # fmt: skip
    result = json.loads(json.dumps(result, ensure_ascii=False))
    problems = check_refs(result)
    if problems:
        raise ValueError("The export plan is not consistent (bug): " + "; ".join(problems[:5]))
    return result, collector.sources
