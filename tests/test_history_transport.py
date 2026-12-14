"""Read timeouts for checked project lists. Never send a network request."""
import asyncio
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from apps.workbench.backend import business_transport as bridge


@pytest.fixture
def transport(monkeypatch):
    calls = []

    def reply(request):
        calls.append(request.extensions['timeout'])
        if 'slow' in request.url.params:
            raise httpx.ReadTimeout('private exception detail')
        if 'denied' in request.url.params:
            return httpx.Response(403, json={'detail': 'private reason'})
        return httpx.Response(200, json={'items': []})

    def fake(**options):
        assert options['retries'] == 0
        return httpx.MockTransport(reply)

    monkeypatch.setenv('FINSIGHT_BUSINESS_API_URL', 'http://localhost:9999')
    monkeypatch.setattr(bridge, 'resource_spaces_enabled', lambda: True)
    monkeypatch.setattr(bridge, 'delegate', lambda *args: 'private authorization')
    monkeypatch.setattr(bridge, 'delegated_ssl_context', lambda: True)
    monkeypatch.setattr(bridge.httpx, 'AsyncHTTPTransport', fake)
    return calls


def test_only_authorized_execution_list_get_has_a_longer_read(transport):
    path = f'projects/{uuid4()}/research-executions'
    for method, suffix, seconds in [
        ('GET', path + '?include_read_bindings=true&offset=0', 30),
        ('GET', path + '?offset=50&include_read_bindings=true', 30),
        ('GET', path + '?include_read_bindings=false', 15),
        ('GET', path + '?include_read_bindings=true&include_read_bindings=false', 15),
        ('GET', path, 15),
        ('GET', 'projects?include_read_bindings=true', 15),
        ('POST', path + '?include_read_bindings=true', 15),
    ]:
        assert asyncio.run(bridge.space_business_request('reader', method, suffix)) == {'items': []}
        assert transport.pop() == dict(read=seconds, write=15, pool=15, connect=3)


def test_read_failure_is_closed_logged_without_content_and_never_retried(transport, caplog):
    project = str(uuid4())
    path = f'projects/{project}/research-executions?include_read_bindings=true'
    with pytest.raises(HTTPException) as error:
        asyncio.run(bridge.space_business_request('private reader', 'GET', path + '&slow=1'))
    assert error.value.status_code == 503 and len(transport) == 1
    assert 'failure=ReadTimeout elapsed_ms=' in caplog.text
    assert 'private' not in caplog.text and project not in caplog.text
    with pytest.raises(HTTPException) as denied:
        asyncio.run(bridge.space_business_request('private reader', 'GET', path + '&denied=1'))
    assert denied.value.status_code == 403 and len(transport) == 2
