<p align="center">
  <img src="docs/public/images/en/finsight.svg" alt="FinSight · AI for equity research. Pick up your research where you left off. The chart compares absolute forecast errors over seven Amazon quarters." width="100%">
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#industry-research">Industry research</a> ·
  <a href="#financial-modeling">Financial modeling</a> ·
  <a href="#working-with-an-agent">AI agents</a> ·
  <a href="#from-analysis-to-delivery">Deliverables</a> ·
  <a href="#deployment-and-development">Deployment</a>
</p>

# FinSight · AI workbench for equity research

**FinSight is a self-hosted workspace for financial analysts.** Keep filings, research notes, Excel models, dissenting views and presentations in one project. Give a research agent access to selected material, ask it to test a change on a copy, then follow its citations back to the source passage or spreadsheet cell.

Earnings are out. Your portfolio manager asks **“Why did we reject that forecast last quarter? Does the new filing change our view?”** Open the workbook you used, the objection you recorded and the test you agreed to run next.

https://github.com/user-attachments/assets/d775127d-a2a2-4db8-93a6-4c6e2ea0f2fb

*One minute in the English workbench. Trace a forecast miss to the underlying Amazon filing, write the decision memo and export a slide for the meeting.*

[Illustrated tour](docs/public/tour.en.md) · [Reproducible example](examples/amazon-cash/README.en.md) · [Verification report](docs/public/research-verification.en.md) · [Installation guide](docs/public/quickstart.en.md) · [Releases](https://github.com/William-Huang274/FIN_Insight_Agent/releases) · [Issues](https://github.com/William-Huang274/FIN_Insight_Agent/issues)

## Quick start

### Replay the case

With Git and Python 3.10 or later, you can run the example in three commands. After cloning, the replay runs offline using only the Python standard library. No API key or Docker required.

```sh
git clone --depth 1 https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

Compare `G` and `G revised` in the last two rows. The revision won four of seven quarters and cut mean absolute error by **3.2%**. In the quarter with the largest shortfall, it missed by an extra **$672.5 million**. Which version would you hand to the treasury team?

### Open the workbook in your browser

For a fresh installation, run the following commands from the repository root with Docker Compose installed. Allow at least 12 GB of free space on each drive used for the checkout and Docker data as a starting point. On an existing installation, preserve your configuration, secrets and data and skip initialization. [Preflight and troubleshooting](docs/public/quickstart.en.md)

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Open [Projects on your machine](http://127.0.0.1:8765/workspace/projects?lang=en). Expand **Get started · Example and setup** and select **Open Amazon example**. This creates a personal workbook the first time you open it. Inspect and change formulas, recalculate results and draft a memo without connecting a model.

![The project picker includes a one-click Amazon workbook with 13 quarters of public inputs.](docs/public/images/en/setup.jpg)

Switch between **English** and **简体中文** at the bottom of the sidebar. Save your edits first. The browser remembers your preference. Project names, source documents and existing research stay in their original language.

| What are you working on? | Start here | Take away |
| --- | --- | --- |
| Picking up coverage of AI infrastructure | [Investigate a new chip order](#industry-research) | A watchlist, a competing explanation and a test for the next disclosure |
| Reviewing an existing Excel model | [Inspect a formula and score its forecasts](#financial-modeling) | A baseline, a candidate revision and a record of the trade-off |
| Delegating part of a review | [Ask an agent to find the model](#working-with-an-agent) | An activity trail, source versions and open questions |
| Preparing for tomorrow's meeting | [Turn the decision into a briefing](#from-analysis-to-delivery) | Editable documents, spreadsheets, slides and a handoff list |

> Both videos show a running workbench. The Amazon workbook ships with the repository. The notes, assignments and slides were prepared for the walkthrough. The chip order and capacity model below are fictional teaching examples.

## Industry research

### Turn an incoming question into a coverage plan

> A customer just placed a larger TPU order. Is its incumbent GPU supplier losing business?

Start in **My research**. Connect the customer, the supplier and the technologies you follow. The project overview puts the current assignment next to the latest note, model and presentation. You can start building coverage long before you have enough data for a forecast.

![An AI infrastructure project with a current assignment, a meeting note, a capacity model and a weekly briefing.](docs/public/images/en/sector-home.jpg)

In **Work plan**, specify who needs the answer, when it is due and what the reader has to decide. Break the work into three checks. Find the announced procurement ceiling, verify what was contracted and identify the workloads the customer has actually deployed.

![The analyst's assignment lists the checks for a one-page brief and links the related work.](docs/public/images/en/sector-work.jpg)

### Decide what each source can establish

Read a public document next to a project file in the library. Keep the publication date, source version and passage with your notes. When you archive a contract, record why you saved it. Months later, a colleague can tell whether to look for a delivery date, a purchase commitment or a payment schedule.

| Source | What you can establish | What to check next |
| --- | --- | --- |
| Expansion plan | A potential ceiling on purchases | Over how many years? |
| Signed order | A committed amount of capacity | Does it already count toward the ceiling? |
| Deployment update | A named workload runs on TPUs | Was it a new job or a migration from GPUs? |

Save the overlap question as a separate item and link it to the assignment. Someone picking up the project later can see why the two announcements should stay separate until their scope is clear.

![A saved observation explains the risk of double counting and links to the assignment and technology.](docs/public/images/en/sector-claim.jpg)

### Write the next test into the brief

The customer has more options for compute. You still need evidence that an existing workload moved. Record the follow-up in **Tracking & review**. Look for comparable usage by the **same customer, for the same workload, over the same period**. When the next disclosure lands, reopen the view and decide whether it holds.

![A briefing slide separates planned capacity, commitments and deployments, with a column for unanswered questions.](docs/public/images/en/sector-deck.jpg)

[Walk through the industry brief](docs/public/tour.en.md#industry-briefing) · [Set up a searchable library](docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup) · [Project history and permissions, in Chinese](docs/public/research-history.zh-CN.md)

## Financial modeling

### Start with the spreadsheet you already use

Import an Excel workbook or reopen a saved version from **Model library**. Keep a baseline and test changes on a copy. Review assumptions, formulas, charts and scenarios against the same cells. For complex files, check your sheets and formulas after import and verify the export in Excel. [Spreadsheet compatibility notes, in Chinese](docs/public/analyst-sheets.zh-CN.md)

![The model library lists the saved Amazon cash forecast alongside its project.](docs/public/images/en/models.jpg)

With a financial data source configured, compare companies, switch statements, select reporting periods and units, and chart a line item. Check the length of the period before using a cash flow figure. Six months of cumulative cash flow and a standalone second quarter can share the same end date.

### Find the assumption behind a forecast

Select `N9` on the `Cash` sheet. The original G model applies the full payables adjustment. The revision cuts its weight in half. Read the formula, then follow its references to see which historical quarters influence the forecast.

![The Cash sheet shows the baseline, revision and error calculations with forecast cell N9 selected.](docs/public/images/en/formula.jpg)

The formula inspector lists direct references and underlying source inputs. Follow the chain back through the dates. When evaluating a past forecast, first ask whether those inputs were available at the time.

![The formula inspector traces N9 to cells in previous quarters and lists the units and filing identifiers.](docs/public/images/en/trace.jpg)

Now check `N5`. For 2026 Q3, the workbook subtracts 77,259 in cash purchases of property and equipment from operating cash flow of 42,422. The result is **−34,837**, in USD millions. This company-wide cash measure cannot isolate the return on Amazon's AI investments.

![N5 equals N2 minus N3. Both inputs carry the quarter, currency, unit and filing accession number.](docs/public/images/en/filing.jpg)

### Stress a business assumption

What happens if a compute facility bills for fewer hours than planned? Change billable utilization from 68% to 50% and 80%, then compare revenue and cash across sheets.

https://github.com/user-attachments/assets/45b17772-4863-465c-a34b-3ea55892e354

*22 seconds. Compare two scenarios, inspect the changed input and switch output cells.*

In this teaching model, even 80% utilization leaves a cash deficit of about $8.08 million, down from $14.07 million at the base case. That gives the analyst a better question for the next meeting. What combination of pricing, power costs and payment terms would close the remaining gap?

![Sensitivity results show the baseline, two utilization cases and the exact input cell that changed.](docs/public/images/en/inputs.jpg)

## Working with an agent

### Ask it to find the workbook, then change the review criterion

[Connect the research service and a funded model](docs/public/quickstart.en.md#connect-model-execution). Open a new chat in the example project and authorize workbook access. Try a question that leaves the agent to discover the file and its formulas.

> Find our Amazon cash flow model. Compare both proposed changes over the seven completed quarters. Report mean absolute error for each baseline and revision. Leave the files unchanged.

Once the activity trail shows a workbook search, select **Additional instructions**. If the answer has already arrived, send a follow-up instead.

> Treasury cares most about underestimating a large funding gap. Compare root mean square error too. How much more did we miss by in the worst quarter? Which version would you keep?

Expand actions to inspect what the agent requested and received. Where a paragraph or table row offers **Matching values**, check the version, sheet and cell behind the number. A numeric match is a navigation aid. Verify its meaning, period and formula before citing it. For a new trial, ask the agent to save changes to a separate copy and backtest it, then check the resulting version.

[Recorded DeepSeek Flash session with a mid-run instruction (Chinese)](docs/public/images/amazon-steering.png) · [An earlier failed calculator check (Chinese)](docs/public/images/amazon-decision.png)

### Which version would you keep?

The [public input file](examples/amazon-cash/quarters.csv) covers 13 quarters. Six provide the starting history. The replay then scores one quarter at a time from 2025 Q1 through 2026 Q3, passing only earlier observations to the forecasting function.

| Trial G · USD millions | Original | Revised | Lower error |
| --- | ---: | ---: | --- |
| Mean absolute error (MAE) | 5,489.21 | 5,313.68 | Revised |
| Root mean square error (RMSE) | 8,701.60 | 8,800.70 | Original |
| Largest quarterly absolute error | 21,199.50 | 21,872.00 | Original |

In the worst quarter, 2026 Q3, the original forecast in `N7` was −13,637.5. The revision in `N9` was −12,965. Both underestimated the shortfall. Against the actual in `N5`, the revision missed by an extra **$672.5 million**.

Treasury has a reason to keep original G. An analyst optimizing for typical quarterly accuracy has a reason to keep testing the revision. Record both views so the next review starts with a clear decision and a live alternative.

![Tracking and review preserves the case for the revision next to the concern about large shortfalls.](docs/public/images/en/tradeoff.jpg)

The arithmetic is reproducible for these inputs. Seven observations cannot establish future accuracy. In separate live runs, an agent confused two baselines and an extra calculation failed. The [verification report](docs/public/research-verification.en.md) documents what worked, what failed and how to test the next quarter.

### Choose how much to delegate

| Workflow | Useful for | Controls to review |
| --- | --- | --- |
| Chat | Finding a workbook, checking a figure or asking a follow-up | Attachments, history scope, workbook access and mid-run instructions |
| Individual research | Gathering evidence across several steps and drafting a report | Research question, approved sources, model and budget |
| Multi-agent research | Assigning topics, challenging a view and bringing findings together | Enabled roles, evidence, versions and the decision to accept a result |

The Amazon session above used ordinary chat. Multi-agent workflows require additional configuration. Keep important views, open questions and accepted conclusions in project memory. What another session can retrieve depends on permissions, project scope and reuse settings. [Research service setup](deploy/agent_server/README.md) · [System design](docs/public/architecture.en.md)

## From analysis to delivery

### Write the decision in a memo

Lead with what the reader needs to do. For treasury, that could be “Keep the original model for now. Compare both shortfall estimates again after the next filing.” Add the numbers, the strongest objection and what would change the decision. The document editor supports headings, tables, images and saved revisions.

![An editable Amazon review memo explains the recommendation and how to revisit it.](docs/public/images/en/memo.jpg)

### Give the meeting one slide worth discussing

Put all three error measures side by side. Readers can see why the choice depends on the cost of a bad miss. Add speaker notes, units and source information, then export an editable PowerPoint presentation.

![The presentation editor compares the two models in an editable table with units and source information.](docs/public/images/en/briefing.jpg)

### Hand off the files and the reasoning

Open **Files & reports** to find the workbook, memo and slides. From an assignment, choose **Package for delivery** to download the selected Office files, handoff list and version manifest. At the next earnings release, start with the unresolved objection and the agreed test. Then decide which numbers and paragraphs need updating.

![The project collects the workbook, review memo and presentation in Files and reports.](docs/public/images/en/library.jpg)

[Full product tour](docs/public/tour.en.md) · [Excel workflow](examples/amazon-cash/README.en.md) · [Office editors, in Chinese](docs/public/analyst-workspace.zh-CN.md)

## Deployment and development

### What each setup provides

| To use | Prepare |
| --- | --- |
| Offline replay | Git, Python 3.10+ and the included CSV |
| Local projects, spreadsheets and editors | [Base Docker Compose installation](docs/public/quickstart.en.md) |
| Live research | [Native research service](docs/public/quickstart.en.md#connect-model-execution), LangSmith credentials, a model connection and budget |
| Search across private or shared sources | [Authorized documents and indexes](docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup), with optional embedding and reranking providers |
| Team access | [Identity service, HTTPS and project roles](docs/public/quickstart.en.md#connect-model-execution) |

**Check where your data goes.** A self-hosted workbench can still send authorized material to your chosen model provider and incur charges. Review endpoints, permissions and budgets first. Workbook access allows the agent to save review copies. The installation excludes private research, commercial market data subscriptions, vector indexes and model credits.

### How it fits together

| Component | Responsibility |
| --- | --- |
| React and TypeScript | Chinese and English interfaces, projects, documents, spreadsheets and slides |
| Python API | Research tools, financial calculations, source access and citation lookup |
| Java and PostgreSQL | Project access controls, source versions and persistence |
| LangGraph | Research tasks, checkpoints, tools and delegated work |

[Architecture](docs/public/architecture.en.md) · [Workbench](apps/workbench/README.md) · [Contract tests](tests/contracts/) · [Documentation index](docs/README.md)

## Frequently asked questions

**Do I need a model subscription to try FinSight?**

Run the offline case or open the workbook on a base installation. Connect your own accounts when you want to use a feature that calls an external provider.

**Why is my project smaller than the one in the video?**

The Amazon example includes the historical inputs and formulas. Assignments, notes, conversations, review decisions and presentation slides belong to individual projects. The walkthrough shows how to build your own.

**Can I take my work back to Office?**

You can export Word, Excel and PowerPoint files. Keep the originals and check formulas, charts and layout in your preferred Office applications before sharing.

## Get involved

Found a formula discrepancy, a citation that lands in the wrong place, an awkward translation or a missing installation step? [Open an issue](https://github.com/William-Huang274/FIN_Insight_Agent/issues) with your version, steps to reproduce, expected result and a redacted example. Leave out credentials, client data and private workbooks.

Star the repository to find it again next earnings season. If you want to contribute, start with the [contributor notes](AGENTS.md).
