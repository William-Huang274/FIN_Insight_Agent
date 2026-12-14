"""Real signed browser middleware with an isolated issuer and disposable login rows."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip('authlib')
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.middleware.authentication import AuthenticationMiddleware

from apps.workbench.backend import oidc_login
from apps.workbench.backend.authentication import OIDCBackend, ProductIdentityBoundary

ORIGIN = 'https://localhost:4400'


@pytest.fixture
def web(monkeypatch, tmp_path):
    for key, value in dict(FINSIGHT_PUBLIC_ORIGIN=ORIGIN, FINSIGHT_SESSION_SECRET='s'*40,
                           FINSIGHT_AUTH_MODE='oidc_product', FINSIGHT_OIDC_CLIENT_ID='test',
                           FINSIGHT_LOCAL_BROWSER_LOGIN_DB=str(tmp_path/'logins.sqlite')).items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('FINSIGHT_OIDC_REGISTRATION_ENDPOINT', raising=False)
    monkeypatch.delenv('FINSIGHT_OIDC_ACCOUNT_URL', raising=False)
    state = SimpleNamespace(who='a', renewals=0, failure=None, writes=0, entered=Event(), release=Event())
    clock = oidc_login.time.time()
    state.now = clock
    monkeypatch.setattr(oidc_login, 'time', SimpleNamespace(time=lambda: state.now, monotonic=lambda: state.now))

    async def redirect(request, callback, **kwargs):
        return RedirectResponse('/issuer')

    async def exchange(request):
        return dict(access_token=state.who, expires_in=300, refresh_token=state.who)

    async def renew(**params):
        state.renewals += 1
        await asyncio.sleep(.025)
        if state.failure:
            raise state.failure
        return dict(access_token=params['refresh_token'], expires_in=300)

    provider = SimpleNamespace(authorize_redirect=redirect, authorize_access_token=exchange, fetch_access_token=renew)
    monkeypatch.setattr(OAuth, 'register', lambda *a, **kw: provider)
    backend = object.__new__(OIDCBackend)
    state.backend = backend
    backend.settings = SimpleNamespace(issuer='https://localhost:4500/realms/test')
    backend.verify = lambda token: 'oidc:'+token
    app = FastAPI()
    app.add_middleware(ProductIdentityBoundary)
    app.add_middleware(AuthenticationMiddleware, backend=backend)
    oidc_login.install_browser_login(app, backend)
    oidc_login.install_identity_status(app)

    @app.post('/api/v1/write')
    async def write(request: Request):
        state.writes += 1
        return request.user.display_name

    @app.get('/api/v1/slow')
    def slow():
        state.entered.set()
        assert state.release.wait(5)
        return {}

    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        def login():
            client.get('/auth/login')
            assert client.get('/auth/callback').status_code == 303
        state.login = login
        login()
        yield client, state


@pytest.mark.parametrize('failure', [httpx.ReadTimeout('fixture'), OAuthError(error='temporarily_unavailable'),
                                     ValueError('invalid gateway body')])
def test_transient_issuer_failure_denies_work_without_losing_login(web, failure):
    client, state = web
    state.now += 302
    state.failure = failure
    status = client.get('/auth/status')
    assert status.status_code == 503
    assert status.headers['cache-control'] == 'no-store'
    assert status.headers['x-workbench-identity'] == 'unavailable'
    assert 'set-cookie' not in status.headers
    assert client.post('/api/v1/write').status_code == 503
    assert state.writes == 0 and state.renewals == 1
    state.failure = None
    state.now += 4
    assert client.get('/auth/status').json()['owner'] == 'oidc:a'
    assert state.writes == 0 and state.renewals == 2


def test_parallel_tabs_renew_once_without_cookie_writes(web):
    client, state = web
    state.now += 302
    with ThreadPoolExecutor(6) as pool:
        responses = list(pool.map(lambda _: client.get('/auth/status'), range(6)))
    assert state.renewals == 1
    assert all(r.json()['owner'] == 'oidc:a' and 'set-cookie' not in r.headers for r in responses)


@pytest.mark.parametrize('logout', [True, False])
def test_late_read_cannot_roll_back_logout_or_account_switch(web, logout):
    client, state = web
    with ThreadPoolExecutor(1) as pool:
        late = pool.submit(client.get, '/api/v1/slow')
        try:
            assert state.entered.wait(3)
            if logout:
                client.post('/auth/logout', headers={'origin': ORIGIN, 'x-workbench-request': '1'}).raise_for_status()
            else:
                state.who = 'b'
                state.login()
        finally:
            state.release.set()
        response = late.result()
    assert client.get('/auth/status').json()['owner'] == (None if logout else 'oidc:b')
    assert 'set-cookie' not in response.headers
    assert client.post('/api/v1/write', headers={'x-workbench-expected-owner':'oidc:a'}).status_code == 401
    assert state.writes == 0
    if not logout:
        assert client.post('/auth/logout', headers={'origin': ORIGIN, 'x-workbench-request': '1',
                           'x-workbench-expected-owner':'oidc:a'}).status_code == 409
        assert client.post('/api/v1/write', headers={'x-workbench-expected-owner':'oidc:b'}).json() == 'oidc:b'


@pytest.mark.parametrize('denial', ['invalid_grant', 'invalid_token', 'deadline', 'mismatch'])
def test_revocation_expiry_and_subject_mismatch_fail_closed(web, denial):
    client, state = web
    state.now += 302
    if denial == 'deadline':
        state.now += oidc_login.LOCAL_LOGIN_SECONDS
    elif denial == 'mismatch':
        # Change only the verifier result for the renewed fixture.
        state.failure = None
        state.backend.verify = lambda token: 'oidc:someone-else'
    else:
        state.failure = OAuthError(error=denial)
    assert client.get('/auth/status').json()['authenticated'] is False
    state.failure = None
    assert client.post('/api/v1/write').status_code == 401
    assert state.writes == 0
    assert state.renewals == (0 if denial == 'deadline' else 1)
