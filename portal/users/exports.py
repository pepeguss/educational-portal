from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""
WORKBOOK = """<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
  xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Пользователи" sheetId="1" r:id="rId1"/></sheets>
</workbook>"""


def relationship(kind, target):
    return f"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{target}"/>
</Relationships>"""


def accounts_workbook(accounts):
    rows = [('ФИО', 'Логин', 'Пароль'), *accounts]
    data = []
    for row_number, row in enumerate(rows, start=1):
        cells = []
        for column, value in zip('ABC', row):
            # Inline strings keep passwords and logins as text, including leading zeros and "=".
            value = re.sub(r'_(?=x[0-9a-fA-F]{4}_)', '_x005F_', value)
            cells.append(
                f'<c r="{column}{row_number}" t="inlineStr"><is>'
                f'<t xml:space="preserve">{escape(value)}</t></is></c>'
            )
        data.append(f'<row r="{row_number}">{"".join(cells)}</row>')

    sheet = f"""<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <cols>
    <col min="1" max="1" width="38" customWidth="1"/>
    <col min="2" max="3" width="26" customWidth="1"/>
  </cols>
  <sheetData>{"".join(data)}</sheetData>
</worksheet>"""
    workbook = BytesIO()
    with ZipFile(workbook, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', CONTENT_TYPES)
        archive.writestr('_rels/.rels', relationship('officeDocument', 'xl/workbook.xml'))
        archive.writestr('xl/workbook.xml', WORKBOOK)
        archive.writestr('xl/_rels/workbook.xml.rels', relationship('worksheet', 'worksheets/sheet1.xml'))
        archive.writestr('xl/worksheets/sheet1.xml', sheet)
    return workbook.getvalue()
