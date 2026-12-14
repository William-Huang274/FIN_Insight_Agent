"""Distinguish known HTTP-200 access interstitials from missing metadata."""
from bs4 import BeautifulSoup

from .external_sources import ExternalSourceError


ERROR_PAGE_LIMIT = 8192


def access_error_code(status, headers, response_prefix):
    """Identify provider verification at the HTTP error boundary."""
    if status not in {401, 403}:
        return None
    content_type = headers.get('content-type', '').split(';', 1)[0].strip().lower()
    if content_type != 'text/html':
        return None
    html = response_prefix.decode('utf-8', errors='replace')
    if (headers.get('x-datadome') or headers.get('x-datadome-cid')) and 'captcha-delivery.com' in html.lower():
        soup = BeautifulSoup(html, 'html.parser')
        if not soup.select('article, main p') and len(soup.get_text(' ', strip=True)) < 400:
            return 'capture_browser_verification_required'
    try:
        check_access_challenge(html)
    except ExternalSourceError as exc:
        return exc.code
    return None


def check_access_challenge(html):
    markers = ('EO_Bot_Ssid', '__tst_status', '/cdn-cgi/challenge-platform/', 'cf-chl-')
    if not any(marker in html for marker in markers):
        return
    soup = BeautifulSoup(html, 'html.parser')
    # Challenge snippets quoted in real articles must remain readable.
    for tag in soup.select('script,style,noscript'):
        tag.decompose()
    if len(soup.get_text(' ', strip=True)) < 240 and not soup.select('article,main p'):
        raise ExternalSourceError('capture_access_challenge')
