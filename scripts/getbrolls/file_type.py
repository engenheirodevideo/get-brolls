"""What a file is, from its bytes and never from its name: photo or video, its format, and whether it is all there."""

import zlib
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


# What FFmpeg calls the reader of one file of each of these formats.
_READERS = {
    ".jpg": "jpeg_pipe",
    ".png": "png_pipe",
    ".webp": "webp_pipe",
    ".gif": "gif",
    ".tif": "tiff_pipe",
    ".bmp": "bmp_pipe",
}


def photo_reader(path):
    """The options that make FFmpeg take a `%` in the path of a photo as a character of its name, or none."""
    found = _READERS.get(sniff_suffix(path, None) or "") if "%" in str(path) else None
    return ("-f", found) if found else ()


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


def refuse_photo_as_video(c, path):
    """Stop at a photo that an earlier version recorded as a video, from its name: it has no range to cut."""
    if c["provider"] == "local" and file_kind(path) == "image":
        raise ValueError(
            "This item was recorded as a video, but its file is a photo. "
            "Run `resolve --file` again with the same options, and then make its preview and approve it again."
        )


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
_PROGRAM_STREAM = b"\xba"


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
    return "raw" if code[:3] == b"\x00\x00\x01" and b"" < code[3:4] < _PROGRAM_STREAM else "loose"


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


def _flv_unfinished(stream, size):
    """True when the end of an FLV is not the length of its last block, which is written after each one."""
    stream.seek(max(0, size - 4))
    length = int.from_bytes(stream.read(4), "big")
    stream.seek(max(0, size - 4 - length))
    return int.from_bytes(stream.read(4)[1:], "big") + 11 != length


_ASF = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"
_ASF_FILE = b"\xa1\xdc\xab\x8c\x47\xa9\xcf\x11\x8e\xe4\x00\xc0\x0c\x20\x53\x65"


def _asf_end(stream):
    """The size of a WMV/ASF, from its header; 0 when it does not say."""
    stream.seek(0)
    data = stream.read(65536)
    at = data.find(_ASF_FILE)
    return int.from_bytes(data[at + 40 : at + 48], "little") if at > 0 else 0


_MXF = b"\x06\x0e\x2b\x34\x02\x05\x01\x01\x0d\x01\x02\x01\x01\x02"


def _mxf_end(stream):
    """Where the last part of an MXF of a camera begins, from its header; 0 when it does not say."""
    stream.seek(0)
    data = stream.read(64)
    # The size of the header comes in one byte, or in the number of bytes that this one gives.
    at = 17 + (data[16] & 0x7F if data[16] & 0x80 else 0)
    return int.from_bytes(data[at + 24 : at + 32], "big")


# An incomplete download may already have the final size, with zeros where the rest should be. A few dozen zeros at the
# end are normal in a good WebP.
_EMPTY_END = 512


def _ends_in_zeros(data):
    return len(data) >= _EMPTY_END and not any(data[-_EMPTY_END:])


# The size of the colors of an image of a GIF, in bits. The format says 2 to 8, and some programs write 1. The table
# below has one entry per color: a wrong byte here would ask for all the memory of the machine.
_GIF_COLOR_BITS = range(1, 9)


def _gif_pixels(data, first, enough):
    """How many pixels the compressed `data` of an image of a GIF gives, counted up to `enough`; `first` is one of
    `_GIF_COLOR_BITS`."""
    clear, held, bits, pixels = 1 << first, 0, 0, 0
    # `lengths`: how many pixels each code of the table stands for. `last`: those of the code before, 0 after a clear.
    width, lengths, last = first + 1, [1] * (clear + 2), 0
    for byte in data:
        held |= byte << bits
        bits += 8
        while bits >= width:
            code = held & (1 << width) - 1
            held >>= width
            bits -= width
            if code == clear:
                width, lengths, last = first + 1, [1] * (clear + 2), 0
                continue
            if last and len(lengths) < 4096:  # noqa: PLR2004 - the table of a GIF has 12 bits
                lengths.append(last + 1)
            if code == clear + 1 or code >= len(lengths):
                return pixels
            # The next code may be the one that it adds itself.
            width = min(12, max(width, len(lengths).bit_length()))
            last = lengths[code]
            pixels += last
        if pixels >= enough:
            break
    return pixels


def _gif_unfinished(data):
    """True when the last image of a GIF is not whole, or when something that is not a block takes the place of one."""

    def table(flags):
        return 3 << (flags & 7) + 1 if flags & 0x80 else 0

    size, at, image = len(data), 13 + table(data[10]), 0
    while at < size and data[at] in (0x21, 0x2C):
        image = at if data[at] == 0x2C else image  # noqa: PLR2004 - image
        at += 2 if data[at] == 0x21 else 11 + table(data[at + 9])  # noqa: PLR2004 - extension, or image
        while at < size and data[at]:
            at += data[at] + 1
        at += 1
    if data[at : at + 1] == b";":
        return False
    if not image or at < size - _EMPTY_END:
        return True
    # It has no end mark. One that lost only its last bytes still shows the whole picture, or all of it but a line.
    wide, high = (int.from_bytes(data[image + n : image + n + 2], "little") for n in (5, 7))
    at, parts = image + 11 + table(data[image + 9]), []
    while at < size and data[at]:
        parts.append(data[at + 1 : at + 1 + data[at]])
        at += data[at] + 1
    first, enough = data[image + 10 + table(data[image + 9])], max(1, wide * high * 0.99)
    return first not in _GIF_COLOR_BITS or _gif_pixels(b"".join(parts), first, enough) < enough


def _png_unfinished(data):
    """True when a chunk with the picture does not match its own checksum, or when there are zeros in place of one."""
    at = 8
    while at + 8 <= len(data):
        kind = data[at + 4 : at + 8]
        end = at + 8 + int.from_bytes(data[at : at + 4], "big")
        if kind == b"IEND":
            return False
        whole = zlib.crc32(data[at + 4 : end]) == int.from_bytes(data[end : end + 4], "big")
        if not kind.isalpha() or (kind in (b"IHDR", b"PLTE", b"IDAT") and not whole):
            return True
        at = end + 4
    return False


def _jpg_unfinished(data):
    """True when there are zeros in place of the end of the picture. FFmpeg reads them as if they were the picture."""
    at = 2
    while data[at] == 0xFF and data[at + 1] != 0xDA:  # noqa: PLR2004 - marker, start of the picture
        # A marker may have more than one `FF` before it.
        at += 1 if data[at + 1] == 0xFF else 2 + int.from_bytes(data[at + 2 : at + 4], "big")  # noqa: PLR2004
    return _ends_in_zeros(data) and data.find(b"\xff\xd9", at) < 0


def _webp_unfinished(data):
    """True when a part of the file is not there, or when there are zeros in place of a chunk or of the end."""
    at, kind, end = 12, b"", 0
    while at + 8 <= len(data):
        kind = data[at : at + 4]
        if not any(kind):
            return True
        end = at + 8 + int.from_bytes(data[at + 4 : at + 8], "little")
        at = end + end % 2
    # The size in the header may be one more than the file, for a last byte that only fills the chunk.
    says = int.from_bytes(data[4:8], "little") + 8
    return max(end, says - 1) > len(data) or (
        kind in (b"VP8 ", b"VP8L", b"ALPH", b"ANMF") and _ends_in_zeros(data[:end])
    )


_UNFINISHED = {".gif": _gif_unfinished, ".png": _png_unfinished, ".jpg": _jpg_unfinished, ".webp": _webp_unfinished}


def cut_short(path):
    """True when the file itself shows that a part of it is not there, as in an incomplete download or copy: a video
    that says that it is longer, or a photo without its end. MPEG, BMP and TIFF do not show it."""
    unfinished = _UNFINISHED.get(sniff_suffix(path, None) or "")
    try:
        if unfinished:
            return unfinished(Path(path).read_bytes())
        with Path(path).open("rb") as stream:
            return _video_unfinished(stream, Path(path).stat().st_size)
    except IndexError:  # it ends in the middle of a header
        return True


def _video_unfinished(stream, size):
    head, ends = stream.read(16), 0
    if head.startswith(b"FLV"):
        return _flv_unfinished(stream, size)
    if head.startswith(_MATROSKA):
        ends = _segment_end(stream, size)
    elif head[4:8] in _INDEXED_BOXES:
        ends = _boxes_end(stream, size)
    elif head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        ends = int.from_bytes(head[4:8], "little") + 8
    elif head.startswith(_ASF):
        ends = _asf_end(stream)
    elif head.startswith(_MXF):
        ends = _mxf_end(stream)
    return ends > size


def ends_in_zeros(path):
    """True for a file whose end is empty: silence, or a download that has the final size and not the whole content."""
    with Path(path).open("rb") as stream:
        stream.seek(max(0, Path(path).stat().st_size - _EMPTY_END))
        return _ends_in_zeros(stream.read())
