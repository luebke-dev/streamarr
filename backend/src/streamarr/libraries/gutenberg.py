"""Package a local Project Gutenberg XHTML edition for the existing EPUB reader."""

import re
from html.entities import name2codepoint
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryFile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

_TEXT = set(
    "p div span i b em strong a cite pre br hr table thead tbody tr th td ul ol li small ins h1 h2 h3 h4 h5 h6 blockquote sup sub img".split()
)
_XHTML = "http://www.w3.org/1999/xhtml"


def _entity(match: re.Match[str]) -> str:
    code = name2codepoint.get(match[1])
    return f"&#{code};" if code else match[0]


def _read_document(path: Path) -> ET.Element:
    with path.open("rb") as source:
        data = source.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024 or b"<!ENTITY" in data.upper():
        raise ValueError("Invalid Gutenberg document")
    encoding = "latin1" if b"charset=iso-8859-1" in data[:2048].lower() else "utf-8-sig"
    return ET.fromstring(re.sub(r"&([a-zA-Z]+);", _entity, data.decode(encoding)))


def _clean_body(body: ET.Element) -> tuple[set[str], list[str]]:
    images: set[str] = set()
    chapters = []
    for node in body.iter():
        tag = node.tag.removeprefix(f"{{{_XHTML}}}")
        attrs = node.attrib.copy()
        node.attrib.clear()
        node.tag = tag if tag in _TEXT or node is body else "span"
        if re.fullmatch(r"[a-zA-Z_][\w.-]*", attrs.get("id", "")):
            node.set("id", attrs["id"])
        if tag == "a" and attrs.get("href", "").startswith("#"):
            node.set("href", attrs["href"])
        if tag == "img":
            src = attrs.get("src", "")
            if re.fullmatch(r"images/[\w.-]+\.(?:jpg|jpeg|png)", src):
                images.add(src)
                node.set("src", src)
                node.set("alt", attrs.get("alt", ""))
            else:
                node.tag = "span"
        if tag == "h2":
            anchor = node.get("id") or f"section-{len(chapters)}"
            node.set("id", anchor)
            label = escape(" ".join("".join(node.itertext()).split())[:160])
            chapters.append(f'<li><a href="text.xhtml#{anchor}">{label}</a></li>')
    return images, chapters


def _write_images(
    archive: ZipFile, root: Path, images: set[str], allowed: set[Path]
) -> str:
    manifest = []
    remaining = 64 * 1024 * 1024
    if (root / "images").is_symlink():
        raise ValueError("Linked image directory")
    for index, name in enumerate(sorted(images)):
        image = root / name
        if image not in allowed or image.is_symlink() or not image.is_file():
            raise ValueError("Missing or linked illustration")
        with image.open("rb") as source:
            data = source.read(min(remaining, 8 * 1024 * 1024) + 1)
        if len(data) > min(remaining, 8 * 1024 * 1024):
            raise ValueError("Illustrations too large")
        remaining -= len(data)
        kind = "png" if name.endswith(".png") else "jpeg"
        archive.writestr(name, data)
        manifest.append(
            f'<item id="img{index}" href="{name}" media-type="image/{kind}"/>'
        )
    return "".join(manifest)


def package_gutenberg(path: Path, allowed: set[Path]) -> Path:
    """Never serve downloaded HTML directly or fetch external resources."""
    doc = _read_document(path)
    title = " ".join(doc.findtext("{*}head/{*}title", "").split())
    match = re.fullmatch(r"The Project Gutenberg eBook of (.+), by (.+)", title, re.I)
    body = doc.find(f"{{{_XHTML}}}body")
    if not match or body is None:
        raise ValueError("Unrecognized Gutenberg edition")
    title, author = escape(match[1]), escape(match[2].rstrip("."))
    images, chapters = _clean_body(body)
    language = escape(doc.get("lang") or "und")
    start = f'<html xmlns="{_XHTML}"><head><title>{title}</title></head>'
    nav = "".join(chapters) or f'<li><a href="text.xhtml">{title}</a></li>'
    output = path.with_suffix(".epub")
    with TemporaryFile() as tmp:
        with ZipFile(tmp, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip")
            archive.writestr(
                "META-INF/container.xml",
                """<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
                <rootfiles><rootfile full-path="package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
            )
            manifest = _write_images(archive, path.parent, images, allowed)
            archive.writestr(
                "package.opf",
                f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
              <dc:identifier id="id">urn:gutenberg:{int(path.stem.split("-")[0])}</dc:identifier>
              <dc:title>{title}</dc:title><dc:creator>{author}</dc:creator><dc:language>{language}</dc:language>
              <meta property="dcterms:modified">{_modified(path)}</meta></metadata>
              <manifest><item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>
              <item id="nav" properties="nav" href="nav.xhtml" media-type="application/xhtml+xml"/>{manifest}</manifest>
              <spine><itemref idref="text"/></spine></package>""",
            )
            archive.writestr(
                "text.xhtml",
                start + ET.tostring(body, encoding="unicode") + "</html>",
                ZIP_DEFLATED,
            )
            archive.writestr(
                "nav.xhtml",
                f'{start}<body><nav xmlns:epub="http://www.idpf.org/2007/ops" epub:type="toc"><ol>{nav}</ol></nav></body></html>',
            )
        # Downloads may be on a mount without hard link support. Never
        # overwrite an existing edition or follow a destination symlink.
        tmp.seek(0)
        with output.open("xb") as target:
            try:
                copyfileobj(tmp, target)
                target.flush()
            except OSError:
                output.unlink(missing_ok=True)
                raise
    return output


def _modified(path: Path) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
