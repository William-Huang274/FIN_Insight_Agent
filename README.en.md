<h1 align="center"><img src="docs/public/images/mark.svg" width="38" alt=""> FinSight</h1>
<p align="center"><strong>An AI agent workspace for financial research</strong><br>Pick up your research where you left off.</p>
<p align="center"><a href="README.md">简体中文</a> · <b>English</b>　｜　<a href="#quick-start">Quick start</a> · <a href="docs/README.md">Docs</a> · <a href="https://github.com/William-Huang274/FIN_Insight_Agent/releases">Releases</a> · <a href="https://github.com/William-Huang274/FIN_Insight_Agent/issues">Issues</a></p>

**FinSight** is a self-hosted workbench for financial research. It brings together AI chat, document search and Q&A (RAG), multi-agent research, financial data and Excel modeling.

If you've used Codex to pick up an existing codebase, the idea will feel familiar. Open a research project and give an agent access to your files, assumptions and past work. Inspect the sources, change direction mid-run and decide which changes to keep.

> Revenue rose 20%. Why did operating cash flow fall?

![An analyst asks about cash flow. The agent checks the prior note and financial statements. The analyst asks for one more check before revising the forecast.](docs/public/images/en/agent.jpg)

*The workbench is running with an illustrative conversation, a fictional manufacturer and a sample compute project. A separate public example below lets you reproduce the calculations yourself.*

<!-- Product walkthrough goes here after review. Keep the static preview. -->

[AI agents](#working-with-agents) · [Knowledge and memory](#knowledge-and-memory) · [Financial analysis](#financial-analysis) · [Modeling](#modeling-and-validation) · [Deliverables](#research-deliverables) · [Example](#worked-example) · [Deployment](#deployment-and-operations) · [Architecture](#architecture)

## Working with agents

### Start with a question

Bring a disclosure, meeting notes or a spreadsheet to a project. Ask a quick question or let an agent gather evidence, run calculations and write up what it finds. Follow progress in the conversation. Expand an action to inspect the request and the result.

| What's on your desk? | Try asking |
| --- | --- |
| An announcement before the market opens | “Compare this release with management's previous guidance. Which numbers changed?” |
| A list of new orders | “Do any of these contracts already count toward the announced capacity plan?” |
| A spreadsheet you inherited | “Find last quarter's workbook. Which formulas depend on unit sales? Leave the file unchanged for now.” |
| Tomorrow's investment meeting | “Put our two biggest disagreements on one page, with the evidence on each side.” |

### Change course while the agent works

In the example above, receivables are growing faster than revenue. You want to check when customers paid. Add **“Check collections in July before we change the forecast.”** The agent can use the work it has already completed. If it has finished, send a follow-up.

Select **Source** beside a claim to read the saved passage and inspect the version behind it. Decide for yourself how much the interim report tells you about customer payment terms.

![The source viewer pairs a claim about receivables with a specific passage in the interim report.](docs/public/images/en/proof.jpg)

<!-- Show an intervention and a source check here after review. -->

### Share a larger question across agents

Could expansion put the company under financial pressure? Investigate orders, capital spending and financing separately. A lead agent brings the findings and citations together so you can review gaps and conflicting evidence.

| Workflow | Good for | Your controls |
| --- | --- | --- |
| Chat | Finding a file, checking a number or asking a follow-up | Attachments, history scope and workbook access |
| Deep research | Gathering evidence from multiple sources, calculating and writing | Question, information cutoff, model and budget |
| Multi-agent research | Assigning topics, reviewing a draft and combining findings | Roles, sources and the final decision |

Available workflows depend on deployment and permissions. [Research service setup](deploy/agent_server/README.md) · [How an investigation runs](docs/public/architecture.en.md)

## Knowledge and memory

### Ask questions about your own documents

Organize reports, filings, research notes and industry material that you have permission to use. Search by keyword or use a configured vector index. Open the underlying text, tables and section headings, then ask a question about the selected material. Add a note when you archive a file so the next reader knows why it matters.

![The library displays the original sections and tables next to an index of reports and announcements.](docs/public/images/en/kb.jpg)

### What were we worried about three months ago?

Save an assumption, an objection or a question to revisit. Each excerpt can retain its origin, tags and your own notes. Choose which items future conversations may retrieve and which to keep for reference only. Check the usage history to see what was actually retrieved.

![Project memory shows the collection assumption, a competing view, follow-up status and permission to recall each item.](docs/public/images/en/review.jpg)

Retrieval depends on access rights, document versions and reuse settings. Allowing recall makes an item eligible. Whether it comes up depends on the question. [Set up retrieval](docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup) · [History and access, in Chinese](docs/public/research-history.zh-CN.md)

## Financial analysis

### Compare peers on the same reporting basis

First-half operating cash flow at Equipment A fell from CNY 80 million to 60 million. At Equipment B it rose from 65 million to 74 million. Before assuming an industry-wide slowdown, check whether the two companies serve different customers or collect payments on different terms.

Switch between companies and financial statements, align reporting periods and units, then chart a line item or send it to a workbook.

![Two sample manufacturers, four comparable six-month periods, a cash flow statement and a chart of operating cash flow.](docs/public/images/en/plot.jpg)

| Question | Where to look |
| --- | --- |
| Do two figures dated June 30 cover the same period? | Inspect start and end dates. Distinguish a quarter, six months and a closing balance. |
| How was a metric calculated? | Check the reported line, normalized field and formula. |
| Which company broke from the trend? | Select peers and chart the same measure over time. |
| Can I review holdings and price changes? | Check the filing dates and coverage of your configured holdings and market data sources. |

You can apply these methods across markets. Actual coverage depends on your sources, access and history. The illustration uses CNY figures from a teaching dataset. A fresh install does not include a global market database.

[Data sources and deployment](docs/public/quickstart.en.md) · [Financial fields, in Chinese](docs/public/financial-fields.zh-CN.md) · [Period calculations, in Chinese](docs/public/period-analysis.zh-CN.md)

## Modeling and validation

### Start with an existing Excel workbook

Import the file and preserve the baseline. Edit the assumptions yourself or authorize an agent to locate a workbook, inspect its formulas, propose a change and run a trial on a separate copy. Check which cells it actually read and whether the revision makes business sense.

### Change one assumption and follow the impact

In this training model for a compute facility, billable utilization starts at 68%. Try 50% and 80% and compare revenue and cash flow across sheets. Even at 80%, the cash deficit is about $8.08 million. That gives you a question for the next call. Which combination of power costs, pricing and payment terms could close the gap?

![Scenario analysis compares each utilization case with the baseline and identifies the exact input cell that changed.](docs/public/images/en/inputs.jpg)

<!-- The scenario clip will follow review of the stills. -->

### How do you know a revision helped?

Score both versions against the same actuals over the same periods. Check the worst misses as well as the average and verify which inputs were available on each forecast date. Save the strongest argument for each version and agree on a test for the next disclosure.

[Spreadsheet compatibility, in Chinese](docs/public/analyst-sheets.zh-CN.md) · [Model review walkthrough](docs/public/tour.en.md#model-review) · [Reproduce a comparison](#worked-example)

## Research deliverables

### Build industry coverage before you have a model

Connect companies, products and technologies to the same project. The overview keeps open assignments, workbooks, notes and recent outputs together. Return to the question that was still unresolved when you left.

![An industry project with an open assignment, notes, a workbook, recent work and questions to review.](docs/public/images/en/sector-home.jpg)

### Turn the work into a one-page brief

Does a new TPU order mean fewer orders for GPUs? Separate a purchase plan from a signed contract and a live deployment. Spell out what each can establish and leave the strongest objection on the slide for discussion.

![An editable briefing slide distinguishes a plan, a commitment and a deployed workload.](docs/public/images/en/sector-deck.jpg)

- **Working papers** live in folders. Add tables, images and references to a document and retain its revisions.
- **Tracking and review** keeps a view, a counterargument and the conditions for revisiting it together.
- **Delivery** supports Word, Excel and PowerPoint exports. Package files from an assignment with a handoff checklist and a version manifest.

[Illustrated analyst workflow](docs/public/tour.en.md) · [Office tools, in Chinese](docs/public/analyst-workspace.zh-CN.md)

## Worked example

### Would you adopt this revision to an Amazon forecast?

An analyst changes the weight of a payables adjustment. The revision wins four of seven quarters. Which version would you use if underestimating a large cash shortfall were your biggest concern?

![The formula inspector shows the cell references, quarters and filing identifiers behind the revised forecast.](docs/public/images/en/trace.jpg)

| Seven-quarter replay · USD millions | Original G | Revised G |
| --- | ---: | ---: |
| Mean absolute error | 5,489.21 | **5,313.68** |
| Largest quarterly absolute error | **21,199.50** | 21,872.00 |

The decision depends on which errors matter most to you. The repository includes the inputs for 13 quarters, the formulas and a replay script. Seven scored observations tell you how these variants performed on this sample. They cannot establish future accuracy.

From the repository root, run `python examples/amazon-cash/replay.py` offline. In the local workbench, choose **Get started · Example and setup → Open Amazon example** to create a personal copy.

[Inputs and filing IDs](examples/amazon-cash/quarters.csv) · [Workbook walkthrough](examples/amazon-cash/README.en.md) · [Live session evidence, failures and limitations](docs/public/research-verification.en.md)

## Quick start

For a fresh install, use Git, Python 3.10+ and Docker Compose. Allow at least 12 GB on each drive used for the checkout and Docker data as a starting point. On an existing installation, keep your data and secrets and skip initialization.

```sh
git clone --depth 1 https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Open [the local workbench in English](http://127.0.0.1:8765/workspace/projects?lang=en) or [简体中文](http://127.0.0.1:8765/workspace/projects?lang=zh-CN). Create a project, edit documents and explore the example workbook without a model key. Save changes before switching languages.

## Deployment and operations

### Connect your models

In **Models & budget → API connections**, manage language models, embedding models and rerankers separately. Check the provider URL and network route. Depending on the service, you can test connectivity, measure latency, inspect vector dimensions and check the provider balance. The local budget is a separate control.

![The API connections page separates chat, embedding and reranking services.](docs/public/images/en/providers.jpg)

| To use | Prepare |
| --- | --- |
| Live agent research | [Native service, LangSmith credentials and model budget](docs/public/quickstart.en.md#connect-model-execution) |
| Retrieval over your files | [Access, published versions and keyword or vector indexes](docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup) |
| Team projects | [Identity service, HTTPS and project roles](apps/workbench/README.md) |
| Maintenance and migration | Backups of the database, document storage, matching secrets and deployment configuration |

Self-hosted software can still send authorized material to external providers and incur charges. Review data scope and budgets before starting. Private notes, past conversations and commercial data subscriptions are excluded from the base installation.

[Installation and troubleshooting](docs/public/quickstart.en.md) · [Model access, in Chinese](docs/public/model-access.zh-CN.md) · [Organization retrieval](deploy/organization/README.md)

## Architecture

```mermaid
flowchart TB
  UI["Research workbench · React / TypeScript"] --> API["Python API"]
  API --> Auth["Project access and source versions · Java"]
  Auth --> DB[(PostgreSQL)]
  API --> Agent["Research runtime · LangGraph"]
  Agent --> Tools["Retrieval, financial tools and workbooks"]
  Agent --> Tasks["Delegation and review"]
  Agent --> State["Checkpoints and queues"]
```

[Architecture](docs/public/architecture.en.md) · [Data governance, in Chinese](docs/public/tool-data-governance.zh-CN.md) · [Contract tests](tests/contracts/) · [Contributing](AGENTS.md)

Have a research workflow you'd like to see supported? [Open an issue](https://github.com/William-Huang274/FIN_Insight_Agent/issues) with the task, a redacted example and what you expected. Keep credentials, client data and private workbooks out of public issues.
