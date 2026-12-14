# Organization retrieval

Start the local identity and native research services first. Organization retrieval uses Java's current project and source permissions, the signed-in BFF, the native worker and a shared workbench state volume. A private project upload becomes eligible after its owner publishes a version into an organization space and links it to the organization project.

From the checkout root, define this shell shortcut for the same Compose project. Run `fin up -d --build --wait`. Use the four Compose files and both environment files on subsequent starts.

```sh
fin() {
  docker compose --env-file .env --env-file .secrets/identity/identity.env \
    -f compose.yaml -f deploy/agent_server/compose.native.yaml \
    -f deploy/identity/compose.identity.yaml -f deploy/organization/compose.retrieval.yaml "$@"
}
```

In PowerShell the equivalent shortcut is:

```powershell
function fin { docker compose --env-file .env --env-file .secrets/identity/identity.env -f compose.yaml -f deploy/agent_server/compose.native.yaml -f deploy/identity/compose.identity.yaml -f deploy/organization/compose.retrieval.yaml @args }
```

## Search your own documents with BM25

Publish the document version to an organization space, link it to the project and select it on a research input sheet. Choose **准备研究执行**. On the research record or prepared input sheet, open **检索本次研究资料**, keep **关键词 BM25 · 本地免费**, enter any keyword and select **搜索资料**. **读取原文** opens the matching passage from the version bound to that execution. You can use this before starting a model run or publishing a vector index.

The same-origin authenticated API accepts `POST /api/v1/asset-workspace/organization-projects/{project}/research-drafts/{draft}/executions/{execution}/navigate`, the `x-workbench-request: 1` header and the body below. The public organization profile defaults to BM25 when an API request omits the mode. BM25 reads the bound originals or the pinned release’s verified postings, ranks passages with overlapping tokens and makes zero external retrieval calls. An unmatched keyword returns zero results. Current project access, source version and execution binding are checked on each search and readback.

For a direct filing answer with multiple verified reports in the first results, the worker reads the selected exact passages in one batch. It checks the current execution and source permissions before and after the batch, and preserves each report's original version, locator and citation. A missing locator leaves that report unresolved. Revocation during a batch prevents the whole batch from publishing evidence. Explicit single-document readback uses the same original navigation route.

```json
{"source_space":"organization","operation":"search","organization_retrieval_mode":"bm25","query":"working capital"}
```

Agents can send `organization_filter` with any combination of `issuer_id` (the bound issuer ID), `company_name` (the stored name), `period_end` (exact ISO date), and `form` (exact document type such as `10-Q` or `10-Q/A`). These constraints apply together before BM25 scoring and also work on bound originals without a published retrieval index. `document_id` can further require an exact published version. The response's `organization_filter_receipt` counts matched, conflicting, and unresolved sources. If the required metadata is missing, that source is excluded and the result remains inconclusive about whether the disclosure exists. Report period and filing date are separate fields. An exhibit retains its own form and must have its own period evidence.

Once a catalog or search has returned the exact published `document_id`, the Agent can search that version with the ID and a new `query`. Company, report end and form are useful when discovering files. They are optional for an already selected file. If the caller supplies a known conflicting filter alongside the exact ID, the tool returns no matches and identifies the conflict. The admitted execution's source scope still applies.

The organization Agent tool `read_source_document` also accepts `{"request":{"operation":"read_batch","readbacks":[first_readback,second_readback]}}`, where each entry is a returned passage's `readback` or `next_readback` object. Pass two or three locators. The response gives a status per requested locator and keeps each passage's original citation. A batch can read up to 8,000 characters per entry. An oversized node returns a window locator for continuation. A complete table passage can include supplemental context from verified coordinates in the same original, with unresolved context marked explicitly. Single reads remain available for larger windows.

For a published execution, the Workbench navigation API accepts a filtered catalog request without a document ID. Use operation catalog and supply a company query or a verified metadata filter. This lists versioned catalog entries under current project access. Published SEC registrations can match the official company name, its normalized short form, or a verified alias. Unfiltered browsing stays in the project resource list.

Deep research agents use find_source_documents for file versions, search_source_content for a query in a chosen document or scope, and read_source_passages for one to three returned locations. A company lookup shows up to six forms and four recent report closing dates per form. One request can check up to three exact filings for one company. A partial result preserves the files already found and explains each gap. An empty keyword search in a selected filing suggests refining the query there. Public lookup is available only when authorized and can use the missing item's company, period and form.

Search returns previews and exact, execution-bound passage locations. After an original has been opened from an exact search result, the native research session can retire that search's previews before context compaction. The full receipt stays available through read_saved_result. Use browse_context in the sources region to find an older receipt. Original reads check current access and retain their citations. Existing callers can continue to use the direct navigation API and read_source_document.

An authorized public lookup for one issuer, explicit periodic SEC form and reporting period verifies the matching main filing first. A verified main filing can return immediately. Exhibit, investor relations and broader searches retain their discovery paths. If the selected original fails, the receipt can return a recovery status and one scoped next call. The researcher keeps its verified evidence and follows the next call only for the missing item. An interrupted public GET can retry once within its original deadline. Address rejection and rate limiting prevent immediate repeats of the same origin. Confirmed provider quota handling still uses the configured fallback. Unresolved paid dispatch stays with the host ledger for reconciliation.

For a bilingual question, keep the original in `query` and send English search wording as `organization_lexical_query`. This field requires an explicit organization filter or document locator. A request with this field and no explicit mode continues to use BM25. With `"organization_retrieval_mode":"hybrid"` and a prepared candidate-navigation release, the same keyword preparation and evidence ordering supply the lexical channel. Query embedding and optional model reranking receive the original `query`. Both channels use the same verified source scope. The tool retains original technical identifiers, recognized financial terms and explicit fiscal-year wording, records the keywords used, and removes repeated form and date selectors when already bound by the request.

Reviewed bilingual phrases keep sub-business names and financial concepts available when a translation omits or paraphrases them. When the question explicitly excludes a cumulative period, its exclusion wording stays out of the positive BM25 terms. The document scope still comes from the request. A complete phrase can improve rank when the source statement also gives the requested amount or explanation in the stated period. The receipt distinguishes this promotion from the raw lexical order.

For a local terminology pack, prepare a versioned JSON file with `python -m scripts.data_retrieval.prepare_scoped_bm25_glossary MERGED_JSONL OUTPUT_JSON --source-sha256 SHA256`. The preparation command uses OpenCC for Simplified variants and runs outside the workers. The input is the merged bilingual source export with row-level references. Place the generated JSON in the shared workbench state volume and set `FINSIGHT_ORGANIZATION_BM25_GLOSSARY_PATH` to its path in both containers. Use terminology you are entitled to deploy.

The opt-in pack supplements scoped Chinese BM25 when the caller provides `organization_lexical_query`. It adds up to eight words from up to two non-overlapping phrases in the original question and leaves the original and translated query wording available. Existing reviewed phrases take precedence over overlapping pack entries of the same length or shorter. Ambiguous mappings stay out of the prepared pack. The `scoped_bm25_glossary` receipt shows the file digest, matched phrases, references and which terms were added. The same terms supply the lexical channel of scoped hybrid search.

When the request already selects one verified SEC issuer, a matching entry in the local EDGAR company directory can supply its declared abbreviation. The lexical route can search the abbreviation with the original business label attached. The source phrase check accepts the declared short and long forms. The worker reads the existing `_reference/company_tickers.json` cache under `data/raw_private/sec` or the worker's `FINSIGHT_SEC_CACHE_DIR`. Missing cache entries can use already bound catalog names. The search makes no directory network request and keeps the same source eligibility.

For a candidate release with verified SEC registrations, set `FINSIGHT_ORGANIZATION_SCOPED_EVIDENCE=verified.v1` on both workers to enable exact report binding and lexical weights. The search can identify one registered filing when the question names the issuer (or the caller already pins its CIK), gives a report form or kind and explicitly names the report's closing date. It applies that restriction inside the caller's existing scope before BM25 and the dense channel. Comparisons, business-event dates and ambiguous filings keep their existing scope. The existing query-planning policy and explicit filter API remain available for independent issuer, period and form constraints.

After exact binding, the BM25 contribution of terms used only to locate the report is weighted at 0.15 for the date, 0.25 for the form and 0.55 for the issuer. Terms repeated in the fact clause retain their original weight. A matched glossary entry consisting of one distinctive term can receive a 1.20 weight. A multiword mapping can add search terms and keeps the normal per-word scores. Inspect `explicit_report_scope` and `bm25_term_weights` in the retrieval receipt.

For an existing release, `python -m scripts.data_retrieval.prepare_table_lexical_context RELEASE ORIGINALS_JSON OUTPUT_JSON` prepares a private table context file. `ORIGINALS_JSON` maps raw source SHA-256 digests to local HTML paths. The command checks the sealed navigation database and the original HTML bytes. Set `FINSIGHT_ORGANIZATION_TABLE_LEXICAL_CONTEXT` to the generated file on a shared state volume. A context file applies only to releases with its exact sealed navigation digest. Other releases continue to use their own indexed text.

The optional table context allows a table that already matches a meaningful row term to share some of the score of its verified lead-in. The lead-in must be an adjacent original paragraph that explicitly introduces the table and has one indexed match in the same document. If the index joins that paragraph with the nearest numbered note heading, the preparation tool can verify both original passages and their exact combined indexed text. The `table_lexical_context` receipt includes both original locations in this case. Other text and independently searchable referenced footnotes keep their own rank. Existing vector inputs stay on their published revision.

With that policy enabled, terms from an earnings-release locator can also be downweighted when the exact exhibit already supplies the issuer and form. An explicit quarter-end phrase can be downweighted when its date matches both the original question and the selected source period. Terms that are also part of the actual question retain their weight.

For a bound filing form, generic filing wording in the opening locator can be omitted from the body terms. A source section heading with the requested fiscal year can help bind separate stated guidance ranges within a passage. A visible results list can support both requested accounting bases under its own metric label. When advancing an amount passage, the search requires evidence for an expressly requested loss and checks for conflict with an expressly requested period.

Within the first lexical page, the tool can prefer evidence containing the requested metric, period and visible value together. It also checks the source sentence for explicit relationships such as an agreement change, a reported cause or a list of uses. Agreement, acquisition-capability and technical-parameter queries can check up to 48 lexical candidates. A question about an observable-price adjustment can check up to 24 candidates and prefer a disclosure that also identifies the holding when requested. It treats a change in useful life and a named officer's statement as different evidence from an amount. A source-verified table can supply its explicit duration header when it has one unambiguous period group. Mixed or unknown headers remain available for readback. A referenced footnote can compete on its own wording without inheriting a table date or duration. Search results are evidence locators and their displayed values require original readback.

When an explicit filter leaves the issuer open and admits more than one verified issuer identity, the result's retrieval receipt includes `issuer_scope: multiple_eligible_issuers` and `eligible_issuer_count`. Use that status to keep answers attached to their issuers or narrow the request with an issuer or document selector.

For quarter-end causes, advance-revenue recognition and operating-expense drivers, `evidence_contexts` can identify several applicable passages in the checked lexical window. Each entry identifies the source node and its verified issuer or report period when available, with a separate category for disclosed expense scopes such as R&D, SG&A or a named segment. These contexts describe alternatives the search found. Keep each statement attached to its own source when reading or answering. When several issuers disclose recognition rules, prefer one applicable passage per issuer before additional passages from the same issuer. For a question about the sources of advance revenue, favor prose that states the requested composition over a balance or rollforward table.

New SEC ingestion saves exact primary and source-linked exhibit registration when the source establishes it. Explicit CIK filters can use that registration without replacing existing organization issuer IDs. If older metadata conflicts with a proven field, the field stays unresolved. When preparing a new parsed library source, the capture also adds searchable windows for complete source-delimited tables and adjacent referenced notes. Source bundles prepared with physical SEC table proofs carry their original table locator, with original context where supported. Both are readable through the passage tool. Existing registered search releases keep their frozen input corpus. Column semantics and financial authority are separate checks.

```json
{"source_space":"organization","operation":"search","organization_retrieval_mode":"bm25","query":"purchase obligations","organization_filter":{"issuer_id":"COMPANY::hpe","period_end":"2026-07-31","form":"10-Q"}}
```

## Optional semantic retrieval and costs

Select **混合检索** or send `"organization_retrieval_mode":"hybrid"` to combine dense and BM25 rankings for a pinned release. The organization overlay passes the same settings to the BFF and native worker. A release with an exact prepared query vector can run hybrid search offline if reranking is off. A new hybrid query needs the configured query embedding provider. An unprepared hybrid query with that adapter disabled returns HTTP 422.

For an explicitly scoped search on a prepared candidate-navigation release, the initial budget is up to 24 lexical and 24 dense candidates, with 12 of the dense slots allocated to graph candidates when requested. The combined limit stays at 48. Source-window expansion protects the lexical candidates already admitted to this pool. The receipt identifies the raw lexical candidates, the adjusted lexical channel, the dense channel and the fused list. Check those fields before evaluating a model rerank or a shorter response page.

Standalone navigation labels, decorative separators, unit-only captions and complete EDGAR exhibit registration labels do not consume dense slots when the verified scope contains substantive text. They remain available in BM25 and in original readback. Numeric fragments and substantive footnotes remain eligible. The receipt reports exclusions when applied. Workers verify the new candidate receipt once per unchanged source revision without changing the published vectors.

New complete parsed table windows use an explicit lead-in from the original text when present. Their source locators, row text, period headers and linked notes remain available for readback. Published embeddings keep their original inputs. To apply the new context to an existing table window, publish the updated input with its matching vector and reuse vectors for byte-identical inputs.

| Private setting | Effect |
| --- | --- |
| `FINSIGHT_ORGANIZATION_DEFAULT_RETRIEVAL` | `bm25` by default in the public organization profile. Set `hybrid` to make requests without an explicit mode use the pinned hybrid release. |
| `FINSIGHT_ORGANIZATION_QUERY_EMBEDDING=qwen` | Enables an external embedding for a new query on a frozen release. The release pins `text-embedding-v4` or `qwen3.7-text-embedding`, 1,024 dimensions. |
| `FINSIGHT_ORGANIZATION_RERANK=qwen` | Enables external reranking on complete chunk releases with a published candidate navigation index. Plain text uploads use the text projection and local fusion. |
| `FINSIGHT_ORGANIZATION_RERANK_MODEL` | Supports `qwen3-rerank` (default) and `qwen3.7-text-rerank`. |
| `QWEN_API_KEY` | Your deployment's DashScope credential for the selected adapters. The embedding service receives the query. The reranking service receives the query and authorized candidate passages. |

Set only the desired switches in the private `.env`, then apply them with `fin up -d`. The query and reranking adapters record usage and stop on failed or unknown requests. Reranking supports up to 48 authorized candidates per request. Expanding a corpus, uploading a file or installing the overlay does not automatically embed it.

With verified SEC catalog identity in an explicitly scoped search, reranking receives the verified filing context and the exact passage instead of its stored embedding prefix. The catalog reporting date applies to the filing. Each value's period still comes from the passage or table. The `qwen3.7-text-rerank` option also receives an evidence-ranking instruction. Updated passages and instructions have separate cache entries from earlier requests.

## Publish a release

Follow this procedure when you need a reusable vector index. To search the original text of a prepared execution first, use the [BM25 walkthrough](#search-your-own-documents-with-bm25).

1. In the organization project, create a research input sheet with a cutoff and the published sources. Select **准备执行** to bind this sheet. This prepares an execution without starting a model run. Record the project, draft and execution UUIDs and the draft's `manifest_digest`. The workbench research-draft API exposes the stored digest.
2. Export the authorized inputs through the native worker. The operator CLI rechecks the Java grant and original content. In the following commands replace `EXECUTION_UUID`, `sha256:DIGEST`, `ORG_UUID` and `RELEASE_UUID` with actual values. Choose a new release UUID and a fresh input file for each publication.

   ```sh
   fin exec langgraph-api mkdir -p /app/state/index-inputs/EXECUTION_UUID
   fin exec langgraph-api python -m sec_agent.research_foundation.organization_index_cli export --execution EXECUTION_UUID --manifest-digest sha256:DIGEST --inputs /app/state/index-inputs/EXECUTION_UUID/inputs.jsonl
   fin cp langgraph-api:/app/state/index-inputs/EXECUTION_UUID/inputs.jsonl ./.secrets/EXECUTION_UUID-inputs.jsonl
   ```

   Keep the exported inputs and embedding job output in the ignored private directory. The export contains original text, node IDs and SHA-256 digests. Each complete source chunk preserves its embedding context.

3. **Supply document vectors for hybrid search.** The organization CLI can read this exact export and run the same corpus embedding job as the library SQLite indexer. The default command below validates the original bindings, lists missing vectors and maximum provider requests, and saves `audit/TokenBudgetBasis.json`. The plan runs without a key or external calls.

   ```sh
   fin exec langgraph-api python -m sec_agent.research_foundation.organization_index_cli embed --execution EXECUTION_UUID --manifest-digest sha256:DIGEST --inputs /app/state/index-inputs/EXECUTION_UUID/inputs.jsonl --model text-embedding-v4
   ```

   To purchase corpus embedding, provide your own `QWEN_API_KEY`; review the model, text volume, provider pricing and plan. Run the same command with `--execute --max-requests N` only if you authorize sending the exported passages and approve that maximum request count. The count limits requests rather than currency. The local job ledger retains provider usage or unknown usage and blocks automatic resubmission of failed requests. Creating a `STOP` file in the printed job directory stops further dispatch and lets in-flight requests finish. A completed job prints the path to row-ordered `vectors.npy` and the audit directory is under the printed job path. Use that vector path with `publish` below.

   You can also use your own embedding job. Embed each exact `text` field in file order with one supported model and save a numeric NumPy matrix of shape `(number of lines, 1024)`. Retain the model, source digests, row order and job receipts. The release records operator-supplied provenance. For offline hybrid queries you can optionally supply a private JSON object mapping each exact query to its 1,024-dimensional vector from the same model.

   ```sh
   fin cp ./.secrets/EXECUTION_UUID-vectors.npy langgraph-api:/app/state/index-inputs/EXECUTION_UUID/vectors.npy
   fin exec langgraph-api python -m sec_agent.research_foundation.organization_index_cli publish --execution EXECUTION_UUID --manifest-digest sha256:DIGEST --inputs /app/state/index-inputs/EXECUTION_UUID/inputs.jsonl --vectors /app/state/index-inputs/EXECUTION_UUID/vectors.npy --model text-embedding-v4 --provenance YOUR_EMBEDDING_JOB_ID --release RELEASE_UUID
   fin exec langgraph-api python -m sec_agent.research_foundation.organization_index_cli check --organization ORG_UUID --release RELEASE_UUID
   ```

   Add `--query-vectors /app/state/index-inputs/EXECUTION_UUID/queries.json` to `publish` if you supplied offline queries. Publication checks current input IDs, text and digests, validates and normalizes the vectors, writes BM25 postings and seals the manifest. The check reads and verifies release files, their shapes, digests and unit vectors. Complete chunk releases also have `navigation.sqlite`. A partial or existing release directory is preserved and a new release needs a new UUID.

4. **Register the new release as a project manager.** With the project manager signed in, use the same-origin BFF endpoint below. Registration checks the original input sheet, source versions and current permissions before Java stores the release contract. Reconcile an unknown result with the GET endpoint. For example, in the HTTPS workbench's browser console:

   ```javascript
   const path = '/api/v1/asset-workspace/organization-projects/PROJECT_UUID/research-drafts/DRAFT_UUID/retrieval-releases/RELEASE_UUID'
   const submitted = await fetch(path + '/register', { method: 'POST', headers: { 'x-workbench-request': '1' } })
   console.log(submitted.status)
   console.log(await (await fetch(path + '/registration')).json())
   ```

5. Create a **new** organization input sheet, select the registered **检索版本** and save it. Prepare the new execution. Its manifest pins the release ID, index and matrix digests, model, dimensions and projection. Select the retrieval mode in the workbench or include it in the authenticated search body above. Inspect the returned source readback, `retrieval.mode`, `lexical_source`, `provider_calls` and, for hybrid searches, the query embedding and optional rerank receipts.

BFF and native both use `/app/state/organization-indexes/<organization>/releases/<release>/` on the same writable volume. Keep the index manifests and matrix immutable. Ranking caches, query receipts and verification locks require writable storage. Back up this volume together with its Java registration database and corresponding organization publications. Never publish private input/vector files in the source repository.
