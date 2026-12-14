"""Bind GovInfo originals to official issue metadata."""
from datetime import date
import asyncio
import json
import re
from urllib.parse import urlsplit

from lxml import etree

from .external_sources import ExternalSourceError, ProviderHit, _host_in_domains
from sec_agent.research.reviewed_evidence_pack import canonical_digest


def bill_package(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'www.govinfo.gov' or parsed.query:
        return None
    match = re.fullmatch(r'/(?:content/pkg|app/details)/(BILLS-\d+[a-z]+\d+[a-z]+)(?:/[^?#]*)?', parsed.path)
    return match[1] if match else None


def mods_bill_record(xml, package, original_url):
    try:
        root = etree.fromstring(xml.encode(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise ExternalSourceError('govinfo_metadata_invalid') from exc
    ns = {'m':'http://www.loc.gov/mods/v3'}
    details = 'https://www.govinfo.gov/app/details/' + package
    identities = root.xpath('./m:identifier[@type="uri"]/text()', namespaces=ns)
    urls = root.xpath('./m:location/m:url/text()', namespaces=ns)
    days = root.xpath('./m:originInfo/m:dateIssued[@encoding="w3cdtf"]/text()', namespaces=ns)
    if details not in identities or len(set(days)) != 1 or original_url not in urls + [details]:
        raise ExternalSourceError('govinfo_metadata_identity_mismatch')
    try:
        day = date.fromisoformat(days[0])
    except ValueError as exc:
        raise ExternalSourceError('govinfo_issue_date_invalid') from exc
    target = original_url
    if target == details:
        choices = root.xpath('./m:location/m:url[@displayLabel="HTML rendition"]/text()', namespaces=ns)
        if len(choices) != 1 or bill_package(choices[0]) != package:
            raise ExternalSourceError('govinfo_readable_rendition_unresolved')
        target = choices[0]
    title = ' '.join(root.xpath('./m:titleInfo/m:title/text()', namespaces=ns))
    return target, day, title


async def resolve_bill(candidate, fetcher):
    package = bill_package(candidate.canonical_url)
    metadata_url = f'https://www.govinfo.gov/metadata/pkg/{package}/mods.xml'
    page = await fetcher.fetch(metadata_url, timeout_seconds=15)
    if page.final_url != metadata_url or not page.html:
        raise ExternalSourceError('govinfo_metadata_unavailable')
    target, day, title = mods_bill_record(page.html, package, candidate.canonical_url)
    fields = {'published_at':day.isoformat(), 'snippet':''}
    if title:
        fields['title'] = title[:512]
    if target != candidate.canonical_url:
        fields.update(canonical_url=target, candidate_id=canonical_digest({
            'discovered_candidate':candidate.candidate_id, 'official_rendition':target}))
    return candidate.model_copy(update=fields), day


def federal_register_number(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname != 'www.federalregister.gov'
            or parsed.username or parsed.port or parsed.query or parsed.fragment):
        return None
    match = re.fullmatch(r'/(?:d/|documents/\d{4}/\d{2}/\d{2}/)(\d{4}-\d{5})(?:/[^/]+)?', parsed.path)
    return match[1] if match else None


def federal_register_query_url(query, domains=()):
    """Dispatch precisely identified Federal Register queries to the publisher."""
    if not re.search(r'\bfederal register\b|联邦公报', query, re.I):
        return None
    if domains and not _host_in_domains('www.federalregister.gov', domains):
        return None
    numbers = set(re.findall(r'(?<![A-Za-z0-9_-])((?:19|20)[0-9]{2}-[0-9]{5})(?![A-Za-z0-9_-])', query))
    if len(numbers) == 1:
        return f'https://www.federalregister.gov/d/{next(iter(numbers))}'
    return None


class FederalRegisterReference:
    provider_id = 'federal_register_document_reference'

    def __init__(self, url):
        self.url = url

    async def search(self, request):
        return (ProviderHit(url=self.url, title=self.url),)


async def resolve_federal_register(candidate, fetcher, cutoff, *, admitted_domains=(),
                                   start_published_date=None, end_published_date=None):
    """Resolve an identified publication to the exact GovInfo PDF."""
    number = federal_register_number(candidate.canonical_url)
    metadata_url = f'https://www.federalregister.gov/api/v1/documents/{number}.json'
    metadata = await fetcher.fetch(metadata_url, timeout_seconds=10)
    if metadata.final_url != metadata_url or not metadata.html:
        raise ExternalSourceError('federal_register_metadata_unavailable')
    try:
        record = json.loads(metadata.html)
        if not isinstance(record, dict) or record['document_number'] != number:
            raise ValueError('number mismatch')
        day = date.fromisoformat(record['publication_date'])
        title = record['title'].strip()
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ExternalSourceError('federal_register_metadata_invalid') from exc
    original = f'https://www.govinfo.gov/content/pkg/FR-{day.isoformat()}/pdf/{number}.pdf'
    if record.get('pdf_url') != original or not title:
        raise ExternalSourceError('federal_register_archive_identity_mismatch')
    if day > cutoff:
        return 'after_cutoff'
    if ((start_published_date and day < start_published_date)
            or (end_published_date and day > end_published_date)):
        return 'outside_publication_range'
    if admitted_domains and not _host_in_domains('www.govinfo.gov', admitted_domains):
        return 'federal_register_archive_outside_requested_domains'
    page = await fetcher.fetch(original, timeout_seconds=18)
    if (page.final_url != original or page.content_type != 'application/pdf'
            or not (page.extracted_text or '').strip()):
        raise ExternalSourceError('federal_register_archive_unavailable')
    return candidate.model_copy(update={
        'canonical_url': original, 'source_domain': 'www.govinfo.gov',
        'published_at': day.isoformat(), 'title': title[:512], 'snippet': '',
        'candidate_id': canonical_digest({'discovered_candidate': candidate.candidate_id,
                                          'official_rendition': original}),
    })


async def govuk_publication_day(url, fetcher):
    """Use the publisher's Content API for dates missing from a readable page."""
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc != 'www.gov.uk' or parsed.query or parsed.fragment
            or not re.fullmatch(r'/government/(?:publications|news|consultations|speeches|statistics|'
                                r'collections|publications-policy-papers)/[a-z0-9-]+(?:/[a-z0-9-]+)?',
                                parsed.path)):
        return None
    endpoint = 'https://www.gov.uk/api/content' + parsed.path
    page = await fetcher.fetch(endpoint, timeout_seconds=10)
    if page.final_url != endpoint or not page.html:
        raise ExternalSourceError('govuk_content_metadata_unavailable')
    from .publication_metadata import explicit_day
    try:
        record = json.loads(page.html)
        if record['base_path'] != parsed.path or not record['content_id'] or record.get('withdrawn_notice'):
            raise ValueError('content identity')
        first = explicit_day(record['first_published_at'])
        updated = explicit_day(record['public_updated_at'])
        if not first or not updated:
            raise ValueError('publication or public update missing')
    except (KeyError, TypeError, ValueError) as exc:
        raise ExternalSourceError('govuk_content_metadata_invalid') from exc
    # This is the eligibility day for the current public version. Both raw
    # fields retain distinct meanings in the publisher response.
    return first, updated


def eu_official_journal_id(url):
    """Identify a specific published EU act, excluding consolidated versions."""
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != 'eur-lex.europa.eu' or parsed.query:
        return None
    match = re.fullmatch(r'/eli/(reg|dir|dec)/((?:19|20)[0-9]{2})/([0-9]{1,4})/oj/([a-z]{3})(?:/(?:pdf|html))?', parsed.path)
    if not match:
        return None
    kind, year, number, language = match.groups()
    code = {'reg':'R','dir':'L','dec':'D'}[kind]
    return f'3{year}{code}{int(number):04d}', f'/eli/{kind}/{year}/{number}/oj', language


def cellar_notice_day(xml, celex, eli):
    try:
        root = etree.fromstring(xml.encode(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
        work = root.xpath('./WORK')
        [record] = work
        if (set(record.xpath('./RESOURCE_LEGAL_ID_CELEX/VALUE/text()')) != {celex}
                or set(record.xpath('./RESOURCE_LEGAL_ELI/VALUE/text()')) != {'http://data.europa.eu'+eli}):
            raise ValueError('EU act identity')
        # Older acts are published in a journal issue; newer acts have
        # their own publication date. Both must agree if both are supplied.
        dates = set(record.xpath('./OFFICIAL-JOURNAL-ACT_DATE_PUBLICATION/VALUE/text()'))
        for issue in record.xpath('./RESOURCE_LEGAL_PUBLISHED_IN_OFFICIAL-JOURNAL/EMBEDDED_NOTICE/WORK'):
            if issue.xpath('./WORK_HAS_RESOURCE-TYPE/OP-CODE/text()') == ['OJ']:
                dates.update(issue.xpath('./WORK_DATE_DOCUMENT/VALUE/text()'))
        [day] = dates
        return date.fromisoformat(day)
    except (ValueError, etree.XMLSyntaxError) as exc:
        raise ExternalSourceError('cellar_official_metadata_unverified') from exc


async def cellar_renditions(celex, language, guard):
    """Read the publisher's same-host negotiation links without following HTTP."""
    import httpx
    from .public_network import http_options
    origin = 'https://publications.europa.eu'
    endpoint = await asyncio.to_thread(guard.validate, f'{origin}/resource/celex/{celex}')

    async def negotiate(client, accept, suffix):
        async with client.stream('GET',endpoint,headers={'Accept':accept,'Accept-Language':language}) as response:
            location = urlsplit(response.headers.get('Location',''))
            match = re.fullmatch(r'/resource/cellar/([0-9a-f-]{36})'+suffix, location.path)
            if (response.status_code != 303 or location.netloc != 'publications.europa.eu'
                    or location.scheme not in {'http','https'} or location.fragment or not match):
                raise ExternalSourceError('cellar_rendition_identity_unverified')
            target = origin+location.path+(f'?{location.query}' if location.query else '')
            return match[1], target

    try:
        async with httpx.AsyncClient(timeout=8,follow_redirects=False,**http_options()) as client:
            meta, pdf = await asyncio.gather(
                negotiate(client,'application/xml;notice=tree',r'/xml/tree'),
                negotiate(client,'application/pdf',r'\.\d{4}\.\d{2}/DOC_\d+'))
    except httpx.HTTPError as exc:
        raise ExternalSourceError('cellar_rendition_request_failed') from exc
    if meta[0] != pdf[0]:
        raise ExternalSourceError('cellar_rendition_identity_unverified')
    return meta[1], pdf[1]


async def resolve_eu_official_journal(candidate, fetcher, guard, cutoff, *, admitted_domains=()):
    celex, eli, language = eu_official_journal_id(candidate.canonical_url)
    if admitted_domains and not _host_in_domains('publications.europa.eu',admitted_domains):
        return None
    notice, original = await cellar_renditions(celex,language,guard)
    page = await fetcher.fetch(notice,timeout_seconds=12)
    if page.final_url != notice or not page.html:
        raise ExternalSourceError('cellar_official_metadata_unavailable')
    day = cellar_notice_day(page.html,celex,eli)
    if day > cutoff:
        return 'after_cutoff'
    pdf = await fetcher.fetch(original,timeout_seconds=25)
    if (pdf.final_url != original or pdf.content_type != 'application/pdf'
            or not (pdf.extracted_text or '').strip()):
        raise ExternalSourceError('cellar_official_pdf_unavailable')
    return candidate.model_copy(update={
        'canonical_url':original, 'source_domain':'publications.europa.eu',
        'published_at':day.isoformat(), 'snippet':'',
        'title':f'EU Official Journal document {celex} ({language})',
        'candidate_id':canonical_digest({'discovered_candidate':candidate.candidate_id,'official_rendition':original}),
    })
