"""Read registered local government's public meeting records through Legistar."""
from datetime import date, timedelta
import json
from typing import Literal
from urllib.parse import urlencode

from langchain_core.tools import tool

from sec_agent.research_foundation.external_sources import ExternalSourceError, PublicURLGuard, StaticHTTPPageFetcher
from .conversation_agent import GrantedTool
from .market_prices import task_cutoff


def public_meeting_tool(*, research_as_of=None, fetcher=None):
    source = fetcher or StaticHTTPPageFetcher(guard=PublicURLGuard(), maximum_redirects=0,
                                             maximum_response_bytes=2_000_000, accept='application/json')
    cutoff = task_cutoff(research_as_of)
    base = 'https://webapi.legistar.com/v1/harriscountytx/Events'

    async def get(url):
        page = await source.fetch(url, timeout_seconds=15)
        return json.loads(page.html)

    @tool(response_format='content_and_artifact')
    async def read_public_meetings(operation: Literal['list_events','list_items'], start_date: date, end_date: date,
                                  event_id: int | None = None, offset: int = 0, limit: int = 10):
        """Locate public Harris County, Texas Commissioners Court records.

        Dates are inclusive county meeting dates, limited to 31 days. List
        events, then pass the returned event_id to list public agenda items.
        An agenda and a draft minutes status do not establish approval. Review
        the official minutes or the item's final action/attachment when public.
        This is a current public catalog with revision timestamps, not a
        reconstructed historical version or the full text of an attachment.
        """
        body = {'jurisdiction':'US-TX Harris County','operation':operation,'rows':[],
                'start_date':start_date.isoformat(),'end_date':end_date.isoformat(),
                'event_id':event_id,'offset':offset,'source_role':'official_meeting_navigation',
                'catalog_url':'https://harriscountytx.legistar.com/',
                'writer_citable':False,'historical_vintage_verified':False}
        if (start_date > end_date or (end_date-start_date).days >= 31 or not 1 <= limit <= 30
                or not 0 <= offset <= 5000 or (cutoff and end_date >= cutoff.date())
                or (operation == 'list_events' and event_id is not None)
                or (operation == 'list_items' and (event_id is None or event_id < 1))):
            body['status']='invalid_or_out_of_scope'
            return json.dumps(body), body
        right = end_date + timedelta(days=1)
        if operation == 'list_events':
            params = {'$filter':f"EventBodyId eq 138 and EventDate ge datetime'{start_date}T00:00:00'"
                                f" and EventDate lt datetime'{right}T00:00:00'",
                      '$orderby':'EventDate,EventId','$top':limit+1,'$skip':offset}
            url = base + '?' + urlencode(params)
        else:
            url = f'{base}/{event_id}/EventItems?' + urlencode(
                {'$orderby':'EventItemAgendaSequence,EventItemId','$top':limit+1,'$skip':offset})
        body['source_url'] = url
        try:
            if operation == 'list_items':
                event = await get(f'{base}/{event_id}')
                if (event['EventId'] != event_id or event['EventBodyName'] != 'Commissioners Court'
                        or not start_date <= date.fromisoformat(event['EventDate'][:10]) <= end_date):
                    raise ValueError('meeting_identity_or_date_mismatch')
                body['event'] = {k:event.get(k) for k in ('EventId','EventDate','EventBodyName',
                    'EventAgendaStatusName','EventMinutesStatusName','EventLastModifiedUtc','EventMinutesFile','EventAgendaFile')}
            rows = await get(url)
            if not isinstance(rows, list) or len(rows) > limit+1:
                raise ValueError('meeting_catalog_response_schema_mismatch')
            if operation == 'list_events':
                if any(row['EventBodyName'] != 'Commissioners Court'
                       or not start_date <= date.fromisoformat(row['EventDate'][:10]) <= end_date for row in rows):
                    raise ValueError('meeting_catalog_response_date_mismatch')
                fields = ('EventId','EventDate','EventBodyName','EventAgendaStatusName',
                          'EventMinutesStatusName','EventLastModifiedUtc','EventMinutesFile','EventAgendaFile')
            else:
                if any(row['EventItemEventId'] != event_id for row in rows):
                    raise ValueError('meeting_item_event_mismatch')
                fields = ('EventItemId','EventItemEventId','EventItemMatterFile','EventItemTitle',
                          'EventItemMinutesActionName','EventItemPassedFlag','EventItemLastModifiedUtc')
            body.update(status='ok' if rows else 'no_public_records_in_page',
                        rows=[{field:row.get(field) for field in fields} for row in rows[:limit]],
                        next_offset=offset+limit if len(rows)>limit else None)
        except ExternalSourceError as exc:
            body.update(status='provider_unavailable',code=exc.code)
        except (ValueError, KeyError, TypeError) as exc:
            body.update(status='source_identity_unconfirmed',code=str(exc))
        return json.dumps(body,ensure_ascii=False), body

    return GrantedTool(read_public_meetings, 'read', '登记辖区的公开会议、议程及行动状态')
