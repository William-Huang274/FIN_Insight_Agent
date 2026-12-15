# FinSight · AI Financial Research Workbench

**A self-hosted financial research agent that checks forecasts against the formulas in your workbook.**

Find a past forecast, change the review criterion mid-run, then trace a claim to the cells the agent actually read.

[中文](README.md) · [Try it without a key](#replay-the-case) · [Install](docs/public/quickstart.en.md) · [Product tour](docs/public/tour.en.md) · [Technical report](docs/public/research-verification.en.md)

![20-second replay. An analyst reviews a revised Amazon cash forecast and follows a figure to the saved workbook.](docs/public/images/forecast-review.gif)

**Four quarters improved. The worst shortfall estimate missed by an extra $672.5 million. Would you switch models?** [Walk through the case](examples/amazon-cash/README.en.md)

<details>
<summary>Play the 20-second demo with playback controls</summary>

https://github.com/user-attachments/assets/ec8c287b-939e-44ce-a832-6977fa26cade

</details>

[Download MP4](docs/public/images/forecast-review.mp4?raw=1) · [View the workbook](docs/public/images/amazon-sheet.png)

## Replay the case

You need Git and Python 3.10+. After cloning, the replay runs offline with the standard library. No API key or Docker required.

```sh
git clone --depth 1 https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

Compare `G` with `G revised` in the last two rows. Halving the weight on a payables adjustment lowered mean absolute error by 3.2%. The metric more sensitive to large misses rose.

| Trial G · USD millions | Original | Revised |
| --- | ---: | ---: |
| Mean absolute error | 5,489.21 | 5,313.68 |
| Root mean square error | 8,701.60 | 8,800.70 |
| Worst absolute error | 21,199.50 | 21,872.00 |

**Why keep the original?** In a recorded DeepSeek Flash session, the analyst asked the agent to locate the workbook, then added a concern about large cash shortfalls. The agent checked the worst quarter and favored the original. An analyst prioritizing routine accuracy might keep the revision as a candidate.

[![The saved workbook shows actual N5, original N7 and revised N9. Open the verification report for the arithmetic.](docs/public/images/workbook-proof.png)](docs/public/research-verification.en.md)

This historical replay scores seven quarters using 13 prepared public inputs. The agent read an existing workbook. A matching number helps locate a calculation. Check its period, units and formula. The exercise cannot establish future accuracy. [Filing IDs and inputs](examples/amazon-cash/quarters.csv) · [Code](examples/amazon-cash/replay.py) · [Failure cases](docs/public/research-verification.en.md)

## Start research without a model

> A customer is buying more TPUs. Does that prove existing workloads are moving off GPUs?

Separate new demand from migration. Attach dated sources and record competing explanations. Turn the evidence into a one-page brief. Save the specific condition that would change your view so the next analyst can revisit it when a new disclosure arrives.

[![Analyst presentation showing why announced capacity and contracted capacity can overlap](docs/public/images/brief-deck.jpg)](docs/public/tour.en.md#industry-briefing)

[Read the illustrated workflow](docs/public/tour.en.md) · [Excel walkthrough](examples/amazon-cash/README.en.md) · [Report and presentation tools, in Chinese](docs/public/analyst-workspace.zh-CN.md)

## Run locally

Use Docker Compose for a new installation. Preserve your keys, configuration and database on an existing installation and skip initialization. [Preflight and troubleshooting](docs/public/quickstart.en.md)

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Open [Projects](http://127.0.0.1:8765/workspace/projects). In the Chinese UI, select **开始研究 · 示例和运行设置 → 打开 Amazon 示例**. Inspect rows 7 and 9 for the formulas, then rows 18 and 19 for the scores. No model calls are needed.

| Goal | Requirements |
| --- | --- |
| Change an assumption and recalculate | The base installation includes the Amazon example. Private project history from the industry briefing is excluded |
| Locate a model and steer the review | [Enable native execution](docs/public/quickstart.en.md#connect-model-execution), configure LangSmith and provider credentials, and grant workbook access. This also permits saving separate trial copies. Authorized material may go to a provider and calls can incur charges |
| Retrieve sources or run multiple roles | [Prepare authorized sources and indexes](docs/public/quickstart.en.md#knowledge-base-and-retrieval-setup). Team workflows need [organization configuration and funding](apps/workbench/README.md). The replay above uses one conversation |

## For developers

React and TypeScript power the workbench. The Python API coordinates reads and calculations. Java and PostgreSQL manage permissions and revisions. LangGraph executes research sessions. [Architecture](docs/public/architecture.en.md) · [Regression contracts](tests/contracts/) · [All documentation](docs/README.md)

**Star** the repo to revisit it next earnings season. If the replay differs on your machine, open an [issue](https://github.com/William-Huang274/FIN_Insight_Agent/issues) with your command, version and sanitized output. Keep keys and private workbooks out of reports.
