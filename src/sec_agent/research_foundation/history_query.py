"""Shared model input and original character offsets for personal and organization history."""
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class HistoryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['search', 'discover', 'read']
    query: str = Field('', max_length=4000, description=(
        'Discover related work with a natural question. Search takes a short literal phrase or lists history when empty.'))
    aliases: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=32)
    as_of: str | None = Field(None, description='Cutoff for the historical version, YYYY-MM-DD. Applies to reads too.')
    reference: str = Field('', max_length=320, pattern=r'^[A-Za-z0-9_.-]*$')
    offset: int = Field(0, ge=0, description='Search row or read character. For a hit start near match_offset.')
    limit: int = Field(8, ge=1, le=20)
    max_chars: int = Field(4000, ge=200, le=8000)

    @model_validator(mode='after')
    def check_target(self):
        if self.operation == 'read' and (not self.reference or self.query):
            raise ValueError('history_read_requires_reference_without_query')
        if self.as_of and date.fromisoformat(self.as_of).isoformat() != self.as_of:
            raise ValueError('invalid_history_cutoff')
        if self.operation == 'discover' and not self.query.strip():
            raise ValueError('history_discovery_requires_question')
        if self.operation != 'discover' and (self.aliases or len(self.query) > 200):
            raise ValueError('history_search_requires_short_literal')
        if self.operation != 'read' and self.reference:
            raise ValueError('history_search_does_not_take_reference')
        return self


def match_position(body, term):
    folded = body.casefold()
    pos = folded.find(term)
    if pos <= 0 or len(folded) == len(body):
        return max(0, pos)
    # Case folding may expand characters (e.g. ß). Offsets always address the original.
    n = 0
    for i, ch in enumerate(body):
        n += len(ch.casefold())
        if n > pos:
            return i
    return 0
