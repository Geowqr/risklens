"""Portable, in-memory task downloads."""
import html
import io
import re
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape

import pandas as pd


def html_report(title, scope, sections, plots=None):
    esc = html.escape
    include_js = True
    content = [f"<h1>{esc(title)}</h1><aside>{esc(scope)}</aside>"]
    for heading, text, frame in sections:
        content.append(f"<section><h2>{esc(heading)}</h2><p>{esc(text)}</p>")
        if frame is not None:
            if plots and heading in plots:
                from .report_additions import html_chart
                plot = plots[heading]
                if isinstance(plot, dict):
                    from .chart_tools import html_plot
                    content.append(html_plot(plot, include_js))
                    include_js = False
                else:
                    content.append(html_chart(plot))
            elif "月末合同数" in frame and frame["月末合同数"].max():
                peak = frame["月末合同数"].max()
                for name, n in zip(frame["阶段"], frame["月末合同数"]):
                    content.append(f'<div class="chart">{esc(name)}<meter value="{int(n)}" max="{int(peak)}"></meter>{int(n):,}</div>')
            content.append('<div class="grid">' + frame.to_html(index=False, na_rep="—", border=0,
                           float_format=lambda v: f"{v:,.5f}".rstrip("0").rstrip(".")) + '</div>')
        content.append("</section>")
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>""" + esc(title) + """</title><style>
body{margin:auto;max-width:1030px;padding:4%;font:15px/1.8 system-ui;color:#21273e;background:#f4f7fc}
h1{letter-spacing:.03em}h2{font-size:19px;color:#48358b}p,aside{white-space:pre-line}
aside{color:#526080}section{margin:24px 0;background:white;border-radius:20px;padding:18px 26px}
.grid{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:7px;text-align:left;border-bottom:1px solid #e1e6f2;overflow-wrap:anywhere}th{background:#eaf0fa}
.chart{display:grid;grid-template-columns:50px 1fr 80px;align-items:center;gap:8px}meter{width:100%}
button{float:right;padding:9px 16px;border:none;background:#543ea1;color:white;border-radius:20px;cursor:pointer}
@media print{button{display:none}body,section{background:white;margin:0;padding:0}.grid{overflow:visible}
th,td{font-size:8pt;padding:3px}tr{break-inside:avoid}h2{break-after:avoid}@page{size:A4 landscape;margin:14mm}}
</style><body><button onclick="window.print()">打印 / 保存 PDF</button>""" + "".join(content) + "</body></html>").encode()


def word_report(title, scope, sections):
    """Write a minimal OOXML document with editable tables and repeated column headers."""
    def paragraph(value, size=21, color="233454", bold=False):
        value = escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value)))
        return ('<w:p><w:pPr><w:spacing w:before="60" w:after="80"/></w:pPr><w:r><w:rPr>'
                '<w:rFonts w:ascii="Calibri" w:eastAsia="Microsoft YaHei"/>'
                + ('<w:b/>' if bold else '') + f'<w:sz w:val="{size}"/><w:color w:val="{color}"/>'
                f'</w:rPr><w:t xml:space="preserve">{value}</w:t></w:r></w:p>')

    body = [paragraph(title, 38, "393075", True)]
    body.extend(paragraph(s, 19, "506581") for s in scope.splitlines())
    for heading, text, frame in sections:
        body.append(paragraph(heading, 27, "443388", True))
        body.extend(paragraph(line) for line in text.splitlines() if line.strip())
        if frame is None:
            continue
        width = 14400 // len(frame.columns)
        body.append('<w:tbl><w:tblPr><w:tblW w:w="14400" w:type="dxa"/><w:tblLayout w:type="fixed"/></w:tblPr>'
                    '<w:tblGrid>' + f'<w:gridCol w:w="{width}"/>' * len(frame.columns) + '</w:tblGrid>')
        for i, row in enumerate([list(frame), *frame.itertuples(index=False, name=None)]):
            shade = "E2E7FA" if not i else ("F3F7FC" if i % 2 else "FFFFFF")
            body.append('<w:tr>' + ('' if i else '<w:trPr><w:tblHeader/></w:trPr>'))
            for value in row:
                value = "—" if pd.isna(value) else f"{value:,.5f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
                body.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:shd w:fill="{shade}"/></w:tcPr>'
                            + paragraph(value, 17 if len(row) < 9 else 15, bold=not i) + '</w:tc>')
            body.append('</w:tr>')
        body.append('</w:tbl>')
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as doc:
        doc.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        doc.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                     + ''.join(body) + '<w:sectPr><w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
                     '<w:pgMar w:top="1050" w:bottom="1050" w:left="1200" w:right="1200" w:header="500" w:footer="500" w:gutter="0"/>'
                     '</w:sectPr></w:body></w:document>')
    return buf.getvalue()


def workbook(tables):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    buf = io.BytesIO()
    book = Workbook()
    book.remove(book.active)
    for title, frame in tables.items():
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "A2"
        sheet.append(list(frame))
        for i, cell in enumerate(sheet[1], 1):
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="433A80")
            sheet.column_dimensions[get_column_letter(i)].width = 24
        for i, row in enumerate(frame.itertuples(index=False, name=None), 2):
            for j, value in enumerate(row, 1):
                cell = sheet.cell(i, j, None if pd.isna(value) else value)
                if isinstance(value, str):
                    cell.data_type = "s"
        sheet.auto_filter.ref = sheet.dimensions
    book.save(buf)
    return buf.getvalue()
