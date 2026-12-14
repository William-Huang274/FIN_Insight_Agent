"""Bounded static-to-browser transport; version admission stays with discovery."""
import asyncio
import re
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .external_sources import ExternalSourceError


def visible_text(html):
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup.select('script,style,noscript,nav,header,footer'):
        tag.decompose()
    return soup.get_text(' ', strip=True)


def needs_render(html):
    """Only a thin scripted shell warrants a browser, not every undated page."""
    soup = BeautifulSoup(html, 'html.parser')
    if not soup.find('script'):
        return False
    # Publishers also use article for footer/contact cards. Those landmarks
    # cannot establish whether the requested article has hydrated.
    for node in soup.select('nav,header,footer,aside'):
        node.decompose()
    main = soup.select('main,article,[role="main"]')
    # A large navigation shell does not mean the requested document hydrated.
    content = ' '.join(visible_text(str(node)) for node in main) if main else visible_text(html)
    return len(content) < (150 if main else 500)


def observed_navigation(html, url, limit=12):
    """URLs only: undated titles/snippets must not leak through the date gate."""
    soup = BeautifulSoup(html, 'html.parser')
    links = {}
    canonical = soup.select('head link[rel="canonical"][href]')
    if len(canonical) == 1:
        target = urljoin(url, canonical[0]['href']).split('#')[0]
        p = urlsplit(target)
        # A publisher's alternate canonical URL is a useful next read, not
        # authority to transfer the current page's date or content identity.
        if (p.scheme == 'https' and p.hostname == urlsplit(url).hostname
                and not p.username and not p.password and target != url):
            links[target] = -1
    for a in soup.select('a[href]'):
        target = urljoin(url, a['href']).split('#')[0]
        p = urlsplit(target)
        if (p.scheme != 'https' or not p.hostname or p.username or p.password
                or target == url or target in links):
            continue
        # Prefer document/help/pricing routes and article links over global
        # navigation. Use URL structure only, not undated link titles/snippets.
        rank = (0 if re.search(r'(?:docs?\.|/(?:docs?|help|support|pricing)(?:/|$)|billing|plans)',
                               p.hostname + p.path, re.I) else
                1 if a.find_parent(['main', 'article']) else 2)
        links[target] = rank
    # Navigation is selected by the model; never silently fetch every link.
    return [{'url': target, 'writer_citable': False, 'publication_date_inherited': False,
             'readback': {'tool': 'read_public_source', 'arguments': {
                 'operation': 'search', 'query': target}}}
            for target in sorted(links, key=links.get)[:limit]]


class PublicOriginFetcher:
    """One render attempt per fetch; no login, cookie import or CAPTCHA solver."""
    def __init__(self, static, browser):
        self.static, self.browser = static, browser
        self._slots = asyncio.Semaphore(2)

    async def fetch(self, url, *, timeout_seconds):
        from .publisher_state_metadata import hydration_incomplete
        from .official_publication_dates import government_budget_release_navigation
        started = time.monotonic()
        try:
            page = await self.static.fetch(url, timeout_seconds=timeout_seconds)
            if (page.extracted_text is not None
                    or government_budget_release_navigation(page.final_url, page.html)
                    or not (needs_render(page.html) or hydration_incomplete(page.html, page.final_url))):
                return page
            failure = 'capture_dynamic_shell'
        except ExternalSourceError as exc:
            # Retrying a rate limit in a new browser does not respect its meaning.
            if exc.code not in {'capture_http_status_400', 'capture_http_status_403',
                                'capture_http_status_406', 'capture_access_challenge'}:
                raise
            failure = exc.code
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining < 1:
            raise ExternalSourceError(failure + ';browser:capture_browser_deadline')
        try:
            async with asyncio.timeout(remaining):
                async with self._slots:
                    page = await self.browser.fetch(url, timeout_seconds=remaining)
            if needs_render(page.html) or hydration_incomplete(page.html, page.final_url):
                raise ExternalSourceError('capture_browser_content_incomplete')
            return page.model_copy(update={'origin_failure_code': failure})
        except (ExternalSourceError, TimeoutError) as exc:
            raise ExternalSourceError(failure + ';browser:' +
                getattr(exc, 'code', 'capture_browser_timeout')) from exc
