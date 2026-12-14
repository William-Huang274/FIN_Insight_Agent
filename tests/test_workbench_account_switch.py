"""Explicit reauthentication uses the provider and a fixed in-app destination."""
from types import SimpleNamespace

import pytest

pytest.importorskip('authlib')
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from apps.workbench.backend import oidc_login


@pytest.mark.parametrize('switch', [False, True])
def test_switch_uses_new_login_and_only_returns_own_label(monkeypatch, switch):
    origin = 'https://localhost:4400'
    issuer = 'https://localhost:4500/realms/local'
    for key in ('FINSIGHT_OIDC_REGISTRATION_ENDPOINT', 'FINSIGHT_OIDC_ACCOUNT_URL',
                'FINSIGHT_LOCAL_BROWSER_LOGIN_DB', 'FINSIGHT_LOCAL_STATE_ROOT'):
        monkeypatch.delenv(key, raising=False)
    for key, value in dict(FINSIGHT_PUBLIC_ORIGIN=origin, FINSIGHT_SESSION_SECRET='s'*40,
                           FINSIGHT_AUTH_MODE='oidc_product', FINSIGHT_OIDC_CLIENT_ID='test').items():
        monkeypatch.setenv(key, value)
    options = []

    async def redirect(request, callback, **kwargs):
        assert callback == origin+'/auth/callback'
        options.append(kwargs)
        return RedirectResponse(issuer)

    async def exchange(request):
        return dict(access_token='fixture', expires_in=260,
                    userinfo=dict(name='Example', preferred_username='example-user'))

    provider = SimpleNamespace(authorize_redirect=redirect, authorize_access_token=exchange)
    monkeypatch.setattr(OAuth, 'register', lambda *a, **kw: provider)
    backend = SimpleNamespace(settings=SimpleNamespace(issuer=issuer), verify=lambda token: 'oidc:example')
    app = FastAPI()

    @app.middleware('http')
    async def identity(request, next_):
        who = request.session.get('verified_owner')
        request.scope['user'] = SimpleNamespace(is_authenticated=bool(who), display_name=who)
        return await next_(request)

    oidc_login.install_browser_login(app, backend)
    oidc_login.install_identity_status(app)
    with TestClient(app, base_url=origin, follow_redirects=False) as client:
        assert client.get('/auth/status').json()['login_name'] is None
        res = client.get('/auth/login', params={'switch': switch, 'return_to': 'https://invalid.example/'})
        assert res.headers['location'] == issuer
        assert options == ([dict(prompt='login')] if switch else [{}])
        result = client.get('/auth/callback')
        assert result.headers['location'] == ('/workspace/session?view=all' if switch else '/workspace')
        status = client.get('/auth/status')
        assert status.headers['cache-control'] == 'no-store'
        assert status.json()['login_name'] == 'example-user'
        assert status.json()['owner'] == 'oidc:example' and status.json()['account_switch']
        client.post('/auth/logout', headers={'origin': origin, 'x-workbench-request': '1'}).raise_for_status()
        assert client.get('/auth/status').json()['login_name'] is None
