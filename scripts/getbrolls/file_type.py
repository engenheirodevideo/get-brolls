"""What a file is, from its bytes and never from its name: photo or video, its format, and whether it is all there."""

from pathlib import Path

# Signatures of the formats that the sources publish, read from the start of the file. The
# downloaded file arrives without a useful extension (`source.bin`, `download-….part`), and
# the URL does not always say what the server delivered.
_SIGNATURES = (
    (0, b"\xff\xd8\xff", ".jpg"),
    (0, b"\x89PNG\r\n\x1a\n", ".png"),
    (0, b"GIF87a", ".gif"),
    (0, b"GIF89a", ".gif"),
    (0, b"II*\x00", ".tif"),
    (0, b"MM\x00*", ".tif"),
    (0, b"BM", ".bmp"),
    (0, b"\x1a\x45\xdf\xa3", ".webm"),
    (0, b"OggS", ".ogv"),
    (4, b"ftyp", ".mp4"),
)


def sniff_suffix(path, default):
    """Extension from the real content of the file; `default` when no signature matches."""
    try:
        with Path(path).open("rb") as stream:
            head = stream.read(16)
    except OSError:
        return default
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    for offset, magic, suffix in _SIGNATURES:
        if head[offset : offset + len(magic)] == magic:
            return suffix
    return default


# Photos recognized by their signature: only these get an extension in `clips/`.
SNIFFED_IMAGE_SUFFIXES = (".jpg", ".png", ".webp", ".gif", ".tif", ".bmp")


# Other names of the same format: a JPG may also be called `.jfif`, as browsers on Windows save it.
_SAME_FORMAT = {".jpeg": ".jpg", ".jfif": ".jpg", ".jif": ".jpg", ".jpe": ".jpg", ".tiff": ".tif"}


def format_suffix(path):
    """The extension of `path`, with one name per format (`photo.JPEG` gives `.jpg`)."""
    suffix = Path(path).suffix.lower()
    return _SAME_FORMAT.get(suffix, suffix)


def file_kind(path):
    """`image` or `video`, from the content. A GIF moves: here it is a video, with a range, like the other clips."""
    found = sniff_suffix(path, None)
    return "image" if found in SNIFFED_IMAGE_SUFFIXES and found != ".gif" else "video"


def name_mismatch(path):
    """What to tell the person when the name of their file says one type and the content is another, or `None`."""
    named, found = format_suffix(path), sniff_suffix(path, None)
    kind = file_kind(path)
    if kind == "video":
        if named not in SNIFFED_IMAGE_SUFFIXES or named == ".gif":
            return None
        return f"The name of the file ends in {named}, but its content is a video: it was imported as a video."
    if named == found:
        return None
    named = f"ends in {named}" if named else "has no extension"
    return f"The name of the file {named}, but its content is a {found} picture: it was imported as a picture."


# Photos of phones, browsers and cameras that the image flow (poster, `clips/`, editors) does not take. HEIC and AVIF
# start with `ftyp`, like an MP4; most RAW files start like a TIFF, and FFmpeg would take their thumbnail for the photo.
UNSUPPORTED_PHOTO = (
    "This picture format is not supported: HEIC, HEIF, AVIF, camera RAW and others. "
    "Convert the photo to JPG or PNG and import it."
)
_UNSUPPORTED_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis", b"crx ")
_HEIF_SUFFIXES = (".heic", ".heif", ".avif")
_RAW_SUFFIXES = (".dng", ".nef", ".cr2", ".cr3", ".arw", ".orf", ".rw2", ".pef", ".srw", ".raf")


def unsupported_photo(path):
    """True for a HEIC, HEIF or AVIF photo, whatever its name, and for a camera RAW file."""
    with Path(path).open("rb") as stream:
        head = stream.read(12)
    if head[4:8] == b"ftyp" and head[8:12] in _UNSUPPORTED_BRANDS:
        return True
    suffix = Path(path).suffix.lower()
    return suffix in _RAW_SUFFIXES or (suffix in _HEIF_SUFFIXES and sniff_suffix(path, None) is None)


def image_suffix(path):
    """Extension of the photo from its content, only for a known format; the rest is refused.

    The extension of the URL does not count: a PPM served as `.jpg`, or an AVIF/HEIC (which
    starts with `ftyp`, like MP4), would come out with a name that lies about the file.
    """
    found = sniff_suffix(path, None)
    if found not in SNIFFED_IMAGE_SUFFIXES:
        raise ValueError(
            "Unknown image format: the file that the source delivered is not JPG, PNG, "
            "WebP, GIF, TIFF or BMP, and a photo is not saved with a made-up extension. "
            "Choose another file or another candidate from the source."
        )
    return found


# How FFmpeg finds a time in a file, from its first bytes. The name does not count: a camera file named `.mp4` may hold
# MPEG-TS, and a downloaded video may have any name.
# MP4/MOV and Matroska/WebM have an index of their keyframes: a seek at the input is exact.
_INDEXED_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")
_MATROSKA = b"\x1a\x45\xdf\xa3"
# In a raw H.264, HEVC or MPEG video, the code after `00 00 01` is below this one, the first of an MPEG-PS.
_PROGRAM_STREAM = 0xBA


def container(src):
    """`indexed`, `raw` (a video stream without times) or `loose`, by content; `None` when the file does not open."""
    try:
        with Path(src).open("rb") as stream:
            head = stream.read(16)
    # FFmpeg opens the same file next, and its error is the one that the person gets.
    except OSError:
        return None
    if head.startswith(_MATROSKA) or head[4:8] in _INDEXED_BOXES:
        return "indexed"
    code = head[1:] if head.startswith(b"\x00\x00\x00\x01") else head
    return "raw" if code[:3] == b"\x00\x00\x01" and code[3] < _PROGRAM_STREAM else "loose"


def _boxes_end(stream, size):
    """Where the last box of an MP4/MOV says that it ends."""
    at = 0
    while at + 8 <= size:
        stream.seek(at)
        head = stream.read(16)
        length = int.from_bytes(head[:4], "big")
        if length == 1:
            length = int.from_bytes(head[8:16], "big")
        # 0: up to the end of the file. A smaller number is not a box.
        if length < 8:  # noqa: PLR2004 - size of the header of a box
            return size
        at += length
    return at


def _ebml_size(data, at):
    """(size, position after it) of a Matroska element; the size is `None` when the file does not say it."""
    length = 9 - data[at].bit_length()
    value = int.from_bytes(data[at : at + length], "big") & ((1 << 7 * length) - 1)
    return (None if value == (1 << 7 * length) - 1 else value), at + length


def _segment_end(stream, size):
    """Where the segment of a Matroska/WebM says that it ends."""
    stream.seek(0)
    data = stream.read(4096)
    header, at = _ebml_size(data, 4)
    at += header or 0
    if data[at : at + 4] != b"\x18\x53\x80\x67":
        return size
    segment, at = _ebml_size(data, at + 4)
    return size if segment is None else at + segment


def _gif_end(stream, size):
    """Where the last block of a GIF ends: after the end of the file when the last one is not whole."""
    stream.seek(0)
    data = stream.read()

    def table(flags):
        return 3 << (flags & 7) + 1 if flags & 0x80 else 0

    at = 13 + table(data[10])
    while at < size and data[at] in (0x21, 0x2C):
        at += 2 if data[at] == 0x21 else 11 + table(data[at + 9])  # noqa: PLR2004 - extension, or image
        while at < size and data[at]:
            at += data[at] + 1
        at += 1
    return at


def cut_short(path):
    """True when the file itself says that it is longer than what is there: an MP4/MOV, Matroska/WebM, AVI or GIF from
    an incomplete download or copy. The other formats do not say how long they are."""
    size = Path(path).stat().st_size
    with Path(path).open("rb") as stream:
        head = stream.read(16)
        try:
            if head.startswith(_MATROSKA):
                return _segment_end(stream, size) > size
            if head[4:8] in _INDEXED_BOXES:
                return _boxes_end(stream, size) > size
            if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
                return int.from_bytes(head[4:8], "little") + 8 > size
            if head.startswith(b"GIF8"):
                return _gif_end(stream, size) > size
        except IndexError:  # it ends in the middle of a header
            return True
    return False
