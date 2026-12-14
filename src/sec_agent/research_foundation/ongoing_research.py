"""Portable, versioned research questions and models. No workflow state or credentials.

An edition is an ordinary, pinnable project document. A proposal names its exact
base. The same pure functions serve interactive previews and both agent paths.
"""
from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from graphlib import TopologicalSorter, CycleError
from hashlib import sha256
import json
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

PREFIX = 'FIN-Research '
MARKER = '# FinSight research.v1'
Key = Annotated[str, Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,31}$')]
Note = Annotated[str, Field(min_length=1, max_length=2000)]
Tag = Annotated[str, Field(min_length=1, max_length=100)]


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return sha256(wire(value).encode()).hexdigest()


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Evidence(Record):
    """A locator supplied by an author. Never promoted to verified issuer evidence."""
    source: str = Field(min_length=1, max_length=1000)
    version: str = Field(min_length=1, max_length=200)
    location: str = Field(min_length=1, max_length=500)
    excerpt: str = Field(default='', max_length=1500)
    available_on: date | None = None


class Link(Record):
    asset: UUID
    version: int = Field(ge=1)
    key: Key | None = None
    relation: Tag
    condition: str = Field(default='', max_length=500)


class Entry(Record):
    # Open vocabulary. A qualitative explanation need never become a number.
    kind: Tag
    text: Note
    period: str = Field(default='', max_length=100)
    unit: str = Field(default='', max_length=100)
    value: str | None = Field(default=None, pattern=r'^-?[0-9]{1,36}(\.[0-9]{1,25})?$')
    expression: str | None = Field(default=None, min_length=1, max_length=500)
    sources: list[Evidence] = Field(default_factory=list, max_length=12)
    links: list[Link] = Field(default_factory=list, max_length=12)
    review_on: date | None = None
    state: Tag = 'open'

    @model_validator(mode='after')
    def valid(self):
        if self.value is not None and self.expression:
            raise ValueError('一项只能是输入或算式')
        if (self.value is not None or self.expression) and not self.unit:
            raise ValueError('数字和算式需要单位，比例可用 ratio')
        return self


class Content(Record):
    kind: Tag
    title: str = Field(min_length=1, max_length=120)
    tags: list[Tag] = Field(default_factory=list, max_length=30)
    entries: dict[Key, Entry] = Field(default_factory=dict, max_length=128)


class Edition(Content):
    asset: UUID
    version: int = Field(ge=1)
    saved_at: str
    reason: Note
    origin: str
    results: dict[Key, str]
    changes: dict[Key, str] = Field(default_factory=dict)
    workbook: str | None = None


class Change(Record):
    # Each key is independently reviewable. Explicit null withdraws an entry.
    key: Key
    entry: Entry | None
    why: Note


class Revision(Record):
    base: int = Field(ge=1)
    changes: list[Change] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def unique(self):
        if len({c.key for c in self.changes}) != len(self.changes):
            raise ValueError('同一项有多处修改，请合并')
        return self


class Suggestion(Revision):
    asset: UUID
    base_digest: str = Field(pattern='^[0-9a-f]{64}$')


class Decision(Record):
    accept: list[Key] = Field(max_length=64)
    reject: list[Key] = Field(default_factory=list, max_length=64)
    reason: Note
    expected_version: int = Field(ge=1)

    @model_validator(mode='after')
    def distinct(self):
        keys = self.accept + self.reject
        if not keys or len(set(keys)) != len(keys):
            raise ValueError('明确选择要采纳或不采纳的项，每项只选一次')
        return self


def calculate(entries):
    """Reuse the source calculator's decimal and expression rules. Inputs are
    explicit model assumptions even if the author supplied a citation."""
    graph = {}
    numbers = {k: v.value for k, v in entries.items() if v.value is not None}
    for k, e in entries.items():
        if not e.expression:
            continue
        try:
            tree = ast.parse(e.expression, mode='eval')
        except (SyntaxError, RecursionError) as exc:
            raise ValueError(f'{k} 算式无效') from exc
        graph[k] = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})
        if not graph[k]:
            raise ValueError(f'{k} 需要具名输入')
    if not graph:
        return {}
    from .source_bound_calculator import SourceBoundCalculation, calculate_from_sources
    results = {}
    try:
        for k in TopologicalSorter(graph).static_order():
            if k not in graph:
                continue
            if missing := set(graph[k]) - numbers.keys():
                raise ValueError(f'{k} 缺少数值输入 {sorted(missing)}')
            e = entries[k]
            operands = {n: {'literal': numbers[n], 'assumption_note': entries[n].text[:1000]} for n in graph[k]}
            req = SourceBoundCalculation(expression=e.expression, operands=operands, result_unit=e.unit, rationale=e.text)
            result = calculate_from_sources(req, lambda _: None)['value_decimal']
            number = Decimal(result)
            if number and not -60 <= number.adjusted() <= 60:
                raise ValueError(f'{k} 结果超出可保存范围')
            results[k] = numbers[k] = format(number, 'f')
    except CycleError as exc:
        raise ValueError('算式存在循环依赖') from exc
    return results


def preview(base: Edition, changes):
    entries = dict(base.entries)
    before = {}
    for change in changes:
        k = change.key
        old = entries.get(k)
        if old == change.entry:
            raise ValueError(f'{k} 没有变化')
        before[k] = old.model_dump(mode='json') if old else None
        if change.entry is None:
            del entries[k]
        else:
            entries[k] = change.entry
    if len(entries) > 128:
        raise ValueError('单份研究对象最多 128 项，请拆分后关联')
    results = calculate(entries)
    impacts = {k: {'before': base.results.get(k), 'after': results.get(k),
                   'unit_before': base.entries[k].unit if k in base.results else None,
                   'unit_after': entries[k].unit if k in results else None}
               for k in sorted(set(base.results) | set(results))
               if base.results.get(k) != results.get(k) or
               (k in base.results and base.entries[k].unit != entries[k].unit)}
    return entries, results, {'status': 'preview', 'base': base.version, 'before': before,
                              'changes': [c.model_dump(mode='json') for c in changes],
                              'affected_results': impacts, 'results': results}


def portable(base, revision):
    if revision.base != base.version:
        raise ValueError('建议所依据的版本不匹配')
    _, _, diff = preview(base, revision.changes)
    suggestion = Suggestion(**revision.model_dump(), asset=base.asset,
                            base_digest=digest(base.model_dump(mode='json')))
    return dict(diff, status='proposed', proposal=suggestion.model_dump(mode='json'))


def encode(edition):
    # A publication may be copied as plain text. Keep one self-describing block,
    # no hidden private aliases, dispositions, workflow instructions or drafts.
    body = (MARKER + '\n\n已采用的研究记录。数值沿用作者口径，出处与财务含义仍需核对。工作表定位指向迁入时的原格，修改过的假设须与披露值分开。excel_formula 由 Excel 计算。\n\n'
            + json.dumps(edition.model_dump(mode='json'), ensure_ascii=False, indent=2) + '\n')
    if len(body) > 90000:
        raise ValueError('该版本过大，请拆分或用原件定位替代长摘录')
    return body.encode()


def decode(text):
    if not text.startswith(MARKER + '\n'):
        raise ValueError('所选资料不是可运行的研究版本')
    return Edition.model_validate_json(text.split('\n\n', 2)[-1])
