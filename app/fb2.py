"""Конвертер FB2 → EPUB в памяти (только stdlib).

Используется ридером: /file/{id}/FB2?epub=1 отдаёт EPUB, собранный из FB2,
чтобы читать FB2 в браузере через тот же epub.js-ридер (оглавление, темы,
шрифты, прогресс, сохранение позиции).
"""
import base64
import io
import re
import uuid
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

CONTAINER = '''<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>'''

CSS = """
body { font-family: serif; line-height: 1.6; }
h1.title { font-size: 1.4em; margin: 1em 0 0.6em; }
h2.subtitle { font-size: 1.1em; margin: 0.8em 0 0.4em; }
p { margin: 0 0 0.6em; text-indent: 1.2em; }
p.empty { text-indent: 0; margin: 0; }
blockquote { margin: 0.6em 1.5em; font-style: italic; }
.epigraph { color: #888; }
.poem { margin: 0.6em 0 0.6em 1.5em; }
.stanza { margin-bottom: 0.6em; }
.v { text-indent: 0; margin: 0; }
.text-author { text-align: right; font-style: italic; text-indent: 0; }
img { max-width: 100%; height: auto; }
table { border-collapse: collapse; margin: 0.6em 0; }
td, th { border: 1px solid #999; padding: 4px 8px; }
"""

XLINK = "{http://www.w3.org/1999/xlink}href"


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _find(el, name):
    if el is None:
        return None
    for ch in el:
        if _local(ch.tag) == name:
            return ch
    return None


def _findall(el, name):
    return [ch for ch in el if _local(ch.tag) == name] if el is not None else []


def _text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


def _decode(data: bytes) -> str:
    """Декодировать FB2 с учётом объявленной кодировки (utf-8 / windows-1251…)."""
    m = re.search(rb'encoding=["\']([\w-]+)["\']', data[:300])
    enc = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _clean_xml(text: str) -> str:
    text = text.lstrip("\ufeff")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    # «голые» амперсанды → &amp; (частая проблема самодельных FB2)
    text = re.sub(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#x[0-9a-fA-F]+);)", "&amp;", text)
    # заставить парсер считать строку utf-8
    text = re.sub(r'(<\?xml[^>]*encoding=["\'])[\w-]+(["\'])', r"\1utf-8\2", text, count=1)
    return text


def fb2_to_epub(data: bytes) -> bytes:
    """Собрать EPUB (bytes) из FB2 (bytes). Бросает ValueError при ошибке разбора."""
    try:
        root = ET.fromstring(_clean_xml(_decode(data)).encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError(f"Не удалось разобрать FB2: {e}")

    desc = _find(root, "description")
    ti = _find(desc, "title-info")
    title = _text(_find(ti, "book-title")) or "Без названия"
    lang = _text(_find(ti, "lang")) or "ru"

    authors = []
    for a in _findall(ti, "author"):
        parts = [_text(_find(a, k)) for k in ("first-name", "middle-name", "last-name")]
        name = " ".join(p for p in parts if p).strip()
        if name:
            authors.append(name)

    # встроенные картинки (base64 в <binary>)
    binaries = {}
    for el in root:
        if _local(el.tag) == "binary":
            bid = el.attrib.get("id")
            if not bid:
                continue
            ctype = el.attrib.get("content-type", "image/jpeg").lower()
            try:
                blob = base64.b64decode("".join((el.text or "").split()))
            except Exception:
                continue
            ext = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png",
                   "image/gif": "gif", "image/svg+xml": "svg", "image/webp": "webp"}.get(ctype, "bin")
            binaries[bid] = (ctype, ext, blob)

    images = {}  # id → (путь в EPUB, content-type, blob)

    def image_ref(href: str):
        ref = (href or "").lstrip("#")
        if ref in binaries:
            if ref not in images:
                ctype, ext, blob = binaries[ref]
                images[ref] = (f"images/{len(images) + 1}.{ext}", ctype, blob)
            return images[ref][0]
        return None

    def render(el) -> str:
        out = []
        if el.text:
            out.append(escape(el.text))
        for ch in el:
            name = _local(ch.tag)
            if name == "emphasis":
                out.append("<em>" + render(ch) + "</em>")
            elif name == "strong":
                out.append("<strong>" + render(ch) + "</strong>")
            elif name == "strikethrough":
                out.append("<s>" + render(ch) + "</s>")
            elif name == "sub":
                out.append("<sub>" + render(ch) + "</sub>")
            elif name == "sup":
                out.append("<sup>" + render(ch) + "</sup>")
            elif name == "code":
                out.append("<code>" + render(ch) + "</code>")
            elif name == "a":
                href = ch.attrib.get(XLINK) or ch.attrib.get("href") or ""
                out.append("<a href=" + quoteattr(href) + ">" + render(ch) + "</a>")
            elif name == "image":
                href = ch.attrib.get(XLINK) or ch.attrib.get("href") or ""
                src = image_ref(href)
                if src:
                    out.append("<img src=" + quoteattr(src) + ' alt=""/>')
            elif name == "p":
                out.append("<p>" + render(ch) + "</p>")
            elif name == "empty-line":
                out.append('<p class="empty">&#160;</p>')
            elif name == "subtitle":
                out.append('<h2 class="subtitle">' + render(ch) + "</h2>")
            elif name == "title":
                out.append('<h1 class="title">' + render(ch) + "</h1>")
            elif name == "epigraph":
                out.append('<blockquote class="epigraph">' + render(ch) + "</blockquote>")
            elif name == "cite":
                out.append("<blockquote>" + render(ch) + "</blockquote>")
            elif name == "text-author":
                out.append('<p class="text-author">' + render(ch) + "</p>")
            elif name == "poem":
                out.append('<div class="poem">' + render(ch) + "</div>")
            elif name == "stanza":
                out.append('<div class="stanza">' + render(ch) + "</div>")
            elif name == "v":
                out.append('<p class="v">' + render(ch) + "</p>")
            elif name == "table":
                out.append("<table>" + render(ch) + "</table>")
            elif name == "tr":
                out.append("<tr>" + render(ch) + "</tr>")
            elif name == "td":
                out.append("<td>" + render(ch) + "</td>")
            elif name == "th":
                out.append("<th>" + render(ch) + "</th>")
            elif name == "section":
                out.append(render(ch))
            elif name == "binary":
                pass
            else:
                out.append(render(ch))
            if ch.tail:
                out.append(escape(ch.tail))
        return "".join(out)

    # главы: по одному xhtml на каждую секцию body
    chapters = []  # (заголовок для TOC, html)
    bodies = [el for el in root if _local(el.tag) == "body"]
    for body in bodies:
        body_name = (body.attrib.get("name") or "").strip()
        lead = []
        sections = []
        for ch in body:
            n = _local(ch.tag)
            if n == "section":
                sections.append(ch)
            elif not sections:
                lead.append(render(ch))
        if not sections:
            content = "".join(lead) or render(body)
            ch_title = "Примечания" if body_name == "notes" else title
            chapters.append((ch_title, content))
            continue
        for si, sec in enumerate(sections):
            sec_title_el = _find(sec, "title")
            sec_title = _text(sec_title_el) or (f"Глава {si + 1}")
            inner = []
            if si == 0 and lead:
                inner.extend(lead)
            # рендерим секцию без повторного заголовка в теле? заголовок уже станет h1 внутри
            inner.append(render(sec))
            chapters.append((sec_title, "".join(inner)))

    if not chapters:
        raise ValueError("В FB2 не найдено текста")

    uid = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, "biblio-fb2:" + title))
    files = {}
    manifest = ['<item id="css" href="style.css" media-type="text/css"/>']
    spine = []
    nav_items = []
    for i, (ct, html) in enumerate(chapters, 1):
        fname = f"ch{i}.xhtml"
        doc = ('<?xml version="1.0" encoding="utf-8"?>\n'
               '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">'
               '<head><title>{t}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>'
               '<body>{html}</body></html>').format(lang=escape(lang), t=escape(ct), html=html)
        files["OEBPS/" + fname] = doc
        manifest.append(f'<item id="ch{i}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{i}"/>')
        nav_items.append(f'<li><a href="{fname}">{escape(ct)}</a></li>')

    for j, (ref, (fname, ctype, blob)) in enumerate(images.items(), 1):
        files["OEBPS/" + fname] = blob
        manifest.append(f'<item id="img{j}" href="{fname}" media-type="{escape(ctype)}"/>')

    creators = "".join(f"<dc:creator>{escape(a)}</dc:creator>" for a in authors)
    opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="{escape(lang)}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">{uid}</dc:identifier>
    <dc:title>{escape(title)}</dc:title>
    {creators}
    <dc:language>{escape(lang)}</dc:language>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    {"".join(manifest)}
  </manifest>
  <spine>{"".join(spine)}</spine>
</package>'''
    nav = f'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{escape(lang)}" lang="{escape(lang)}">
<head><title>{escape(title)}</title></head>
<body><nav epub:type="toc"><h1>{escape(title)}</h1><ol>{"".join(nav_items)}</ol></nav></body></html>'''

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        zi = zipfile.ZipInfo("mimetype")
        zi.compress_type = zipfile.ZIP_STORED
        z.writestr(zi, "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/style.css", CSS)
        for name, content in files.items():
            z.writestr(name, content)
    return buf.getvalue()