"""Read only an observed EIA worksheet and keyed plant rows from a public XLSX."""
from io import BytesIO
from decimal import Decimal, localcontext
from zipfile import ZipFile
import re

from lxml import etree

SHEET_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
DOC_REL_NS = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
USEFUL_FIELDS = ('Plant ID', 'Plant Name', 'Plant State', 'County', 'Generator ID', 'Technology',
                 'Energy Source Code', 'Status', 'Nameplate Capacity (MW)', 'Net Summer Capacity (MW)',
                 'Nameplate Energy Capacity (MWh)', 'Planned Operation Month', 'Planned Operation Year',
                 'Operating Month', 'Operating Year', 'Retirement Month', 'Retirement Year')


def read_xml(archive, name, limit):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError('Unexpected EIA workbook member size')
    return etree.fromstring(archive.read(info), parser=etree.XMLParser(resolve_entities=False, no_network=True))


def sheet_member(archive, sheet_name):
    workbook = read_xml(archive, 'xl/workbook.xml', 100_000)
    sheet_refs = [s.get(DOC_REL_NS + 'id') for s in workbook.iter(SHEET_NS + 'sheet') if s.get('name')==sheet_name]
    if len(sheet_refs) != 1 or not sheet_refs[0]:
        raise ValueError('Requested EIA worksheet not found')
    relations = read_xml(archive, 'xl/_rels/workbook.xml.rels', 100_000)
    paths = [r.get('Target', '').removeprefix('/xl/').removeprefix('xl/') for r in relations
             if r.get('Id')==sheet_refs[0] and r.get('TargetMode')!='External']
    if len(paths) != 1 or not re.fullmatch(r'worksheets/sheet[0-9]+\.xml', paths[0]):
        raise ValueError('Unexpected EIA worksheet relationship')
    member = archive.getinfo('xl/' + paths[0])
    if member.file_size > 70_000_000:
        raise ValueError('EIA worksheet exceeds the streaming size limit')
    return member


def cell_value(cell, strings):
    if cell.get('t') == 'inlineStr':
        return ''.join(t.text or '' for t in cell.iter(SHEET_NS + 't'))
    value = cell.findtext(SHEET_NS + 'v')
    if value is not None and cell.get('t') == 's':
        return strings[int(value)]
    return value


def values_by_column(row, strings):
    return {cell.get('r','').rstrip('0123456789'):cell_value(cell,strings)
            for cell in row if cell.tag == SHEET_NS + 'c'}


def operating_totals(rows):
    """Derived MW per plant and workbook, never combine sheets, units or editions."""
    if not rows or any(row.get("sheet") != "Operating" for row in rows):
        return None
    keys = ("Plant ID", "edition", "source_url")
    first = rows[0]
    scope = {k: first.get(k) for k in keys}
    generators = {str(r.get("Generator ID") or "").strip().casefold() for r in rows}
    if (not all(scope.values()) or "" in generators or len(generators) != len(rows)
            or any(r.get(k) != value for r in rows for k, value in scope.items())):
        return None
    totals = {}
    for field in ("Nameplate Capacity (MW)", "Net Summer Capacity (MW)"):
        values = [str(r.get(field, "")).strip() for r in rows]
        if all(re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", val) for val in values):
            with localcontext() as ctx:
                ctx.prec = 40
                totals[field] = format(sum(map(Decimal, values)), "f")
    if not totals:
        return None
    return {**scope, "sheet":"Operating", "generator_count":len(rows), "calculated_sums":totals,
            "scope":"Computed across all matching rows before pagination. Use once per plant and edition. "
                    "Not an extra row, actual generation, or an official reported total."}


def generator_rows(raw, plant_id, sheet_name, limit):
    with ZipFile(BytesIO(raw)) as archive:
        if len(archive.infolist()) > 150 or len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError('Unexpected EIA archive structure')
        member = sheet_member(archive, sheet_name)
        strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            text = read_xml(archive, 'xl/sharedStrings.xml', 8_000_000)
            strings = [''.join(t.text or '' for t in item.iter(SHEET_NS + 't')) for item in text]
        fields = None
        results = []
        with archive.open(member) as handle:
            for _, row in etree.iterparse(handle,events=('end',),tag=SHEET_NS + 'row',resolve_entities=False,no_network=True):
                row_no = int(row.get('r','0'))
                if fields is None:
                    if row_no > 12:
                        raise ValueError('EIA worksheet identity headers missing')
                    values = values_by_column(row, strings)
                    if {'Plant ID','Generator ID','Status'} <= set(values.values()):
                        fields = {title:column for column,title in values.items() if title in USEFUL_FIELDS}
                else:
                    plant_cell = row.find(f"{SHEET_NS}c[@r='{fields['Plant ID']}{row_no}']")
                    if plant_cell is not None and cell_value(plant_cell, strings) == str(plant_id):
                        values = values_by_column(row, strings)
                        result = {title:values.get(column) for title,column in fields.items()}
                        if not result['Generator ID']:
                            raise ValueError('Matching EIA generator identity missing')
                        results.append({'workbook_row':row_no,**result})
                        if len(results) >= limit:
                            return results
                row.clear()
                while row.getprevious() is not None:
                    del row.getparent()[0]
        if fields is None:
            raise ValueError('EIA worksheet identity headers missing')
        return results
