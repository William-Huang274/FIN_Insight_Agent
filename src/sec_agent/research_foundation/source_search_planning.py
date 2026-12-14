"""Keep research constraints intact while removing conversational search wrappers."""

import re


def compact_discovery_query(query):
    # Strip instructions to find the material. Keep criteria, exact phrases,
    # names, Boolean syntax, domains, identifiers, version and date words.
    compact = re.sub(
        r'^(?:please\s+(?:find|locate|look\s+up)\s+|(?:find|locate|look\s+up)\s+'
        r'|请(?:帮我)?(?:查找|找一下|搜索)[：:\s]*|帮我(?:查找|找一下|搜索)[：:\s]*)',
        '', query, count=1, flags=re.I,
    )
    compact = re.sub(
        r'(?:[。.!]\s*)when was this (?:version|document) published\s*[?？]\s*$',
        '', compact, count=1, flags=re.I,
    )
    return compact if len(compact.strip()) >= 3 else query
