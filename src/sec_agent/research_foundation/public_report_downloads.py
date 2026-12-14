"""Bounded background transfers for public report packages with publisher digests or version validators.

Only the trusted directory adapter supplies the URL and identity. The cache is
not a document access API. Callers must still resolve and authorize the record.
"""
import asyncio
import sqlite3
from urllib.parse import urlsplit
from contextlib import closing
from contextvars import ContextVar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shutil
from threading import Lock
import time

from filelock import FileLock, Timeout
import httpx


# Only the running agent opts in. Direct clients and detached workers keep
# their original polling contract. This carries no authority or file data.
agent_transfer = ContextVar("agent_transfer", default=False)


def public_report_url(url):
    return bool(url in {"https://filings.xbrl.org/api/filings", "https://api.data.fca.org.uk/search"}
                or _FCA.fullmatch(url) or _JP.fullmatch(url))


MAX_PACKAGE = 72_000_000
_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix='public-package')
_ACTIVE = {}
_GUARD = Lock()
_RANGE = re.compile(r'bytes (\d+)-(\d+)/(\d+)')


def _digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _save(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value), encoding='utf-8')
    os.replace(tmp, path)


def _load(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _offset(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _stream(client, url, part, state, attempt, deadline, revision):
    offset = _offset(part)
    headers = {'Accept-Encoding':'identity'}
    if offset:
        headers['Range'] = f'bytes={offset}-'
        if state.get('validator') and not revision:
            headers['If-Range'] = state['validator']
    if revision and revision[0].startswith('"'):
        headers['If-Match'] = revision[0]
    started = time.monotonic()
    attempt.update(requested_offset=offset, started_at=_stamp())
    with client.stream('GET', url, headers=headers) as response:
        h = response.headers
        code = response.status_code
        attempt.update(http_status=code, headers_seconds=round(time.monotonic()-started,3))
        if code == 412 and revision:
            return 'revision_changed'
        if code == 416 and offset:
            part.unlink(missing_ok=True)
            state.clear()
            return 'range_reset'
        if code not in (200,206):
            return 'transient' if code in (408,500,502,503,504) else 'http_error'
        if h.get('content-encoding','identity').lower() != 'identity':
            return 'unexpected_encoding'
        length = int(h['content-length']) if 'content-length' in h else None
        etag = h.get('etag','')
        validator = etag if etag.startswith('"') else h.get('last-modified')
        if revision and etag!=revision[0]:
            return 'revision_changed'
        if code == 206:
            match = _RANGE.fullmatch(h.get('content-range',''))
            if not match or not offset:
                return 'invalid_range'
            first, last, total = map(int, match.groups())
            if (first != offset or not first <= last < total or
                    length is not None and length != last-first+1):
                return 'invalid_range'
            if (state.get('total') not in (None,total) or
                    validator and state.get('validator') not in (None,validator)):
                part.unlink(missing_ok=True)
                state.clear()
                return 'range_reset'
            attempt['resumed_at'] = offset
        else:
            if offset:
                attempt['range_ignored_restart'] = True
            offset, total = 0, length
        if total is not None and not 0 < total <= MAX_PACKAGE:
            return 'size_limit'
        if revision and (etag,total) != revision:
            return 'revision_changed'
        state.update(total=total, validator=validator)
        attempt.update(total_bytes=total, received_bytes=0)
        with part.open('ab' if offset else 'wb') as dst:
            for chunk in response.iter_raw():
                if time.monotonic() >= deadline:
                    return 'transfer_deadline'
                if not chunk:
                    continue
                attempt.setdefault('first_byte_seconds',round(time.monotonic()-started,3))
                if dst.tell()+len(chunk) > (total or MAX_PACKAGE):
                    return 'size_limit'
                dst.write(chunk)
                attempt['received_bytes'] += len(chunk)
            dst.flush()
            os.fsync(dst.fileno())
    size = _offset(part)
    return 'complete' if size and (total is None or total==size) else 'incomplete'


def _performance(root,url,route,attempt=None):
    """Short, anonymous per-origin history. Never log URLs, queries or proxy details."""
    if route=="test":
        return False
    host=urlsplit(url).hostname
    try:
        with closing(sqlite3.connect(root/"performance.sqlite3",timeout=.12)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS samples(host TEXT,route TEXT,at INTEGER,outcome TEXT,status INTEGER,first REAL,seconds REAL,received INTEGER)")
            db.execute("CREATE INDEX IF NOT EXISTS route_time ON samples(host,route,at)")
            now=int(time.time())
            if attempt is not None:
                db.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?)",
                           (host,route,now,attempt["outcome"],attempt.get("http_status"),
                            attempt.get("first_byte_seconds"),attempt["seconds"],attempt.get("received_bytes",0)))
                db.execute("DELETE FROM samples WHERE at<? OR rowid IN (SELECT rowid FROM samples ORDER BY rowid DESC LIMIT -1 OFFSET 4096)",(now-7*86400,))
                return False
            recent=db.execute("SELECT outcome FROM samples WHERE host=? AND route=? AND at>=? ORDER BY rowid DESC LIMIT 2",
                              (host,route,now-600)).fetchall()
            return len(recent)>=2 and all(r[0] in ('transient','incomplete') for r in recent)
    except (OSError,sqlite3.Error):
        return False


TECHNICAL_HOSTS={'arxiv.org','www.accessdata.fda.gov','cdn.clinicaltrials.gov',
                 'nvlpubs.nist.gov','journals.plos.org'}


def report_proxy(url):
    """Use only operator egress for the allowlisted public filings host."""
    from .public_network import _validated_proxy, proxy_url
    explicit = _validated_proxy(os.getenv('FIN_REPORT_FALLBACK_PROXY','').strip())
    if explicit:
        return explicit
    if public_report_url(url) or (urlsplit(url).netloc == 'filings.xbrl.org' and url.startswith('https://')):
        return proxy_url()
    return None


# A continuation is a bounded status check, not a foreground file transfer.
POLL_SECONDS = 12
PENDING_NOTICE = ('原件在后台下载。先并行处理其余公司、文件或计算，保留已有结果。'
                  '有其他任务时不要连续轮询。处理完后原样调用 next_request，'
                  '只剩此项可继续等，不能用目录代替正文。')


def _routes(root,url,transport):
    if transport is not None:
        return [('test',{'transport':transport})]
    # Only an explicitly configured alternative can receive the same public URL.
    # Keep operator-pinned routes fixed. No switches on authorization or rate limits.
    if urlsplit(url).hostname in TECHNICAL_HOSTS:
        from .public_network import http_options
        options=http_options()
        if options:
            return [('configured_proxy',options)]
    default=[('default_network',{})]
    proxy=report_proxy(url)
    if not proxy:
        return default
    alternative=[('operator_fallback',{'proxy':proxy,'trust_env':False})]
    if _performance(root,url,'default_network') and not _performance(root,url,'operator_fallback'):
        return alternative+default
    return default+alternative


def _transfer(root, url, digest, transport, revision):
    root.mkdir(parents=True, exist_ok=True)
    original, part, meta = [root/(digest+s) for s in ('.blob','.part','.json')]
    # A second service process may already own this transfer. It will publish atomically.
    with FileLock(str(root/(digest+'.lock')), timeout=0):
        prior = _load(meta)
        expected = prior.get('sha256') if revision else digest
        if original.is_file():
            if (expected and _offset(original) <= MAX_PACKAGE and _digest(original)==expected
                    and (not revision or (_offset(original)==revision[1] and prior.get('source_url')==url))):
                return dict(status='verified', cache_hit=True, bytes=_offset(original),
                            captured_at=prior.get('captured_at'),sha256=expected)
            original.unlink()
        if _offset(part)>MAX_PACKAGE:
            part.unlink()
        if shutil.disk_usage(root).free < 512_000_000+MAX_PACKAGE:
            return dict(status='insufficient_space')
        # Do not evict a verified original behind an existing citation.
        used = sum(_offset(p) for p in root.iterdir() if p.suffix in ('.part','.blob'))
        if used-_offset(part)+MAX_PACKAGE > 512_000_000:
            return dict(status='cache_capacity')
        state = prior.get('state',{}) if prior.get('source_url')==url else {}
        attempts = []
        deadline = time.monotonic()+1200
        routes=_routes(root,url,transport)
        route_index=0
        for index in range(4):
            if revision and _offset(part)>=revision[1]:
                part.unlink()
            if not revision and _offset(part) and _digest(part)==digest:
                break
            if time.monotonic() >= deadline:
                return dict(status='transfer_deadline', bytes=_offset(part), attempts=attempts)
            if index:
                time.sleep(min(index,2))
            started = time.monotonic()
            route,options=routes[route_index]
            attempt = {'route':route}
            attempts.append(attempt)
            try:
                if transport is None and urlsplit(url).hostname in TECHNICAL_HOSTS:
                    from .external_sources import PublicURLGuard
                    PublicURLGuard().validate(url)
                with httpx.Client(timeout=httpx.Timeout(40., connect=30.),**options,
                                  headers={'User-Agent':'FinSight Research / public source client'},
                                  follow_redirects=False) as client:
                    status = _stream(client,url,part,state,attempt,deadline,revision)
            except httpx.TransportError as exc:
                status = 'transient'
                attempt['error_type'] = type(exc).__name__
            attempt.update(seconds=round(time.monotonic()-started,3),outcome=status)
            _performance(root,url,route,attempt)
            _save(meta, dict(source_url=url, state=state, attempts=attempts, bytes=_offset(part)))
            if status=='complete':
                break
            if status in ('transient','incomplete') and len(routes)>1:
                route_index=1-route_index
            if status not in ('incomplete','transient','range_reset') or index==3:
                return dict(status=status, bytes=_offset(part), attempts=attempts)
        actual = _digest(part) if part.exists() else None
        # ETags, even those formatted as hashes, are opaque representation validators.
        # Only the directory's separate byte digest is authoritative for the package.
        if not actual or (not revision and actual!=digest):
            part.unlink(missing_ok=True)
            return dict(status='package_hash_conflict', attempts=attempts)
        os.replace(part,original)
        record = dict(status='verified', cache_hit=False, captured_at=_stamp(),
                      sha256=actual,bytes=_offset(original),attempts=attempts)
        _save(meta, dict(record,source_url=url))
        return record


def _worker(root,url,digest,transport,revision):
    try:
        return _transfer(root,url,digest,transport,revision)
    except Timeout:
        return dict(status='other_worker')
    except (OSError,ValueError,httpx.HTTPError) as exc:
        return dict(status='transfer_failed',error_type=type(exc).__name__)


def _release(key,future):
    with _GUARD:
        if _ACTIVE.get(key) is future:
            del _ACTIVE[key]


def _submit(root,url,digest,transport,revision):
    key = (root,digest)
    with _GUARD:
        if key in _ACTIVE:
            return _ACTIVE[key]
        if len(_ACTIVE)>=12:
            return None
        future = _POOL.submit(_worker,root,url,digest,transport,revision)
        _ACTIVE[key] = future
    future.add_done_callback(lambda f:_release(key,f))
    return future


async def acquire(root, url, digest, *, wait_seconds, transport=None):
    """Cancellation detaches a waiter only. A subsequent authorized request can resume."""
    if (not re.fullmatch(r'[0-9a-f]{64}',digest) or not re.fullmatch(
            r'https://filings\.xbrl\.org/[A-Z0-9]{20}/\d{4}-\d{2}-\d{2}/ESEF/[A-Z]{2}/\d+/[A-Za-z0-9_.-]+\.(?i:xbri|zip)',url)):
        raise ValueError('Unverified public report identity')
    # A warm cache still has to hash a large file. Do not force an extra model
    # turn simply because a local integrity check takes longer than a cold poll.
    if (Path(root)/(digest+'.blob')).is_file():
        wait_seconds=max(wait_seconds,3)
    return await _wait(root,url,digest,wait_seconds,transport)


async def _continue_active(future, admitted, *, seconds=90):
    """Suspend the live tool, never start a new run, request or transfer."""
    receipt=asyncio.wrap_future(future)
    deadline=time.monotonic()+seconds
    while (left:=deadline-time.monotonic())>0:
        if not await admitted():
            break
        ready,_=await asyncio.wait([receipt],timeout=min(left,POLL_SECONDS))
        if ready:
            if await admitted() and receipt.result()["status"]!="other_worker":
                return dict(receipt.result(),resumed_by="authorized_run")
            break


async def _wait(root,url,digest,wait_seconds,transport=None,revision=None):
    root = Path(root)
    deadline = time.monotonic()+wait_seconds
    while True:
        future = _submit(root,url,digest,transport,revision)
        if future is None:
            return dict(status='queue_full')
        done,_ = await asyncio.wait([asyncio.wrap_future(future)],timeout=max(0,deadline-time.monotonic()))
        if done and future.result()['status']!='other_worker':
            if callable(watch:=agent_transfer.get()):
                watch(digest,None)
            return future.result()
        if time.monotonic()>=deadline:
            if not done and agent_transfer.get() and wait_seconds < POLL_SECONDS:
                # Subscribe to the existing transfer, without re-requesting the
                # directory, starting another download or dispatching a model.
                ready,_ = await asyncio.wait([asyncio.wrap_future(future)],
                                            timeout=POLL_SECONDS-wait_seconds)
                if ready and future.result()['status']!='other_worker':
                    if callable(watch:=agent_transfer.get()):
                        watch(digest,None)
                    return dict(future.result(), resumed_by='running_tool')
            if not future.done() and callable(watch:=agent_transfer.get()):
                watch(digest,future)
                if callable(admitted:=getattr(watch,"admitted",None)):
                    if resumed:=await _continue_active(future,admitted):
                        watch(digest,None)
                        return resumed
                return dict(status='download_pending',bytes=_offset(root/(digest+'.part')),background=True,
                            progress_id=digest[:16],next_check_seconds=POLL_SECONDS)
            return dict(status='download_pending', bytes=_offset(root/(digest+'.part')), background=True,
                        next_check_seconds=POLL_SECONDS)
        await asyncio.sleep(min(1,deadline-time.monotonic()))


REGULATOR_SOURCES = {'fca_nsm_annual_reports','edinet_public_annual_reports','edinet_public_half_year_reports'}
_FCA = re.compile(r'https://data\.fca\.org\.uk/artefacts/NSM/(Portal|DirectUpload)/NI-\d{9}/[A-Za-z0-9_.-]+\.zip')
_JP = re.compile(r'https://disclosure2dl\.edinet-fsa\.go\.jp/searchdocument/pdf/S[A-Z0-9]{7}\.pdf')


class TransferStop(Exception):
    """Control result, never a citable item."""


class RegulatorFiles:
    """Pin a directory only for a pending operation in this grant, then recheck it."""

    def __init__(self,session,request,cutoff,transport=None):
        self.session, self.request, self.transport = session,request,transport
        self.key = ('report',tuple(sorted(request.items())),cutoff)
        self.state = session.pending_reports.pop(self.key,{})
        if self.state.get('until',0)<=time.monotonic():
            self.state={}
        self.continuation = bool(self.state)
        self.state.setdefault('until',time.monotonic()+1200)

    async def directory(self, resolve, *args, **kwargs):
        if 'directory' not in self.state:
            self.state.update(directory=await resolve(*args,**kwargs), until=time.monotonic()+1200,
                              receipts=list(self.session.receipts))
        else:
            self.session.receipts.extend(dict(r,reused_directory=True) for r in self.state['receipts'])
        return self.state['directory']

    async def fetch(self,url,identity):
        japan=self.request['source'].startswith('edinet_')
        technical=self.request['source']=='technical_pdf'
        if technical:
            if urlsplit(url).netloc not in TECHNICAL_HOSTS or not url.startswith('https://'):
                raise ValueError('Unrecognized public technical host')
        elif not (_JP if japan else _FCA).fullmatch(url):
            raise ValueError('Invalid regulator attachment URL')
        maximum=24_000_000 if japan or technical else MAX_PACKAGE
        # Neither directory promises a file digest. Pin the exact revision returned
        # by the original host. A weak validator is unsuitable for appending bytes.
        if url not in self.state:
            try:
                r=await self.session.client.head(url,headers={'Accept-Encoding':'identity'})
                if r.status_code in (408,500,502,503,504) and public_report_url(url):
                    return await self.session.fetch(url,max_bytes=maximum)
            except httpx.TransportError:
                # A metadata outage must not disable the previous bounded GET.
                return await self.session.fetch(url,max_bytes=maximum)
            # Some publisher CDNs return 404 for metadata while serving the PDF.
            # Probe one byte only on method/locator failures. Do not retry denials.
            ranged=False
            if r.status_code in (404,405,501):
                async with self.session.client.stream('GET',url,headers={'Range':'bytes=0-0','Accept-Encoding':'identity'}) as probe:
                    r=probe
                    if r.status_code==206:
                        ranged=re.fullmatch(r'bytes 0-0/([0-9]+)',r.headers.get('content-range',''))
                        if not ranged:
                            raise TransferStop(dict(status='invalid_range',source_url=url))
            etag=r.headers.get('etag','')
            length=int(ranged[1] if ranged else r.headers.get('content-length','0'))
            if not ranged and r.status_code not in (200,405,501):
                r.raise_for_status()
                raise ValueError('Invalid file metadata')
            if length>maximum:
                raise TransferStop(dict(status='size_limit',source_url=url))
            strong=re.fullmatch(r'"[!#-~]{1,160}"',etag) or japan and re.fullmatch('0x[A-Fa-f0-9]{8,32}',etag)
            if (not ranged and r.status_code!=200) or not strong or length<=0:
                return await self.session.fetch(url,max_bytes=maximum)
            self.state[url]=(etag,length)
        revision=self.state[url]
        key=sha256(json.dumps([url,identity,revision],separators=(',',':')).encode()).hexdigest()
        result=await _wait(self.session.report_root,url,key,POLL_SECONDS if self.continuation else 1,
                           self.transport,revision)
        status=result['status']
        self.session.receipts.append(dict(source_url=url,revision=revision[0],
                                          expected_bytes=revision[1],transfer=result))
        if status!='verified':
            issue=dict(status=status,source_url=url,transfer=result)
            if status=='revision_changed':
                issue['next_step']='文件标记或长度已变。保留原版本引用，重新核对目录和版本后再取。'
            if status=='download_pending':
                pending=self.session.pending_reports
                if len(pending)>=16:
                    pending.pop(next(iter(pending)))
                pending[self.key]=self.state
                issue.update(next_request=self.request,next_step=PENDING_NOTICE)
            raise TransferStop(issue)
        blob=Path(self.session.report_root)/(key+'.blob')
        body=await asyncio.to_thread(blob.read_bytes)
        if len(body)!=revision[1] or sha256(body).hexdigest()!=result['sha256']:
            raise TransferStop(dict(status='package_hash_conflict',source_url=url))
        self.session.receipts.append(dict(source_url=url,sha256=result['sha256'],captured_at=result['captured_at'],
                                          bytes=len(body),cache_hit=result['cache_hit']))
        return body
