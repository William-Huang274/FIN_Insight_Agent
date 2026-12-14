"""Capability view of the shared source protocol for fixed organization inputs.

Archived neutral fields remain readable; the model sees only usable parameters.
No source-space aliasing or authority broadening is performed.
"""
from datetime import date
from typing import Annotated, ClassVar, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .source_document_navigation import SourceDocumentToolRequest


FIND_SOURCE_DOCUMENTS = 'find_source_documents'
SEARCH_SOURCE_CONTENT = 'search_source_content'
READ_SOURCE_PASSAGES = 'read_source_passages'
ORGANIZATION_SOURCE_ACTIONS = frozenset({FIND_SOURCE_DOCUMENTS, SEARCH_SOURCE_CONTENT, READ_SOURCE_PASSAGES})


class OrganizationSourceRequest(SourceDocumentToolRequest):
    source_space: Literal['organization'] = Field(default='organization',
        description='The execution-bound organization publications, including its fixed retrieval scope. No local, public-library, upload or web route is available through this tool.')
    operation: Literal['catalog', 'outline', 'search', 'read'] = Field(
        description='catalog discovers documents by company/ticker; outline lists sections of a returned document; search finds candidate passages; read retrieves citable original windows. Copy returned document/node IDs and readback parameters.')
    query: str = Field(default='', max_length=600,
        description='Catalog: company name/ticker or empty. Search: research keywords. Use returned organization metadata for explicit source filters; do not invent document IDs.')
    document_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_:.-]{1,200}$',
        description='Exact returned document ID, including the publication version. To search inside that document, '
        'send the ID and the new query. Company, report end and filing form can be omitted once the document is fixed.')
    organization_lexical_query: str | None = Field(default=None, min_length=1, max_length=600,
        description='Optional translated keywords for scoped keyword search. Keep the original wording in query. '
        'Use a returned document_id or verified organization_filter to select the scope.')
    offset: int = Field(default=0, ge=0, description='Result-row pagination. Copy the returned next request.')
    character_offset: int | None = Field(default=None, ge=0,
        description='Character window inside a returned node for read; copy readback/next_readback. A window need not contain the complete table.')
    graph_depth: Literal[1] = 1
    public_fields: ClassVar[frozenset[str]] = frozenset({
        'source_space', 'operation', 'query', 'document_id', 'node_id', 'offset', 'character_offset',
        'limit', 'max_characters', 'organization_filter', 'organization_metadata_policy', 'organization_lexical_query',
        'organization_retrieval_mode',
        'organization_query_planning', 'entity_id', 'graph_depth', 'graph_predicates',
        'graph_direction', 'graph_review'})

    @model_validator(mode='before')
    @classmethod
    def omit_inactive_defaults(cls, value):
        if not isinstance(value, dict):
            return value
        values = dict(value)
        # MCP clients may spell out neutral defaults for every operation. Only
        # a graph search with an entity uses these fields. Keep all real filters
        # for the shared validator to check, including nonempty predicates.
        if values.get('operation') != 'search' or not values.get('entity_id'):
            for key, default in (('graph_direction', 'both'), ('graph_review', 'all')):
                if values.get(key) == default:
                    values.pop(key)
            if values.get('graph_predicates') in ([], ()):
                values.pop('graph_predicates')
        if (values.get('operation') not in ('catalog', 'search')
                and values.get('organization_metadata_policy') == 'original.v1'):
            values.pop('organization_metadata_policy')
        return values

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        schema['properties'] = {k:v for k,v in schema['properties'].items() if k in cls.public_fields}
        schema['required'] = [k for k in schema.get('required', []) if k in cls.public_fields]
        return schema

    @model_validator(mode='after')
    def reject_unavailable_parameters(self):
        # Full legacy readback dictionaries contain neutral default fields. Keep
        # these compatible, but never silently discard an active unsupported filter.
        for name, info in type(self).model_fields.items():
            if name not in self.public_fields and getattr(self, name) != info.get_default(call_default_factory=True):
                raise ValueError('organization_parameter_not_available:' + name)
        return self


class OrganizationCatalogTarget(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    report_end: date = Field(description='The exact report closing date, YYYY-MM-DD.')
    form: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] = Field(
        description='Exact SEC filing or exhibit type.')


class OrganizationCatalogRequest(OrganizationSourceRequest):
    """Internal catalog request for the model-facing organization directory."""

    operation: Literal['catalog'] = 'catalog'
    targets: tuple[OrganizationCatalogTarget, ...] = Field(default=(), max_length=3)
    public_fields: ClassVar[frozenset[str]] = OrganizationSourceRequest.public_fields | {'targets'}


class OrganizationPassageReadback(BaseModel):
    """The readback or next_readback object returned for one exact passage."""

    model_config = ConfigDict(extra='forbid', frozen=True)
    source_space: Literal['organization'] = 'organization'
    operation: Literal['read'] = 'read'
    document_id: str = Field(pattern=r'^[A-Za-z0-9_:.-]{1,200}$')
    node_id: str = Field(pattern=r'^[A-Za-z0-9_:.-]{1,200}$')
    character_offset: int | None = Field(default=None, ge=0)
    max_characters: int = Field(default=8000, ge=100, le=80000,
        description='Copy the returned value. A batch reads at most 8000 characters per item.')

    def as_request(self):
        body = self.model_dump()
        body['max_characters'] = min(self.max_characters, 8000)
        return OrganizationSourceRequest(**body)


class OrganizationSourceBatchRead(BaseModel):
    """Read several exact originals from one execution together."""

    model_config = ConfigDict(extra='forbid', frozen=True)
    operation: Literal['read_batch']
    readbacks: tuple[OrganizationPassageReadback, ...] = Field(min_length=2, max_length=3,
        description='Copy two or three returned readback or next_readback objects in the requested order.')


OrganizationSourceToolInput = OrganizationSourceRequest | OrganizationSourceBatchRead
