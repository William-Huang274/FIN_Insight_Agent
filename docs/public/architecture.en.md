# FinSight architecture

For example, preparing a quarterly review binds the authorized filing versions to an execution. A local BM25 search can open a passage before the first model call. Starting the research then creates a native run. A reader opening a citation later must still have access to the bound source. [Try the retrieval path](quickstart.en.md#knowledge-base-and-retrieval-setup)

```mermaid
flowchart LR
  UI["Workbench"] --> BFF["Python API"]
  BFF --> Java["Project access and source versions"]
  Java --> DB[(PostgreSQL)]
  BFF --> RT["LangGraph Agent Server"]
  RT --> Jobs["Investigation or delegated topics"]
  Jobs --> Report["Findings, citations and report versions"]
  RT --> State["Checkpoints and queue"]
```

React and Vite provide the project, conversation, research, library and report views. A same-origin Python API coordinates browser sessions with the Java business service. Spring and PostgreSQL maintain project roles, source versions and authorized operations. The server checks the current identity when it serves a protected resource.

LangGraph Agent Server executes research and stores checkpoints, using PostgreSQL and Redis. In deep research, a lead assigns topics and incorporates versioned findings with their evidence. The author can retrieve the source passage behind an adopted finding while drafting. Reports retain citation identity across chapter edits.

The DeepSeek Harness integration uses ACP. The activity view consumes public progress messages and tool status. Provider credentials, private transcripts, uploaded documents and built indexes belong to the deployment. Document search can use BM25 and configured embedding and reranking providers.

Public web search accepts natural-language queries. When a single SEC issuer is known, pass its exact name, ticker or CIK as \`issuer\` and keep the requested metric, reporting period and form in the query. Use \`include_domains\` for mandatory publisher scope and separate fields for publication dates. Providers receive their native domain filter or a site operator where supported. The source reader validates the final domain and dates again. If AP cannot be read, the unrestricted search can qualify a public reprint by its shared wire article ID or corroborated headline, visible wire credit, readable body and edition date, preserving separate citation and original URLs. Use \`include_domains=["apnews.com"]\` when the original is required. For a dated AP question, the tool can search a public syndication publisher by the requested topics and verify the AP dateline, date and full article. The citation identifies the actual syndication edition. Archived BLS CPI, PPI and employment PDFs require the printed release day to agree with the archive filename.

For a long public PDF, the initial read usually covers a bounded opening window. An explicitly requested article or section can open directly at its physical page when its heading occurs once in the captured text. An official budget attachment can use a verified link from the release page to establish its identity and publication date. Call `read_public_source(operation="read", document_id=…, pdf_page=…)` for an individual physical page. The receipt binds the reading to the original PDF digest and records the location.

A dated N-PORT query resolves the fund series or class ticker through the SEC registry and verifies the series and reporting date in EDGAR. The tool returns the verified filing index, filing date, accession and primary XML locator. Official document searches with a case identifier, date or edition check the scoped official sources first.

Use the authorized local SQL snapshot for financial facts already in the library. The official research tool can read SEC filings and attachments, XBRL company concepts, and filed 13F and N-PORT positions. It preserves the accession, reporting period, filing date, reported units and original locator. If several filings match a holdings period, the tool returns their identities so callers can select the intended version.

The public search entry point routes financial questions with sufficient identity and date information to the relevant data tool and records that route in the receipt. An exact SEC archive link retains its original reading ID and can also return verified filing and attachment metadata. Ambiguous company, version, period or material requests follow the existing discovery flow.

The AKTools CNINFO directory takes an issuer code and publication dates. The official research tool resolves a specific announcement ID to its original PDF. The Taiwan MOPS route takes the local stock code and Gregorian report year and returns the official upload time and temporary original PDF link. Market closes, fund NAV, exchange-listed bond bars and benchmark yields retain their provider roles. Unreported currencies, volume units and historic publication times stay unset.

For a dated U.S. federal opinion request, the public source tool checks the official PDF for the case number, document type and docket filing day. The Japanese business AI guidelines jointly issued by METI and MIC can also be read from the government's e-Gov portal. The cover must establish the issuing ministries, edition and date.

Public source receipts distinguish identifiable browser verification from other access restrictions and retain the publisher locator. For a multipart question, use `evidence_need` to label a search with the relevant clause from the question. Receipts record original passages read, available locators and evidence gaps. Resolve relative fiscal quarters against an identified filing or an exact report end before searching its contents.

After the anonymous Exa search endpoint confirms a rate limit, the worker defers further requests to that endpoint and uses independent public search or publisher catalogs. Fallback discovery keeps the requested official domains and checks dates using publisher originals or an official archive of the same version. When Brave returns a public link confirmation page, the search worker reads the explicitly displayed destination and verifies it through the regular publisher reader. The National Bureau of Statistics of China catalog supports annual statistical bulletins for an explicit reporting year. A quarterly earnings query with an identified issuer and release month checks the corresponding SEC exhibits first. The supported municipal budget route follows the finance department's release directory and actual attachment link. A query for one explicit security, trading day and unadjusted close uses the daily market tool and retains the observation source and basis.

Automatic discovery can check registered public Reuters reprint sites when the original is blocked or a dated Reuters query has yet to locate it. The tool checks the visible wire credit, story, version date and body. Cite the reprint at the URL actually read. Any identified original URL and its access status stay separate.

Use Japan's EDINET public viewer to locate an annual securities report. Search with the official PDF URL containing the document number and no query string, then read pages using the returned `document_id`. A verified filing receipt distinguishes the submission date, reporting period, and original or amended form and binds them to the same PDF. The route uses public documents without an EDINET API key and verifies the selected filing.

`read_daily_market_observations` returns vendor daily closes or observations from an exact Federal Reserve H.10 release. A vendor fund close retains its own basis. H.10 records both observation and release dates and checks the release against the research cutoff.

When an organization question resolves to specific SEC filings, the search can open the highest-ranked original passage per filing in the same call. Candidates guide navigation. Authorized passage reads verify the source version and supply citation evidence. For direct questions about disclosed figures or drivers, the agent moves to a citation-bound answer once it has original passages from each filing. Follow-up search requires a specific unanswered part of the user's question.


## Research configuration

Organization runs bind the current task ID, research cutoff and selected topics to the method defaults in `configs/research/task_method_defaults.json`. For an archived case, supply its original foundation file to the loader. The standalone method reader also accepts `FINSIGHT_RESEARCH_FOUNDATION_PATH`.

The retrieval kernel supplies evidence slots, industry vocabulary and candidate limits. For a case-specific retrieval snapshot, pass a kernel with your dated subjects and related entities using `--kernel`. The workbench source-intake service starts with an empty route list. Set `FINSIGHT_SOURCE_INTAKE_POLICY` to a local policy file to enable specific original-document capture routes.

### Technical publications and product records

Use the existing `read_public_source` search operation with `tech:` and a model, regional variant, publisher identifier or version. Examples include `tech: PyPI requests 2.32.3`, `tech: NCT03574597 results` and `tech: NCT03574597 SAP`. The last form checks the trial directory for a unique plan before reading the attachment. Multiple matching files require a version choice. For an open-ended search use ordinary web discovery. Issuer, domain, language and publication filters remain on that path.

A deployment can supply a read-only catalog of public originals with versioned text and hashes. It is not distributed with the source. Direct identifier lookups also work without it. A returned passage may be from a fresh retrieval (`publisher_live`), a byte-identical origin check (`publisher_identical`), or a saved observation (`public_snapshot`). The observation date does not establish publication, current availability, price or effective status. Dated research excludes later captures. Reuse the returned document ID in the same tool session to locate text, read offsets or select a physical PDF page. Related documents require separate inspection.

Use `tech: AWS Bedrock models regions` for the regional availability matrix. Use `tech: FIPS 203 errata` for the potential updates worksheet with the locked spreadsheet dependencies installed. Proposed changes do not establish a formal revision. OpenReview accepts `tech: OpenReview <forum> reviews` or `decision` for the first page of public records. Treat blocked responses as unavailable evidence.

For a dedicated technical session, grant `technical_source_tool` in place of the broad web tool. Start with `identity` and separate optional `market` (two-letter sales market), `variant` (capacity or edition) and `search_language`. Continue with the session's `document_id` and `within` or `offset`. The broad tool still accepts `tech:`. Language does not establish market. Confirm that the variant and identifier belong together. Short excerpts retain locators and the artifact retains digests. When the matching FIPS final PDF and potential updates sheet are open, a unique algorithm heading can accompany the sheet. A store listing supports only its displayed label and link.

Live discovery beyond direct identifiers requires a host-supplied trusted `technical_discovery` reader responsible for publisher, destination, digest and capture-time checks. This optional callback may incur network or provider costs. It is disabled by default and only available for eligible current queries after a catalog miss. Historical research cannot use it to import current observations.

The optional public material catalog is scoped by the host. It stores compressed public originals and digests with observation times. Market, source and cutoff stay distinct. Changed bytes do not establish a formal revision. Inspect product and attachment locators separately. Use `tech: GitHub owner/repo tree v1 systems json` to locate files and open the returned blob query to inspect versioned text. A truncated tree cannot establish absence.

An exact CUSIP lookup on a single unamended 13F can include `filing_security_total` on the first row for homogeneous share positions. It covers all matching rows across pages. Never add this total to the detail rows. Mixed options and amendments are excluded. Check for separate corrections.

### Retrieval tool delivery checks

Exact SEC pagination uses a zero-based offset into matches. Keep selectors fixed and follow `next_offset`. An `offset_out_of_range` response means matches exist. Restart at zero and confirm the filing identity. For holdings, rows under `require_exact_accession` are filing choices. Follow their cursor if present, then start at zero with the selected accession. If the scope is too broad to return choices, first query the filing directory.

Define the required output for each new source, including whether the task needs an aggregate, individual rows, a locator or citable content. Use independent expectations in the [delivery checks](../../tests/test_tool_delivery.py) through tool validation, serialization and context projection. Cover empty, full and overflowing pages, terminal cursors, amendments and outages. Verify attachments separately from their directory entries. For tables, check the row label, period, unit and value together.

With development, runtime and search dependencies installed, run `uv run --no-sync python -m pytest -q tests/test_tool_delivery.py tests/test_material_catalog.py`. Offline fixtures check engineering behavior. Replay captured originals and check for upstream drift before release. Evaluate autonomous routing, follow-up, citations and stopping decisions separately with real models.
