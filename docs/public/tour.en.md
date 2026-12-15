# FinSight — Financial Research Workbench

**Trace the evidence. Test your assumptions.**

[Home](../../README.en.md) · [中文](tour.zh-CN.md) · [Industry briefing](#industry-briefing) · [Model review](#model-review) · [Run locally](#run-locally) · [Technical report](../../docs/public/research-verification.en.md) · [Docs](../../docs/README.md)

Why did we reject that forecast last quarter? If a new filing changes our view, which assumptions, charts and paragraphs need to change with it?

FinSight is a self-hosted workbench for analysts. Keep filings, editable workbooks, dissenting views and deliverables in one project. Give an agent access to selected research, redirect it mid-run and inspect the source version behind an answer. Reopen that decision when the next disclosure arrives.

[![In the presentation editor, an analyst explains why two capacity announcements cannot be added together.](../../docs/public/images/en/sector-deck.jpg)](../../docs/public/analyst-workspace.zh-CN.md)

| Your assignment | Start here | What you keep |
| --- | --- | --- |
| Brief the team on a new supplier announcement | [Prepare a one-page note](#industry-briefing) | The evidence, a counterargument and a test for next quarter |
| Review a proposed formula change | [Replay seven Amazon quarters](#model-review) | Two comparisons, quarterly misses and a decision |
| Try it on your own machine | [Run locally](#run-locally) | A key-free example, editable workbook and optional native agent |
| Evaluate integration | [Inspect the architecture](#system-design) | Access boundaries, retrieval, execution and version checks |

## Industry briefing

### A question on Monday, a one-page note on Tuesday

> A customer is buying more TPUs. Is its incumbent GPU supplier losing business?

These screenshots illustrate an analyst’s workflow using an existing project. The training scenario is fictional. Its screenshots show the English interface. The base installation lets you create a project of your own.

Create a thematic assignment under the work plan. Specify who needs the answer, when it is due and what would make it useful. Ask for a conclusion, the strongest competing explanation and a condition that could change the view. Connect the work to the customer, supplier and technology so a colleague can find it from any of those starting points.

![The assignment records the research question and tracks progress on a delivery checklist](../../docs/public/images/en/sector-work.jpg)

### Separate two claims before weighing the evidence

Attach each disclosure to the relevant section. Keep its publication date, version and source location. A procurement ceiling and a signed capacity agreement can overlap. Check the units and scope before combining them.

| Question | Evidence to seek | What remains open |
| --- | --- | --- |
| Are new jobs running on TPUs? | A customer names a workload and a deployment date | How much of the planned capacity is live? |
| Have existing workloads moved away from GPUs? | The customer confirms migration and comparable usage falls for the same job | Could both suppliers be growing as demand rises? |

Record the competing explanation as a disagreement. Leave the status open when the evidence is inconclusive. Save the next verification step alongside the view so another analyst can pick it up.

![A saved review item explains how overlapping announcements can lead to double counting](../../docs/public/images/en/sector-claim.jpg)

### A short brief for the meeting

> **View** — The customer has expanded its options. Procurement alone leaves workload migration unproven.
>
> **Counterargument** — Growing total demand could support larger orders for both suppliers.
>
> **Next check** — Identify a workload the customer confirms it moved. Compare usage on the original platform over the same period before revising displacement risk.

Turn selected sections into a draft, check the nearby citations, and revise a paragraph before exporting to Word. Put the two disclosures side by side in PowerPoint. Include the source workbook if the recipient needs to change assumptions or recalculate.

### Six weeks later, another announcement arrives

Find the prior view by question and start a follow-up from its saved version. Keep the original test. If the announcement only changes planned capacity, update that observation and leave migration open.

![The project overview collects open work, a briefing, notes and a model](../../docs/public/images/en/sector-home.jpg)

Project records, summaries authorized for AI reuse and actual tool reads are separate. Sharing a summary does not automatically grant access to the underlying workbook. [Project workflow, in Chinese](../../docs/public/analyst-workspace.zh-CN.md)

## Model review

### Would you accept a 3.2% drop in average error?

[![Average error improves while the metric that penalizes large misses goes up](../../docs/public/images/en/briefing.jpg)](../../examples/amazon-cash/README.en.md)

You cover Amazon’s expansion spending. The model estimates consolidated operating cash flow less gross cash purchases of property and equipment. This measure cannot isolate returns on AI spending. A colleague proposes two changes.

| Trial | Change | Mean absolute error in USD millions |
| --- | --- | ---: |
| D | Replace a spending trend with the trailing four-quarter mean | 5,350.43 → 12,110.25 |
| G | Halve the weight on the payables adjustment | 5,489.21 → 5,313.68 |

Compare each trial with its own baseline. D performs worse. G improves four of seven quarters. Would you choose G if you were responsible for funding risk?

### Change the criterion while the agent works

In a recorded DeepSeek Flash run on a fresh installation, the analyst created the built-in example and granted workbook access. The prompt asked for a review without edits. It included no cell addresses or scores. The agent located the workbook, diagnosed historical errors and read the formulas.

The analyst then asked about the worst cash shortfall while the run was in progress.

[Original DeepSeek Flash session with the mid-run instruction (Chinese)](../../docs/public/images/amazon-steering.png)

Mean absolute error improved, but the metric that penalizes larger errors rose. Inspect the worst quarter separately.

| Trial G · USD millions, lower is better | Original | Revised |
| --- | ---: | ---: |
| Mean absolute error | 5,489.21 | 5,313.68 |
| Root mean square error | 8,701.60 | 8,800.70 |
| Absolute error in 2026 Q3 | 21,199.50 | 21,872.00 |

![The cash flow calculation in N5 traces to two source inputs with the same quarter, unit and accession number.](../../docs/public/images/en/filing.jpg)

### Follow the recommendation to three cells

The agent favored original G. Open the **Matching values** shortcut and check version 1 of the Cash sheet. Actual N5 was −34,837, original N7 was −13,637.5 and revised N9 was −12,965 in USD millions.

- The original underestimated the shortfall by 21,199.5. The revision missed by 21,872. The additional miss was **$672.5 million**.
- Keep the revision as a candidate if routine absolute error matters most. For a team unwilling to accept a larger single-quarter miss, this replay favors the original.
- Freeze the next forecast and scoring criteria before the next disclosure. Seven errors cannot establish a reliable tail probability.

**Reproduction scope.** The agent read 13 prepared quarterly inputs. It did not collect all underlying filings. Python and the workbook engine can reproduce the arithmetic. Model responses vary. Earlier runs included a failed extra calculator check and a mix-up between baselines. [Technical report and failure cases](../../docs/public/research-verification.en.md) · [Inputs and filing identifiers](../../examples/amazon-cash/quarters.csv) · [Excel and walkthrough](../../examples/amazon-cash/README.en.md)

## System design

| Decision | Analyst | System and agent |
| --- | --- | --- |
| Set scope | Select the project, evidence cutoff and budget | Search authorized material and record reads. Accept changes in direction mid-run |
| Verify a number | Check periods, units, formulas and baseline | The workbook engine evaluates cells. The agent explains errors and alternatives |
| Reuse prior work | Choose which summaries to share and which sources to revisit | Preserve revisions and exact source spans where available. Equal values offer navigation hints |
| Adopt or deliver | Review dissent, edit and decide | Keep cited versions with drafts. Surface missing revisions |

The Amazon example uses **one conversation**. An optional three-stage workflow requires organization funding and compatible models. The lead can consult authorized project history. An independent reviewer starts without that history or the lead draft. A final reviewer compares both saved versions and preserves disagreements. Private assumptions that cannot be checked publicly should remain open.

Background execution records each stage. Pausing future dispatches leaves submitted calls intact. If dispatch status is uncertain, review the existing session and billing record before considering another request. [Research methods](../../examples/skills/source-comparison/SKILL.md) · [Organization setup](../../apps/workbench/README.md)

### How a claim gets back to a source

```mermaid
flowchart LR
    A[Research question] --> B[Project permissions]
    B --> C[Research session]
    C --> D[Retrieve permitted documents]
    C --> E[Read a workbook revision]
    D --> F[Source span and location]
    E --> G[Cells and calculation record]
    F --> H[Answer or draft]
    G --> H
    H --> I[Analyst review]
    I --> J[Next disclosure]
```

React and TypeScript present the workspace. The Python API coordinates reads. Java and PostgreSQL manage project access and document versions. Native sessions run through LangGraph Agent Server. Opening a reference checks access and the saved version again.

Project directory lookup, keyword search and organization retrieval cover different material. Start with a file you can use. Check that you can find the passage before adding an index or reranker. For financial series, check cumulative versus quarterly periods, units and filing revisions. [Architecture](../../docs/public/architecture.en.md) · [Retrieval setup](../../docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup) · [Regression contracts](../../tests/contracts/)

## Run locally

The base installation excludes private history, a populated financial database and prebuilt vector indexes. The industry walkthrough illustrates a populated project. **Amazon** is the built-in example you can open in a blank workspace.

### 1 · Recompute offline

Use Git and Python 3.10 or later. After cloning, the replay needs only the Python standard library. No API key is required.

```sh
git clone https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

### 2 · Open the editable workbook

Start Docker with Compose. Run these commands from the repository root. Preflight creates and removes a temporary network. Skip initialization on an existing deployment and preserve the existing database and keys. [Storage and subnet troubleshooting](../../docs/public/quickstart.en.md)

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Open [Projects](http://127.0.0.1:8765/workspace/projects?lang=en). Choose **Get started · Example and setup → Open Amazon example**. Select cells in rows 7 and 9 to inspect the formulas and compare rows 18 and 19. No model calls are needed.

![The four forecasts and the seven evaluation quarters](../../docs/public/images/en/formula.jpg)

### 3 · Ask the agent to locate the workbook

Follow the [native service setup](../../docs/public/quickstart.en.md). Configure LangSmith and add a personal DeepSeek key in the UI. Start a project conversation and allow workbook access. This also permits saving review copies. Authorized content goes to the provider and charges may apply.

> Find the Amazon workbook in this project. Compare mean absolute error for the two formula revisions without modifying the file.

After the search, use **Additional instructions** to ask about the largest shortfall. If the answer has already arrived, send a follow-up. [See the complete example](../../examples/amazon-cash/README.en.md).

[Quickstart](../../docs/public/quickstart.en.md) · [Team deployment](../../apps/workbench/README.md) · [Documentation](../../docs/README.md)
