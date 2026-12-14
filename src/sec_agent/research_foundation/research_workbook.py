"""A small .xlsx bridge. Keep the original package, cell locators and expressions.

Import simple arithmetic into the existing named calculator. Everything else
remains Excel-owned. Never pass a saved formula cache off as a fresh estimate.
"""
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
import posixpath
import re
from zipfile import ZipFile, BadZipFile

from lxml import etree

from .ongoing_research import Content, Entry, Evidence

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'


def _xml(data):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError('不支持含 DTD 的工作簿')
    return root


def _parts(z):
    if len(z.infolist()) > 800 or sum(i.file_size for i in z.infolist()) > 24*1024**2:
        raise ValueError('请先导出需要跟踪的工作表')
    if len(set(z.namelist())) != len(z.namelist()):
        raise ValueError('工作簿部件重复')
    for name in z.namelist():
        if not name.lower().endswith(('.xml', '.rels')) or '_xmlsignatures' in name.lower():
            raise ValueError('首版只接收无宏、无嵌入对象的普通 xlsx 表')
        root = _xml(z.read(name))
        if name.endswith('.rels') and any(
                x.get('TargetMode') == 'External' and not x.get('Type','').endswith('/hyperlink') for x in root):
            raise ValueError('请先移除外部数据连接，普通超链接可以保留')
        if name.startswith('xl/worksheets/sheet') and name.endswith('.xml'):
            if len(root.findall('.//'+NS+'c')) > 20000 or any(
                    int(r.get('r', '1')) > 5000 for r in root.iter(NS+'row')):
                raise ValueError('请先缩小工作表范围')
    book = _xml(z.read('xl/workbook.xml'))
    paths = {r.get('Id'): posixpath.normpath(posixpath.join('xl',r.get('Target'))).lstrip('/')
             for r in _xml(z.read('xl/_rels/workbook.xml.rels'))}
    sheets = [(s.get('name'), paths[s.get(REL)]) for s in book.iter(NS+'sheet')]
    if not sheets or any(not path.startswith('xl/worksheets/') for _, path in sheets):
        raise ValueError('需要普通工作表')
    return book, sheets


def _expression(formula, sheet, names):
    from openpyxl.formula import Tokenizer
    tokens = []
    for t in Tokenizer(formula).items:
        if t.type == 'WHITE-SPACE':
            continue
        if t.subtype == 'RANGE':
            prefix, sep, addr = t.value.rpartition('!')
            title = prefix.strip("'").replace("''", "'") if sep else sheet
            key = names.get((title, addr.replace('$','').upper()))
            if not key:
                return None
            tokens.append(key)
        elif t.subtype == 'NUMBER' and re.fullmatch(r'[0-9]{1,12}', t.value):
            tokens.append(str(int(t.value)))
        elif t.value in ('+', '-', '*', '/', '(', ')'):
            tokens.append(t.value)
        else:
            return None
    return ' '.join(tokens)


def import_book(name, data):
    if not name.lower().endswith('.xlsx') or PurePosixPath(name).name != name or re.search(r'[\\:\x00-\x1f]', name):
        raise ValueError('请选择 .xlsx 文件')
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError('服务未安装工作簿读取依赖 openpyxl') from exc
    try:
        with ZipFile(BytesIO(data)) as z:
            _, sheets = _parts(z)
        book = load_workbook(BytesIO(data), keep_links=False)
        if len(book.worksheets) != len(sheets):
            raise ValueError('工作表目录不一致')
        return _content(name, sha256(data).hexdigest(), book)
    except ValueError:
        raise
    except (BadZipFile, KeyError, TypeError, IndexError, OSError, AttributeError, etree.XMLSyntaxError) as exc:
        raise ValueError('无法读取工作簿，请检查文件格式和工作表') from exc


def _content(name, fingerprint, book):
    entries, names, formulas = {}, {}, {}
    for i, sheet in enumerate(book.worksheets, 1):
        if sheet.sheet_state != 'visible' or sheet.max_column > 128 or sheet.max_row > 5000 or sheet.max_column*sheet.max_row > 100000:
            raise ValueError('请明确选出可见工作表，最多 128 列、5000 行')
        for row in sheet.iter_rows():
            cells = [c for c in row if c.value is not None or c.hyperlink]
            if not cells:
                continue
            if sheet.row_dimensions[row[0].row].hidden or any(d.hidden for d in sheet.column_dimensions.values()):
                raise ValueError('请先确认并移除隐藏行列')
            text = ' · '.join(f'{c.coordinate} {c.value}' for c in cells if c.data_type not in ('n','f') or c.is_date)
            urls = [c.hyperlink.target for c in cells if c.hyperlink and c.hyperlink.target]
            details = ' '.join([text, *urls]).strip()
            numeric = [c for c in cells if c.value is not None and c.data_type in ('n','f') and not c.is_date]
            for c in numeric or [cells[0]]:
                k = f's{i}_{c.coordinate}'
                location = f'{sheet.title}!{c.coordinate}'
                source = Evidence(source=name, version=fingerprint, location=location, excerpt=details[:1500])
                label = (location + ' ' + details).strip()
                fields = dict(text=label, sources=[source])
                if not numeric:
                    entries[k] = Entry(kind='sheet_note', **fields)
                elif c.data_type == 'f':
                    if not isinstance(c.value, str):
                        raise ValueError('暂不支持数组公式')
                    formulas[k] = (sheet.title, c.value)
                    entries[k] = Entry(kind='excel_formula', unit='ratio' if '%' in c.number_format else '按原表',
                                       text=label+' '+c.value, sources=[source])
                else:
                    names[sheet.title, c.coordinate] = k
                    entries[k] = Entry(kind='sheet_input', value=format(Decimal(str(c.value)), 'f'),
                                       unit='ratio' if '%' in c.number_format else '按原表', **fields)
            if len(entries) > 128:
                raise ValueError('研究条目超过 128 项，请先选出需要跟踪的区域')
    # Resolve forward/cross-sheet references. Untranslated chains remain visibly
    # Excel-owned. No dependency may consume their old saved results.
    while formulas:
        progressed = False
        for k, (title, formula) in list(formulas.items()):
            try:
                expr = _expression(formula, title, names)
            except Exception:  # Unsupported vendor syntax stays in the original.
                expr = None
            if expr and any(part.startswith('s') for part in expr.split()):
                entries[k] = entries[k].model_copy(update=dict(kind='formula', expression=expr))
                names[title, k.split('_', 1)[1]] = k
                del formulas[k]
                progressed = True
        if not progressed:
            break
    if not entries:
        raise ValueError('表中没有可读取的内容')
    return Content(kind='model', title=PurePosixPath(name).stem, entries=entries)


def export_book(edition, data):
    """Patch numeric inputs only. Strip stale cached formula values in the copy."""
    if sha256(data).hexdigest() != edition.workbook:
        raise ValueError('原表版本不匹配')
    original = import_book('source.xlsx', data)
    changes = {}
    for key, start in original.entries.items():
        if start.kind != 'sheet_input':
            continue
        item = edition.entries.get(key)
        if item is None or item.value is None:
            raise ValueError('工作表输入已被删除或改为非数字，不能无损交还')
        if Decimal(item.value) != Decimal(start.value):
            changes[start.sources[0].location] = item.value
    if not changes:
        return data
    out = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(out, 'w') as target:
        book, sheets = _parts(src)
        replacements = {}
        for title, path in sheets:
            sheet = _xml(src.read(path))
            for cell in sheet.iter(NS+'c'):
                location = title+'!'+cell.get('r', '')
                value = cell.find(NS+'v')
                if cell.find(NS+'f') is not None:
                    if value is not None:
                        cell.remove(value)
                    cell.attrib.pop('t', None)
                elif location in changes:
                    if value is None:
                        raise ValueError('找不到原数字')
                    value.text = changes.pop(location)
            replacements[path] = etree.tostring(sheet)
        if changes:
            raise ValueError('有改动未能定位到原表')
        calc = book.find(NS+'calcPr')
        if calc is None:
            calc = etree.SubElement(book, NS+'calcPr')
        calc.attrib.update(dict(calcMode='auto', fullCalcOnLoad='1', forceFullCalc='1'))
        replacements['xl/workbook.xml'] = etree.tostring(book)
        for info in src.infolist():
            target.writestr(info, replacements[info.filename] if info.filename in replacements else src.read(info))
    return out.getvalue()
