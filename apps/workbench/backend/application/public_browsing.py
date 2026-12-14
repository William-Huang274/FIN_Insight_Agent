"""Process-local reads of a published public release. Never caches private data."""
from collections import OrderedDict
from concurrent.futures import Future
import json
import logging
from pathlib import Path
from threading import Lock, Thread
from time import monotonic

from fastapi import HTTPException
from sec_agent.research_foundation import industry_data
from sec_agent.research_foundation.research_library import _file_identity, open_library

log = logging.getLogger(__name__)


class PublicBrowser:
    """Validate before serving. A different file or manifest always starts cold."""

    def __init__(self, path, *, max_bytes=32 * 1024 * 1024):
        self.path = Path(path)
        self.limit = max_bytes
        self.lock = Lock()
        self.validating = Lock()
        self.version = self.failure = None
        self.warming = None
        self.cache = OrderedDict()
        self.pending = {}
        self.size = 0

    def identity(self):
        path = self.path.resolve()
        if not path.is_file():
            raise HTTPException(503, '公司数据基座尚未接入')
        try:
            return (path, _file_identity(path), _file_identity(path.with_suffix(path.suffix + '.manifest.json')))
        except OSError:
            raise HTTPException(503, '公开资料版本或发布清单不可读') from None

    def status(self):
        try:
            version = self.identity()
        except HTTPException:
            return {'state': 'unavailable'}
        with self.lock:
            if version == self.version:
                return {'state': 'ready'}
            if version == self.failure:
                return {'state': 'invalid'}
        self.start()
        return {'state': 'validating'}

    def verified(self):
        version = self.identity()
        with self.lock:
            if version == self.version:
                return version
        with self.validating:
            version = self.identity()
            if self.version == version:
                return version
            started = monotonic()
            try:
                open_library(version[0])
                if not industry_data.installed(version[0]):
                    raise HTTPException(503, '当前资料版本尚无公司资料卡')
                self.check(version)
            except Exception as exc:
                with self.lock:
                    self.failure = version
                if isinstance(exc, HTTPException):
                    raise
                log.warning("Public library verification failed (%s)", type(exc).__name__)
                raise HTTPException(503, '公开资料校验失败，请核对发布版本') from None
            with self.lock:
                self.cache.clear()
                self.size = 0
                self.version, self.failure = version, None
            log.info("Public library verified in %.3fs", monotonic()-started)
            return version

    def check(self, version):
        if self.identity() != version:
            raise HTTPException(409, '公共资料版本已经更新，请重新读取')

    def read(self, key, load, *, encoded=False):
        version = self.verified()
        identity = (version, key)
        with self.lock:
            data = self.cache.get(identity)
            if data is not None:
                self.cache.move_to_end(identity)
            waiting = self.pending.get(identity)
            if data is None and waiting is None:
                future = self.pending[identity] = Future()
        if data is None and waiting is not None:
            data = waiting.result()
        elif data is None:
            try:
                value = load(version[0])
                data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
                self.check(version)
                with self.lock:
                    if version == self.version and len(data) <= self.limit:
                        while self.cache and (self.size + len(data) > self.limit or len(self.cache) >= 256):
                            self.size -= len(self.cache.popitem(last=False)[1])
                        self.cache[identity] = data
                        self.size += len(data)
                future.set_result(data)
            except BaseException as exc:
                future.set_exception(exc)
                raise
            finally:
                with self.lock:
                    self.pending.pop(identity, None)
        self.check(version)
        return data if encoded else json.loads(data)

    def companies(self, query, sector, offset, limit):
        # The directory and the financial browser request different page sizes.
        # Reuse a bounded block, with the original SQL filtering and ordering.
        first = offset // 200 * 200
        def page(start):
            return self.read(('companies', query, sector, start), lambda path:
                industry_data.companies(path, query=query, sector=sector, offset=start, limit=200))
        result = page(first)
        items = result['items'][offset-first:offset-first+limit]
        if len(items) < limit and result['next_offset'] is not None:
            items.extend(page(result['next_offset'])['items'][:limit-len(items)])
        end = offset + len(items)
        return dict(result, items=items, next_offset=end if end < result['total'] else None)

    def choices(self, query, sector, offset, limit):
        """Only the fields used by the entity picker, pinned to one release."""
        def project(_):
            page = self.companies(query, sector, offset, limit)
            items = []
            for row in page['items']:
                profile = row.get('profile') or {}
                items.append(dict(
                    entity_id=row['entity_id'], name=row['name'], ticker=row.get('ticker'),
                    profile={'type': profile.get('type'), 'roles': profile.get('roles') or []},
                ))
            return dict(items=items, total=page['total'], next_offset=page['next_offset'])
        return self.read(('company-choices', query, sector, offset, limit), project, encoded=True)

    def card(self, entity):
        def load(path):
            counts = self.read(('managers',), industry_data.position_counts)
            return industry_data.company_detail(path, entity, manager_counts=counts)
        return self.read(('card', entity), load)

    def warm(self):
        try:
            version = self.verified()
            first = self.companies('', '', 0, 200)
            self.read(('managers',), industry_data.position_counts)
            for offset in range(200, min(first['total'], 1000), 200):
                self.check(version)
                self.companies('', '', offset, 200)
            # The first financial view needs channel membership and, where
            # configured, a verified attachment. Reuse the same verified files.
            from contextlib import closing
            from sec_agent.research_foundation import statement_database
            from .statement_rows import coverage
            self.read(('entity-coverage',), coverage)
            self.check(version)
            with closing(industry_data.connect(version[0])) as db:
                statement_database.attach(db, version[0])
        except Exception as exc:
            # Optional catalogue warming cannot delay login or unrelated research.
            log.info("Public library warm-up unavailable (%s)", type(exc).__name__)

    def start(self):
        try:
            version = self.identity()
        except HTTPException:
            return
        with self.lock:
            if version in (self.warming, self.version):
                return
            self.warming = version
        def run():
            try:
                self.warm()
            finally:
                with self.lock:
                    if self.warming == version:
                        self.warming = None
        Thread(target=run, name='public-library-warmup', daemon=True).start()
