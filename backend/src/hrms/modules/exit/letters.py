"""Relieving and experience letters, printed with the company brand."""

from __future__ import annotations

import base64
import html
import io
from datetime import date

from hrms.core import document_store


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _logo(asset_bytes: bytes | None) -> str:
    if not asset_bytes:
        return ""
    encoded = base64.b64encode(asset_bytes).decode("ascii")
    return f'<img src="data:image/png;base64,{encoded}" alt="" style="height:48px"/>'


def letter_html(
    *,
    kind: str,
    company: str,
    logo: bytes | None,
    employee_name: str,
    employee_number: str,
    designation: str | None,
    department: str | None,
    joining_date: date | None,
    last_working_day: date | None,
    signatory: str | None,
    signatory_title: str | None,
) -> str:
    title = "Relieving Letter" if kind == "relieving" else "Experience Letter"
    joined = joining_date.isoformat() if joining_date else ""
    left = last_working_day.isoformat() if last_working_day else ""
    body = (
        f"<p>This is to certify that <strong>{_esc(employee_name)}</strong> "
        f"(Employee ID {_esc(employee_number)}) was employed with {_esc(company)} "
        f"as {_esc(designation or 'Employee')}"
        f"{f' in {_esc(department)}' if department else ''}."
        f"</p><p>Date of joining: {_esc(joined)}.<br/>Last working day: {_esc(left)}.</p>"
    )
    if kind == "relieving":
        body += "<p>The employee has been relieved of duties on the last working day above.</p>"
    else:
        body += "<p>We confirm the employment details above for the period served with us.</p>"
    sign = _esc(signatory or company)
    title_line = f"<div>{_esc(signatory_title)}</div>" if signatory_title else ""
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/>
<style>
  @page {{ size: A4; margin: 22mm; }}
  body {{ font-family: sans-serif; color: #1a1a1a; font-size: 13px; line-height: 1.5; }}
  h1 {{ font-size: 20px; margin: 18px 0 8px; }}
  .muted {{ color: #555; font-size: 12px; }}
  .sign {{ margin-top: 48px; }}
</style></head>
<body>
  {_logo(logo)}
  <div class="muted">{_esc(company)}</div>
  <h1>{title}</h1>
  {body}
  <div class="sign">
    <div>For {_esc(company)}</div>
    <div style="margin-top:36px"><strong>{sign}</strong></div>
    {title_line}
  </div>
</body></html>"""


def render_pdf(markup: str) -> bytes:
    """HTML to PDF when WeasyPrint's libraries are installed."""
    from weasyprint import HTML

    return HTML(string=markup).write_pdf()


def render_letter(kind: str, fields: dict) -> bytes:
    """Render a relieving or experience letter PDF using fpdf2."""
    return _fpdf_letter(kind=kind, **fields)


def _safe_text(value: str) -> str:
    return value.encode("latin-1", errors="replace").decode("latin-1")


def _fpdf_letter(
    *,
    kind: str,
    company: str,
    logo: bytes | None,
    employee_name: str,
    employee_number: str,
    designation: str | None,
    department: str | None,
    joining_date: date | None,
    last_working_day: date | None,
    signatory: str | None,
    signatory_title: str | None,
) -> bytes:
    from fpdf import FPDF

    title = "Relieving Letter" if kind == "relieving" else "Experience Letter"
    joined = joining_date.isoformat() if joining_date else ""
    left = last_working_day.isoformat() if last_working_day else ""
    role = designation or "Employee"
    where = f" in {department}" if department else ""
    closing = (
        "The employee has been relieved of duties on the last working day above."
        if kind == "relieving"
        else "We confirm the employment details above for the period served with us."
    )

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_compression(False)
    pdf.set_margins(22, 22, 22)
    pdf.set_auto_page_break(auto=True, margin=22)
    pdf.add_page()

    if logo:
        try:
            pdf.image(io.BytesIO(logo), h=14)
            pdf.ln(3)
        except Exception:
            pass

    pdf.set_font("Helvetica", size=10)
    pdf.set_text_color(85, 85, 85)
    pdf.cell(0, 6, _safe_text(company), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(2)
    pdf.set_font("Helvetica", style="B", size=18)
    pdf.set_text_color(26, 26, 26)
    pdf.cell(0, 10, _safe_text(title), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", size=11)
    intro = (
        f"This is to certify that {employee_name} (Employee ID {employee_number}) "
        f"was employed with {company} as {role}{where}."
    )
    pdf.multi_cell(0, 6, _safe_text(intro), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    dates_text = f"Date of joining: {joined}.\nLast working day: {left}."
    pdf.multi_cell(0, 6, _safe_text(dates_text), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.multi_cell(0, 6, _safe_text(closing), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(14)

    pdf.cell(0, 6, _safe_text(f"For {company}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(10)

    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 6, _safe_text(signatory or company), new_x="LMARGIN", new_y="NEXT")
    if signatory_title:
        pdf.set_font("Helvetica", size=10)
        pdf.cell(0, 6, _safe_text(signatory_title), new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def _wrap(text: str, width: int = 85) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        if len(trial) <= width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _escape(text: str) -> str:
    encoded = text.encode("latin-1", errors="replace").decode("latin-1")
    return encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _jpeg(logo: bytes | None) -> tuple[bytes, int, int] | None:
    if not logo:
        return None
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(logo)).convert("RGB")
    except OSError:
        return None
    image.thumbnail((240, 64))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue(), image.width, image.height


def _plain_pdf(
    *,
    kind: str,
    company: str,
    logo: bytes | None,
    employee_name: str,
    employee_number: str,
    designation: str | None,
    department: str | None,
    joining_date: date | None,
    last_working_day: date | None,
    signatory: str | None,
    signatory_title: str | None,
) -> bytes:
    title = "Relieving Letter" if kind == "relieving" else "Experience Letter"
    joined = joining_date.isoformat() if joining_date else ""
    left = last_working_day.isoformat() if last_working_day else ""
    role = designation or "Employee"
    where = f" in {department}" if department else ""
    closing = (
        "The employee has been relieved of duties on the last working day above."
        if kind == "relieving"
        else "We confirm the employment details above for the period served with us."
    )
    blocks = [
        (company, 12, 20),
        (title, 18, 28),
        (
            f"This is to certify that {employee_name} (Employee ID {employee_number}) "
            f"was employed with {company} as {role}{where}.",
            12,
            18,
        ),
        (f"Date of joining: {joined}.", 12, 16),
        (f"Last working day: {left}.", 12, 16),
        (closing, 12, 22),
        (f"For {company}", 12, 36),
        (signatory or company, 12, 16),
    ]
    if signatory_title:
        blocks.append((signatory_title, 11, 16))
    picture = _jpeg(logo)
    commands: list[str] = []
    y = 780
    if picture:
        jpeg, width, height = picture
        draw_h = 48
        draw_w = max(1, round(draw_h * width / height))
        y = 842 - 56 - draw_h
        commands.append(f"q {draw_w} 0 0 {draw_h} 56 {y} cm /Im1 Do Q")
        y -= 28
    for text, size, gap in blocks:
        for line in _wrap(text):
            commands.append("BT")
            commands.append(f"/F1 {size} Tf")
            commands.append(f"1 0 0 1 56 {y} Tm")
            commands.append(f"({_escape(line)}) Tj")
            commands.append("ET")
            y -= gap
    stream = "\n".join(commands).encode("latin-1", errors="replace")
    resources = "/Font << /F1 5 0 R >>"
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if picture:
        jpeg, width, height = picture
        resources += " /XObject << /Im1 6 0 R >>"
        objects.append(
            (
                f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(jpeg)} >>\nstream\n"
            ).encode()
            + jpeg
            + b"\nendstream"
        )
    objects[2] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        f"/Resources << {resources} >> /Contents 4 0 R >>"
    ).encode()
    return _assemble(objects)


def _assemble(objects: list[bytes]) -> bytes:
    header = b"%PDF-1.4\n"
    chunks = [header]
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(sum(len(chunk) for chunk in chunks))
        chunks.append(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_at = sum(len(chunk) for chunk in chunks)
    xref = [f"xref\n0 {len(objects) + 1}\n".encode(), b"0000000000 65535 f \n"]
    xref.extend(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()
    return b"".join(chunks + xref + [trailer])


def store_letter(tenant_id, case_id, kind: str, data: bytes) -> str:
    key = f"exits/{tenant_id}/{case_id}/{kind}.pdf"
    return document_store.save(key, data)
