"""Evidence acquisition progress bound to the current user question."""
from langchain_core.messages import HumanMessage, ToolMessage


def current_user_question(messages, fallback=None):
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return message.text or fallback
    return fallback


def need_is_question_clause(need, question):
    return bool(need and question and need in " ".join(question.split()))


def public_document_need(messages, document_id):
    needs = set()
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if (isinstance(message, ToolMessage) and message.status == 'success'
                and message.name == 'read_public_source' and isinstance(message.artifact, dict)):
            receipt = message.artifact
            if receipt.get('evidence_need') and any(
                    item.get('document_id') == document_id for item in receipt.get('items', ())):
                needs.add(receipt['evidence_need'])
    return next(iter(needs)) if len(needs) == 1 else None


def source_need_status(body, *, original_items=None):
    items = body.get('items', ()) if original_items is None else original_items
    for status, is_copy in (('original_read', False), ('public_news_copy_read', True)):
        citations = [item['passage_id'] for item in items if item.get('writer_citable')
                     and item.get('passage_id') and item.get('passage')
                     and (item.get('access_scope') == 'public_news_copy_body') == is_copy]
        if citations:
            if body.get('status') == 'official_alternative_read':
                return {'status':'official_alternative_read', 'passage_ids':list(dict.fromkeys(citations))[:3],
                        'requested_source_status':body.get('requested_source_status'), 'source_authority':body.get('provider')}
            return {'status':status, 'passage_ids':list(dict.fromkeys(citations))[:3]}
    if items or body.get('unresolved_originals'):
        return {'status':'locator_only'}
    return {'status':'evidence_missing'}


def evidence_progress(messages, rows):
    """Retain prior verified reads when another route cannot find the same need."""
    if not rows:
        return []
    recent = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage) and isinstance(message.artifact, dict):
            recent.extend(reversed(message.artifact.get('evidence_progress', ())))
        if len(recent) >= 24:
            break
    progress = {}
    priority = {'evidence_missing':0, 'locator_only':1, 'public_news_copy_read':2,
                'official_alternative_read':2, 'original_read':3}
    for row in [*reversed(recent), *rows]:
        key = row.get('need')
        rank = priority.get(row.get('status'))
        if not key or rank is None:
            continue
        previous = progress.get(key)
        if previous is None or rank >= priority[previous['status']]:
            progress[key] = row
    # Always show the current request, even if earlier requests filled the view.
    fresh = list(dict.fromkeys(row['need'] for row in rows))
    return [progress[key] for key in [*fresh, *(k for k in progress if k not in fresh)][:6]]
