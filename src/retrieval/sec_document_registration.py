"""Exact SEC document registration from a captured submission and original link."""
from datetime import date
from hashlib import sha256
import re
from urllib.parse import urljoin

from .filing_document_identity import original_filing_key

_ACCESSION = re.compile(r'\d{10}-\d{2}-\d{6}')
_FORM = re.compile(r'[A-Z0-9-]+(?: [A-Z0-9-]+)*(?:/A)?')
_EXHIBIT = re.compile(r'(?:EX(?:HIBIT)?[- .]*)?(\d+[A-Z]?(?:\.[A-Z0-9]+)*)', re.I)


def cik(value):
    if isinstance(value, (int, str)) and re.fullmatch(r'[0-9]{1,10}', str(value)):
        return str(int(value)) if int(value) else None
    return None


def iso_date(value):
    try:
        return date.fromisoformat(value).isoformat() if len(value) == 10 else None
    except (TypeError, ValueError):
        return None


def primary_document_file(value):
    if not isinstance(value, str):
        return None
    if match := re.fullmatch(r'xslForm13F_X[0-9]+/(primary_doc\.xml)', value):
        return match[1]
    return value if re.fullmatch(r'[a-zA-Z0-9_.-]+\.(?i:html?|xml|pdf)', value) else None


def exhibit_number(parent_html, parent_url, document_url):
    """Use a unique exhibit label attached to the exact link in the parent."""
    from lxml import html
    from lxml.etree import ParserError
    try:
        root = html.fromstring(parent_html)
    except (ParserError, ValueError):
        return None
    numbers = set()
    for link in root.xpath('//a[@href]'):
        if original_filing_key(urljoin(parent_url, link.get('href'))) != document_url:
            continue
        label = link.text_content().strip()
        # A link may wrap a date in the description cell. A bare "1" in
        # that cell cannot compete with the explicit exhibit number.
        if ('.' in label or label.upper().startswith('EX')) and (m := _EXHIBIT.fullmatch(label)):
            numbers.add(m[1].upper())
        for row in link.iterancestors('tr'):
            for cell in row.xpath('./td | ./th'):
                cell_label = cell.text_content().strip()
                if not cell_label:
                    continue
                cell_targets = {original_filing_key(urljoin(parent_url, a.get('href')))
                                for a in cell.xpath('.//a[@href]')}
                if (not cell_targets or cell_targets == {document_url}) and (m := _EXHIBIT.fullmatch(cell_label)):
                    numbers.add(m[1].upper())
                break
            break
    return next(iter(numbers)) if len(numbers) == 1 else None


def register(url, filing, *, parent_html=None, original=None):
    """Project catalog facts only for the exact SEC file or a linked exhibit."""
    url = original_filing_key(url)
    if not url:
        return None
    folder, filename = url.rsplit('/', 1)
    archive, accession = folder.split('/')[-2:]
    accession_number = filing.get('accession')
    form = filing.get('form')
    primary = primary_document_file(filing.get('primary_document'))
    if (not cik(archive) or not isinstance(accession_number, str) or not _ACCESSION.fullmatch(accession_number)
            or accession_number.replace('-', '') != accession or not isinstance(form, str) or not _FORM.fullmatch(form)
            or primary is None):
        return None
    primary_url = folder + '/' + primary
    if original_filing_key(filing.get('url')) != primary_url:
        return None
    result = dict(url=url, cik=cik(archive), accession=accession_number, primary_url=primary_url,
                  parent_form=form, filed_at=iso_date(filing.get('filed_at')),
                  parent_report_date=iso_date(filing.get('period_end')))
    if filename == primary:
        return dict(result, role='primary', form=form, period_end=result['parent_report_date'])
    if parent_html and (number := exhibit_number(parent_html, primary_url, url)):
        return dict(result, role='exhibit', form='EX-' + number, period_end=None,
                    parent_raw_sha256=sha256(parent_html).hexdigest())
    # A captured member may carry the original EDGAR <DOCUMENT> wrapper.
    # Require its exact filename and type before the text, not body naming.
    if original and (m := re.match(rb'\s*<DOCUMENT>\s*<TYPE>(EX-\d+[A-Z]?(?:\.[A-Z0-9]+)*)'
            rb'\s*<SEQUENCE>\d+\s*<FILENAME>([^\r\n<]+)', original, re.I)):
        if m[2].strip() == filename.encode():
            return dict(result, role='exhibit', form=m[1].decode('ascii').upper(), period_end=None,
                        member_raw_sha256=sha256(original).hexdigest())
    return None


def verified_registration(value, url):
    """Verify the scope and shape of metadata carried by a bound source bundle."""
    if not isinstance(value, dict) or not (key := original_filing_key(url)) or value.get('url') != key:
        return None
    parent = original_filing_key(value.get('primary_url'))
    archive, accession = key.split('/')[-3:-1]
    stated = value.get('accession')
    if (not parent or parent.rsplit('/', 1)[0] != key.rsplit('/', 1)[0]
            or not isinstance(stated, str) or not _ACCESSION.fullmatch(stated)
            or stated.replace('-', '') != accession or value.get('cik') != cik(archive)):
        return None
    if value.get('role') == 'primary' and key == parent:
        form = value.get('form')
        if isinstance(form, str) and _FORM.fullmatch(form) and form == value.get('parent_form'):
            if value.get('period_end') == value.get('parent_report_date'):
                return value
    if (value.get('role') == 'exhibit' and key != parent and value.get('period_end') is None
            and re.fullmatch(r'EX-\d+[A-Z]?(?:\.[A-Z0-9]+)*', str(value.get('form')))
            and any(re.fullmatch(r'[0-9a-f]{64}', str(value.get(k))) for k in ('parent_raw_sha256','member_raw_sha256'))):
        return value
    if (value.get('role') == 'filing_member' and key != parent and value.get('period_end') is None
            and re.fullmatch(r'(?:INFORMATION TABLE|[A-Z0-9-]+(?:[./][A-Z0-9]+)*)', str(value.get('form')))
            and value.get('filing_index_url') == key.rsplit('/', 1)[0] + '/' + stated + '-index.htm'
            and re.fullmatch(r'[0-9a-f]{64}', str(value.get('filing_index_sha256')))):
        return value
    return None
