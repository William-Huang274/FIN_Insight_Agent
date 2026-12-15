# Installation and use

Open [Projects in English](http://127.0.0.1:8765/workspace/projects?lang=en) or [in Chinese](http://127.0.0.1:8765/workspace/projects?lang=zh-CN) after startup. On the first visit the workbench follows the browser’s first supported language. Save your work before switching languages at the bottom of the sidebar. Switching reloads the page and saves the preference in this browser. It leaves your files, conversations and source text intact. Provider responses and some server notices may still use their original language.

Open a personal project from the sidebar to see its research desk. Expand the project to resume a conversation or select the adjacent plus sign to start one. The plus sign inside the composer lets you inspect and attach specific versions of saved excerpts, questions and scenarios. Review each turn's public actions and open available source records inline. Older actions with ambiguous ownership remain separate. The [project guide in Chinese](project-work.zh-CN.md) covers access, versions and the cash coverage calculation.

The report-session workbench opens on a regional market monitor. Quotes may be delayed. Check each source, time and unit. In the knowledge library, open a public document beside a personal project file and select an underlined amount to locate matching text. Verify the period and units before using a match. See the [workbench guide](../../apps/workbench/README.md) for data sources, component attribution and local review settings.

Install Python 3.10 or later and Docker Compose. From the repository root, run:

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Before building, preflight reports free space and creates then removes an empty Docker bridge. Check remote hosts and unrecognized Desktop disk locations manually. Allow at least 12 GB on each drive as a starting point. Image and cache sizes vary. Resolve errors before continuing, including less than 6 GB free. Preserve an existing .env and skip initialization on subsequent starts.

For all predefined address pools have been fully subnetted, inspect host routes, VPNs and Docker networks first. Choose a free private range and replace the example below. On Linux or macOS use export FINSIGHT_DOCKER_SUBNET=10.248.79.0/24. Keep this environment setting and append -f deploy/network-subnet.yaml after the other Compose files on every subsequent invocation.

```powershell
$env:FINSIGHT_DOCKER_SUBNET = "10.248.79.0/24"
python scripts/deployment/preflight.py
# Only on the first installation
python scripts/deployment/initialize.py
docker compose -f compose.yaml -f deploy/network-subnet.yaml up -d --build --wait
```

Open [Projects](http://127.0.0.1:8765/workspace/projects?lang=en) to create a project. The default listener is on loopback. Keep the generated secrets with the database and storage backups.

On the project home page, open **My research** to organize subjects, **Work plan** for assignments, **Files & reports** to edit deliverables, or **Tracking & review** to compare forecasts with actuals. Use **Package for delivery** in an assignment to download selected Office files, an editable handoff list and a version manifest in a local ZIP. See the [analyst workflow](analyst-workspace.zh-CN.md) and [spreadsheet and Excel compatibility notes](analyst-sheets.zh-CN.md) in Chinese.

## Recovering a browser session

If model or budget lookup is temporarily unavailable, keep the tab open. A visible tab retries the read with increasing delays of up to one minute. Select **Recheck budget** to check immediately. This preserves the draft and never replays a message, research run or settings change. For an explicit access denial, check the account and project.

Leave the tab open during a connection problem. The workspace checks the session again and covers private content if it cannot confirm the account. A failed request does not automatically resend a message or restart research.

If sign-in has expired, sign in to the same account in a new tab and return to the original tab. The original tab can recover unsent chat and new research drafts, including pending local files. Save important work separately. Reloading, closing, signing out or switching accounts can discard these buffers. Other forms may need to be filled in again. After an account switch, enter the new workspace explicitly. The identity provider still enforces its own expiry and revocation rules.

For web evidence, the publisher link opens the live site when a verified public address is available. Use the saved passage to check what the agent actually read.

## Connect model execution

For a single local user, skip to **Start native research**. Multi-user sign-in requires uv and Docker Compose 2.24.4 or later.

For a multi-user deployment, initialize the local identity provider and start the HTTPS profile. Trust the generated `.secrets/identity/tls/ca.pem` on your local browser and open the [HTTPS workspace](https://localhost:18866/workspace). Users can register their own accounts and manage their identity profile. Organization and project roles govern access to shared material.

```sh
uv run --locked --extra workbench-auth python scripts/deployment/initialize_identity.py
docker compose --env-file .env --env-file .secrets/identity/identity.env -f compose.yaml -f deploy/identity/compose.identity.yaml up -d --build --wait
```

**Start native research.** Set `LANGSMITH_API_KEY` in the private deployment `.env`. Save an official DeepSeek connection under **Account & settings → API connections** and confirm **For personal research**, or use **Personal model key**. Optional HTTPS base URLs and a server proxy can be set with `FINSIGHT_PROVIDER_ENDPOINTS` and `FINSIGHT_MODEL_HTTPS_PROXY` in the private deployment environment. Personal chat trials, vector comparisons and reranking tests bill the selected provider directly. They do not switch the published retrieval index. See [provider connections and limits (Chinese)](model-access.zh-CN.md). For a single local user, run the following command.

```sh
docker compose -f compose.yaml -f deploy/agent_server/compose.native.yaml up -d --build
```

**If sign-in is enabled**, use the combined command below and open **New research** from the HTTPS workbench. Keep the same environment files, overlays and Compose project on subsequent starts.

```sh
docker compose --env-file .env --env-file .secrets/identity/identity.env -f compose.yaml -f deploy/agent_server/compose.native.yaml -f deploy/identity/compose.identity.yaml up -d --build --wait
```

For a single local user, open a [research session](http://127.0.0.1:8765/workspace/session). Select the model and research mode, enter the question and attach any documents. Save a draft to inspect the inputs before starting a paid run. Ordinary research uses one investigator followed by independent review. Deep research can delegate topics and consolidate their evidence. Available choices depend on the enabled execution service. Personal credentials belong to the signed-in user.

Attachments in a research session supply that session. For reusable material, upload to the project library, confirm its text is searchable and publish the selected file version for use by an authorized organization project. Embedding, reranking and external data APIs require your own services or credentials. See the [deployment guide](../../deploy/agent_server/README.md).

For an organization execution with GPT-6.2 Sol high as lead and DeepSeek Flash as investigator, provision the two organization credentials and fund the execution before selecting the combination in its draft. The [organization model profile setup](../../apps/workbench/README.md#provision-the-optional-organization-model-combination) includes the settings generator, budget authorization and deployment check.

Configure external data access in the private `.env`. SEC EDGAR uses `SEC_USER_AGENT` or `FINSIGHT_SEC_CONTACT_EMAIL` to identify the requester. Alpha Vantage, OpenDART and HiThink use `ALPHAVANTAGE_API_KEY`, `OPENDART_API_KEY` and `HITHINK_FINANCE_API_KEY` respectively. These settings belong to the deployment. Personal model keys are saved in the signed-in workbench.

For a known public record, an agent can inspect `query_official_research_data` through `discover_source_tools`. The tool accepts official identifiers such as a DOI, NCT number, Treasury CUSIP, EIA plant ID or GitHub release tag and repository. It can also locate SEC Form 13F and N-PORT bulk archives. The response includes the publisher receipt and any publication or historical-vintage limits. Use the original publication for citations and the filing or fund series for individual holdings.

Native Compose can also reuse the `OpenDart` user environment variable or `DART_API_KEY` in the private environment file. `OPENDART_API_KEY` takes precedence when set. Use the tool catalog to find filing types, original archives and attachment options for `search_korean_disclosures`. Archive receipts list the files and hashes for the complete ZIP and give the arguments for reading later text windows.

A matching issuer, filing version and hash can reopen the verified OpenDART ZIP from the same tool instance. Preserve the requested month for EDINET half-year reports. An EDINET E code identifies the issuer, and an S code identifies the filing. When an alternative source is allowed, use the cross-listed issuer's SEC exhibit and retain the actual regulator and filing version.

The official data tool can verify a tagged FCA NSM annual report against its filing history and read the selected ESEF original. It can also read FCA half-year RNS releases, AFM half-year PDFs and ASX Appendix 4D, 4C and 5B. Supply an exact issuer and the requested period or announcement date. The EDINET public-search path reads annual and half-year PDFs, with the interim period verified from the half-year report cover and the fiscal year retained from the directory title.

For structured figures, use SEC `sec_companyfacts` or `read_korean_financial_statements` and check the reporting period, unit, statement scope and filing. TWSE `twse_financial_snapshot` returns raw fields for the current snapshot. Check the matched filing for the unit scale and whether the value is quarterly or cumulative. AKTools provides vendor statement tables for mainland and Hong Kong stocks. For historical as-of use or formal citations, verify the result against the dated original.

For Canadian SEDAR+, give the workbench the issuer name, exact period-end date, and document type. A configured FinancialFilings account supplies English annual and interim financial report PDFs, including separately filed audited annual financial statements. The tool checks the issuer and period in the PDF and uses the provider's catalog label to distinguish original and amended filings. The provider identifiers, official filing number, and revision history have separate verification statuses. Follow the returned locator to read another page from the same PDF.

If the supplier has no matching original annual report, a Canadian issuer's SEC EDGAR Form 40-F can identify the original filing date, and a same-day Form 6-K exhibit can supply the shareholder annual-report PDF. The receipt identifies the SEC exhibit and the SEDAR+ coverage gap independently. Specify “SEDAR+ only” when the Canadian filing identity is required. The alternative provides the original SEC exhibit and any observed SEC amendment records.

Mount the FinancialFilings key as a read-only file at `/run/secrets/financialfilings.key`, or set `FIN_FINANCIALFILINGS_KEY_FILE` to its path. Verified official archive copies take priority. Mount the archive's `manifest.json` and PDFs named by official document ID at `/mnt/finsight-sedar-verified`, or set `FIN_SEDAR_VERIFIED_REPORTS_DIR`. Register the issuer, exact period, submission time, verified date, official document type, and PDF SHA-256. The archive tool receipt includes the official document ID, page locator, and filing number verification status.

## Knowledge base and retrieval setup

Start with keyword retrieval. Enable the identity and native services and apply the [organization retrieval Compose configuration](../../deploy/organization/README.md). Sign in, publish a project document version to an authorized organization space, link it to the project and select it on a research input sheet. Prepare the execution, open **Search this research's materials**, search for a phrase in the file and select **Read original text**. BM25 reads the bound text without external retrieval requests. For a missing search box, check the retrieval overlay and execution preparation. For zero hits, check the selected version and whether its text is searchable. Project text lookup does not cover text inside images or scanned pages.

For hybrid retrieval, export the authorized inputs, prepare document vectors, publish and register the index, then select it on a new sheet. For new query embeddings, set `FINSIGHT_ORGANIZATION_QUERY_EMBEDDING=qwen` and `QWEN_API_KEY` in the private deployment environment. Complete chunk releases also support `FINSIGHT_ORGANIZATION_RERANK=qwen`. Apply these settings with the guide's `fin up -d` command. Embeddings send input text to the provider; reranking sends the query and authorized candidates. These operations may incur fees. Uploading a file does not itself purchase embeddings. [Index publication commands](../../deploy/organization/README.md#publish-a-release)

## Quick checks

Run the following from the repository root with uv and Python 3.11 (the version used in public CI).

```sh
uv sync --locked --extra agent-runtime --extra workbench-auth --extra workbench-delivery
uv run --no-sync python -m scripts.dev.verify_public_checkout
```

Expect `Workbench HTTP smoke check passed.` The local test client checks health and verifies that readiness returns 503 for an unconfigured app. This check needs neither a running Docker stack nor model credentials.

To create synthetic exports, add `--output-directory .local/sample-report` using a new directory. To build the frontend, run `npm ci` followed by `npm run build` in `apps/workbench/frontend`. These checks do not contact a paid model.

Keep older fingerprinted JavaScript and CSS bundles available and never replace one with different bytes under the same name. Browsers can reuse these public files for up to a year. Install new bundles before switching the HTML entry point. Project listings check current access on every request and can reuse a thread and fixed revision within that request.

## What a fresh install includes

Start with the [seven-quarter replay](../../examples/amazon-cash/README.en.md) to check the formulas. Default Compose provides a local project and editing workspace. Private conversations, securities databases, vector indexes and model funding are not bundled. Live agent work requires native services and your own credentials. Before running tool contracts, run `npm ci`, `npm run build` and `npm run build:workbook` in the frontend directory.

If Docker reports `all predefined address pools have been fully subnetted`, check Docker networks and VPN routes. Choose an unused private subnet in a deployment-specific Compose override for the default network. Keep using the same files on restart. This does not require removing other projects' volumes.
