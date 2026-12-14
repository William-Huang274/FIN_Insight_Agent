"""Authlib OIDC authorization-code/PKCE login; no tokens exposed to JavaScript.

The signed HttpOnly session holds an opaque verified owner and an optional
display name. Access lasts at most five minutes. Opt-in loopback deployments
can renew through the issuer using encrypted server-side refresh records.
Authlib owns OAuth state, nonce and code exchange.
"""
import asyncio
from contextlib import closing
from hashlib import sha256
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.datastructures import Headers
from starlette.concurrency import run_in_threadpool


ACCESS_SECONDS = 300
LOCAL_LOGIN_SECONDS = 90 * 24 * 60 * 60
LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '::1'}
logger = logging.getLogger(__name__)


class RenewalUnavailable(Exception):
    """No authority for this request. The issuer has not revoked the login."""


def _login_retry(*, expired):
    message = '这次登录请求已失效，请重新开始。' if expired else '这次登录没能完成，请重新开始。'
    return HTMLResponse(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>FinSight 登录</title>'
        f'<main><h1>登录未完成</h1><p>{message}</p><p><a href="/auth/login">重新登录</a>'
        '</p><p><a href="/workspace">返回工作台</a></p></main></html>',
        status_code=401, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


def _access_lifetime(token):
    return min(ACCESS_SECONDS, max(0, int(token.get('expires_in', 0))))


class LocalBrowserLogins:
    """Durable local OAuth sessions. The browser receives only an opaque handle."""

    def __init__(self, path, secret, backend, provider):
        from base64 import urlsafe_b64encode
        from cryptography.fernet import Fernet
        self.path = Path(path)
        self.cipher = Fernet(urlsafe_b64encode(sha256(
            b'finsight.local_browser_refresh.v1\0' + secret.encode()).digest()))
        self.backend = backend
        self.provider = provider
        # The loopback Workbench runs one Uvicorn process. Serialize renewal
        # so parallel browser requests cannot consume the same rotated token.
        self.refresh_lock = asyncio.Lock()
        self.retry_after = {}
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS local_browser_login (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, refresh BLOB NOT NULL,
                access_until REAL NOT NULL, valid_until REAL NOT NULL)''')

    @staticmethod
    def _id(handle):
        return sha256(handle.encode()).hexdigest()

    def create(self, owner, refresh, access_until):
        handle = secrets.token_urlsafe(32)
        now = time.time()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM local_browser_login WHERE valid_until <= ?', (now,))
            db.execute('INSERT INTO local_browser_login VALUES (?, ?, ?, ?, ?)',
                (self._id(handle), owner, self.cipher.encrypt(refresh.encode()), access_until,
                 now + LOCAL_LOGIN_SECONDS))
        return handle

    def get(self, handle):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute('SELECT owner, refresh, access_until, valid_until '
                'FROM local_browser_login WHERE id = ?', (self._id(handle),)).fetchone()

    def invalidate(self, handle):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM local_browser_login WHERE id = ?', (self._id(handle),))

    def replace(self, handle, refresh, access_until):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute('UPDATE local_browser_login SET refresh = ?, access_until = ? '
                'WHERE id = ? AND valid_until > ?',
                (self.cipher.encrypt(refresh.encode()), access_until, self._id(handle),
                 time.time())).rowcount == 1

    async def renew(self, session):
        from authlib.integrations.base_client.errors import OAuthError
        from authlib.oauth2 import OAuth2Error
        from cryptography.fernet import InvalidToken
        from httpx import HTTPError
        from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError
        from starlette.authentication import AuthenticationError
        handle = session.get('local_login')
        session.pop('verified_owner', None)
        session.pop('identity_expires', None)
        if not isinstance(handle, str) or len(handle) != 43:
            return
        row = await run_in_threadpool(self.get, handle)
        if row is not None and row[2] > time.time() and row[3] > time.time():
            session.update(verified_owner=row[0], identity_expires=min(row[2], row[3]))
            return
        async with self.refresh_lock:
            row = await run_in_threadpool(self.get, handle)
            now = time.time()
            if row is None or row[3] <= now:
                session.clear()
                return
            owner, encrypted, access_until, deadline = row
            if access_until <= now:
                key = self._id(handle)
                if self.retry_after.get(key, 0) > time.monotonic():
                    raise RenewalUnavailable
                try:
                    refresh = self.cipher.decrypt(encrypted).decode()
                    try:
                        token = await self.provider.fetch_access_token(grant_type='refresh_token',
                                                                        refresh_token=refresh)
                        ttl = _access_lifetime(token)
                        if not ttl or not token.get('access_token'):
                            raise RenewalUnavailable
                    except (OAuthError, OAuth2Error) as error:
                        if error.error in {'invalid_grant', 'invalid_token'}:
                            raise AuthenticationError('login_expired') from None
                        raise RenewalUnavailable from None
                    except (ValueError, TypeError, KeyError, AttributeError):
                        # A gateway can return HTML, an incomplete response or invalid JSON.
                        raise RenewalUnavailable from None
                    access_until = min(time.time() + ttl, deadline)
                    current = await run_in_threadpool(self.backend.verify, token['access_token'])
                    if current != owner:
                        raise AuthenticationError('invalid_renewed_identity')
                    if not await run_in_threadpool(self.replace, handle, token.get('refresh_token') or refresh,
                                                   access_until):
                        session.clear()
                        return
                    self.retry_after.pop(key, None)
                except (HTTPError, PyJWKClientConnectionError, RenewalUnavailable, TimeoutError) as error:
                    # Coalesce concurrent tabs during an outage. Do not log identifiers or tokens.
                    now_mono = time.monotonic()
                    self.retry_after = {k: t for k, t in self.retry_after.items() if t > now_mono}
                    if len(self.retry_after) >= 256:
                        self.retry_after.pop(next(iter(self.retry_after)))
                    self.retry_after[key] = now_mono + 3
                    logger.warning('Browser login renewal temporarily unavailable (%s)', type(error).__name__)
                    raise RenewalUnavailable from None
                except (InvalidToken, InvalidTokenError, AuthenticationError, ValueError, KeyError):
                    logger.info('Browser login renewal denied')
                    await run_in_threadpool(self.invalidate, handle)
                    session.clear()
                    return
            session.update(verified_owner=owner, identity_expires=min(access_until, deadline))


class BrowserRequestIdentity:
    def __init__(self, app, logins):
        self.app = app
        self.logins = logins

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        api = scope['path'].startswith('/api/v1/')
        headers = Headers(scope=scope)
        if (api or scope['path'] == '/auth/status') and 'authorization' not in headers:
            # Starlette signs changes to its original Session on response start.
            # Never let a delayed poll/API response rewrite or clear a newer login.
            # Keep only request-local verified claims. The durable row is authoritative.
            session = dict(scope.get('session', {}))
            scope = dict(scope, session=session)
            if 'local_login' in session:
                if self.logins is None:
                    session.clear()
                else:
                    try:
                        await self.logins.renew(session)
                    except (RenewalUnavailable, sqlite3.OperationalError):
                        return await JSONResponse({'detail': '登录服务暂不可用，请稍后重新核对。'},
                            status_code=503, headers={'Cache-Control': 'no-store', 'Retry-After': '3',
                                                      'X-Workbench-Identity': 'unavailable'})(scope, receive, send)
            expected = headers.get('x-workbench-expected-owner')
            # This optional client hint can only deny a request. Authentication
            # still verifies the signed session, expiry and all resource permissions.
            if api and expected is not None and expected != session.get('verified_owner'):
                return await JSONResponse({'detail': '当前登录已变化，请重新核对账户。'},
                    status_code=401, headers={'Cache-Control': 'no-store',
                                              'X-Workbench-Identity': 'changed'})(scope, receive, send)
        await self.app(scope, receive, send)


def install_browser_login(app, backend):
    from authlib.integrations.starlette_client import OAuth
    from starlette.middleware.sessions import SessionMiddleware
    origin = os.environ['FINSIGHT_PUBLIC_ORIGIN'].rstrip('/')
    parts = urlsplit(origin)
    if parts.scheme != 'https' or not parts.hostname or parts.path or parts.query or parts.fragment or parts.username:
        raise ValueError('oidc_browser_requires_https_public_origin')
    secret = os.environ['FINSIGHT_SESSION_SECRET']
    if len(secret) < 32:
        raise ValueError('oidc_session_secret_too_short')
    registration = _provider_page('FINSIGHT_OIDC_REGISTRATION_ENDPOINT', backend.settings.issuer)
    app.state.finsight_registration = bool(registration)
    app.state.finsight_account_url = _provider_page('FINSIGHT_OIDC_ACCOUNT_URL', backend.settings.issuer)
    oauth = OAuth()
    provider = oauth.register(name='identity', client_id=os.environ['FINSIGHT_OIDC_CLIENT_ID'],
        client_secret=os.environ.get('FINSIGHT_OIDC_CLIENT_SECRET'),
        server_metadata_url=backend.settings.issuer.rstrip('/')+'/.well-known/openid-configuration',
        client_kwargs={'scope': 'openid profile', 'code_challenge_method': 'S256'})
    logins = None
    path = os.environ.get('FINSIGHT_LOCAL_BROWSER_LOGIN_DB')
    state_root = os.environ.get('FINSIGHT_LOCAL_STATE_ROOT')
    if not path and state_root:
        private = Path(state_root) / 'identity'
        if (private / 'remember-browser-logins').is_file():
            path = private / 'browser-logins.sqlite3'
    if path:
        if parts.hostname not in LOOPBACK_HOSTS or urlsplit(backend.settings.issuer).hostname not in LOOPBACK_HOSTS:
            raise ValueError('persistent_browser_login_requires_loopback_origins')
        if not Path(path).is_absolute():
            raise ValueError('persistent_browser_login_db_requires_absolute_path')
        logins = LocalBrowserLogins(path, secret, backend, provider)
    app.add_middleware(BrowserRequestIdentity, logins=logins)
    app.add_middleware(SessionMiddleware, secret_key=secret, session_cookie='finsight_session',
        same_site='lax', https_only=True, max_age=LOCAL_LOGIN_SECONDS if logins else ACCESS_SECONDS)

    async def clear_login(request):
        if logins and isinstance(handle := request.session.get('local_login'), str):
            await run_in_threadpool(logins.invalidate, handle)
        request.session.clear()

    @app.get('/auth/login')
    async def login(request: Request, switch: bool = False):
        await clear_login(request)
        if logins:
            request.session['oidc_flow_until'] = time.time() + ACCESS_SECONDS
        if switch:
            # A workspace logout alone leaves the provider's single sign-on session active.
            request.session['switch_account'] = True
            return await provider.authorize_redirect(request, origin+'/auth/callback', prompt='login')
        return await provider.authorize_redirect(request, origin+'/auth/callback')

    @app.get('/auth/register')
    async def register(request: Request):
        if not registration:
            raise HTTPException(404, '此部署由身份管理员创建账户')
        await clear_login(request)
        if logins:
            request.session['oidc_flow_until'] = time.time() + ACCESS_SECONDS
        response = await provider.authorize_redirect(request, origin+'/auth/callback')
        # Authlib retains the same state, nonce and PKCE verifier for callback.
        query = urlsplit(response.headers['location']).query
        return RedirectResponse(registration + '?' + query)

    @app.get('/auth/callback')
    async def callback(request: Request):
        if logins and request.session.get('oidc_flow_until', 0) <= time.time():
            user = request.scope.get('user')
            if user and user.is_authenticated:
                # Opening an old callback cannot replace the signed-in identity.
                return RedirectResponse('/workspace', status_code=303)
            logger.info('OIDC callback missing a current login flow')
            return _login_retry(expired=True)
        stage = 'exchange'
        try:
            token = await provider.authorize_access_token(request)
            stage = 'verify_identity'
            owner = await run_in_threadpool(backend.verify, token['access_token'])
            ttl = _access_lifetime(token)
            if ttl <= 0:
                raise ValueError('expired_identity')
            switched = request.session.get('switch_account') is True
            request.session.clear()
            access_until = time.time() + ttl
            request.session.update(verified_owner=owner, identity_expires=access_until)
            refresh = token.get('refresh_token')
            if logins and isinstance(refresh, str) and refresh:
                stage = 'save_login'
                request.session['local_login'] = await run_in_threadpool(logins.create, owner, refresh, access_until)
            profile = token.get('userinfo') or {}
            username = profile.get('preferred_username')
            if isinstance(username, str) and username.strip():
                request.session['login_name'] = username.strip()[:120]
            name = profile.get('name')
            if isinstance(name, str) and name.strip():
                request.session['display_name'] = name.strip()[:120]
        except Exception as error:
            # Exception messages can include parts of the OAuth exchange.
            logger.warning('OIDC callback failed stage=%s error_type=%s', stage, type(error).__name__)
            request.session.clear()
            return _login_retry(expired=False)
        return RedirectResponse('/workspace/session?view=all' if switched else '/workspace', status_code=303)

    @app.post('/auth/logout')
    async def logout(request: Request):
        if request.headers.get('x-workbench-request') != '1' or request.headers.get('origin') != origin:
            raise HTTPException(403, '拒绝跨站点退出请求')
        expected = request.headers.get('x-workbench-expected-owner')
        if expected is not None and expected != request.session.get('verified_owner'):
            raise HTTPException(409, '账户已变化，请重新核对后退出。')
        await clear_login(request)
        return {'signed_out': True}


def _provider_page(variable, issuer):
    value = os.environ.get(variable, '')
    if not value:
        return None
    page, trusted = urlsplit(value), urlsplit(issuer)
    if (page.scheme != 'https' or page.netloc != trusted.netloc
            or page.username or page.password or page.query or page.fragment
            or '%' in page.path or '\\' in page.path or any(p in ('.', '..') for p in page.path.split('/'))
            or not page.path.startswith(trusted.path.rstrip('/') + '/')):
        raise ValueError('oidc_account_page_must_belong_to_issuer')
    return value


def install_identity_status(app):
    @app.get('/auth/status')
    async def status(request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        mode = os.environ.get('FINSIGHT_AUTH_MODE', 'local')
        user = request.scope.get('user')
        signed_in = bool(user and user.is_authenticated)
        return {'mode': mode, 'authenticated': mode == 'local' or signed_in,
            'browser_login': mode == 'oidc_product' and bool(os.environ.get('FINSIGHT_OIDC_CLIENT_ID')),
            'owner': user.display_name if signed_in else None,
            'display_name': request.scope.get('session', {}).get('display_name') if signed_in else None,
            'login_name': request.scope.get('session', {}).get('login_name') if signed_in else None,
            'account_switch': mode == 'oidc_product' and bool(os.environ.get('FINSIGHT_OIDC_CLIENT_ID')),
            'registration': bool(mode == 'oidc_product' and getattr(app.state, 'finsight_registration', False)),
            'account_url': getattr(app.state, 'finsight_account_url', None) if signed_in else None}
