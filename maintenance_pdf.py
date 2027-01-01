"""Minimal PDF writer for maintenance history and haul-out lists.

Standard library only. Helvetica text, letter pages, modest memory.
"""
from __future__ import annotations


def _esc(text):
    s = "" if text is None else str(text)
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text, width):
    words = str(text or "").split()
    if not words:
        return [""]
    lines, cur = [], words[0]
    for w in words[1:]:
        trial = cur + " " + w
        if len(trial) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def build_pdf(title, lines, subtitle=None):
    """Return PDF bytes. `lines` is a list of strings."""
    page_w, page_h = 612, 792
    left, top, bottom = 48, 744, 48
    leading = 14
    max_chars = 88
    wrapped = []
    wrapped.append(title or "Boat dashboard")
    if subtitle:
        wrapped.append(subtitle)
        wrapped.append("")
    for line in lines or []:
        wrapped.extend(_wrap(line, max_chars))
    pages = []
    y = top
    buf = ["BT", "/F1 16 Tf", "1 0 0 1 %d %d Tm" % (left, y), "(%s) Tj" % _esc(wrapped[0] if wrapped else title)]
    y -= 22
    rest = wrapped[1:]
    buf.append("/F1 11 Tf")
    for line in rest:
        if y < bottom:
            buf.append("ET")
            pages.append("\n".join(buf))
            buf = ["BT", "/F1 11 Tf"]
            y = top
        buf.append("1 0 0 1 %d %d Tm" % (left, y))
        buf.append("(%s) Tj" % _esc(line))
        y -= leading
    buf.append("ET")
    pages.append("\n".join(buf))

    objs = []
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    kids = []
    # objects: 1 catalog, 2 pages, then per page: page obj + content obj, then font
    font_id = 3 + 2 * len(pages)
    for i in range(len(pages)):
        kids.append("%d 0 R" % (3 + 2 * i))
    objs.append("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(kids), len(pages)))
    for i, content in enumerate(pages):
        page_id = 3 + 2 * i
        cont_id = page_id + 1
        objs.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            "/Resources << /Font << /F1 %d 0 R >> >> >>" % (page_w, page_h, cont_id, font_id)
        )
        stream = content.encode("latin-1", "replace")
        objs.append("<< /Length %d >>\nstream\n" % len(stream) + stream.decode("latin-1") + "\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        chunk = ("%d 0 obj\n" % i).encode("ascii") + body.encode("latin-1", "replace") + b"\nendobj\n"
        out.extend(chunk)
    xref = len(out)
    out.extend(("xref\n0 %d\n" % (len(objs) + 1)).encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(("%010d 00000 n \n" % off).encode("ascii"))
    out.extend(
        ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)).encode("ascii")
    )
    return bytes(out)
