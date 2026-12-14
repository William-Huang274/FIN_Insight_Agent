# FinSight — Financial Research Workbench

**Trace the evidence. Test your assumptions.**

FinSight is a self-hosted workspace for financial analysts. Keep filings, editable models and research decisions in one project. Let an agent inspect the evidence and compare forecasts while you set the decision criteria.

[中文](README.md) · [Installation](docs/public/quickstart.en.md) · [Walkthrough](examples/amazon-cash/README.en.md) · [Technical report](docs/public/research-verification.en.md) · [Documentation](docs/README.md)

## Would you reject a model that cuts average error by 3.2%?

You cover Amazon's expansion spending. Halving the weight on a payables adjustment improves four of seven quarterly forecasts. Your portfolio manager asks a different question. **What if the biggest risk is underestimating a cash shortfall?**

![A researcher changes the decision criterion while an agent is checking a workbook](docs/public/images/amazon-steering.png)

In the worst quarter the revised forecast understated the shortfall by an **additional $672.5 million**. Open the number beside the answer and inspect the cells in the version used for that run.

| Trial G · USD millions, lower is better | Original | Revised |
| --- | ---: | ---: |
| Mean absolute error | 5,489.21 | 5,313.68 |
| Root mean square error | 8,701.60 | 8,800.70 |
| Absolute error in 2026 Q3 | 21,199.50 | 21,872.00 |

![Workbook evidence with the original forecast, revision and actual value](docs/public/images/workbook-proof.png)

This is a retrospective replay of seven quarters using 13 prepared quarterly observations. The formulas were designed after the fact. A matching number is a way to navigate to a calculation, not proof of a paragraph's claims. [Inputs and filing accessions](examples/amazon-cash/quarters.csv) · [Methods and limitations](examples/amazon-cash/README.en.md)

## Try it at three levels

### 1 · Recompute offline

Use Git and Python 3.10 or later. After cloning, the replay needs only the Python standard library. No API key is required.

```sh
git clone https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

### 2 · Open the editable workbook

Start Docker with Compose. Run these commands from the repository root. Preflight creates and removes a temporary network. Skip initialization on an existing deployment and preserve the existing database and keys. [Storage and subnet troubleshooting](docs/public/quickstart.en.md)

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

Open [Projects](http://127.0.0.1:8765/workspace/projects). In the Chinese UI, choose **开始研究 · 示例和运行设置 → 打开 Amazon 示例**. Select cells in rows 7 and 9 to inspect the formulas and compare rows 18 and 19. No model calls are needed.

![The four forecasts and the seven evaluation quarters](docs/public/images/amazon-sheet.png)

### 3 · Ask the agent to locate the workbook

Follow the [native service setup](docs/public/quickstart.en.md). Configure LangSmith and add a personal DeepSeek key in the UI. Start a project conversation and allow workbook access. This also permits saving review copies. Authorized content goes to the provider and charges may apply.

> Find the Amazon workbook in this project. Compare mean absolute error for the two formula revisions without modifying the file.

After the search, use **补充指令** to ask about the largest shortfall. If the answer has already arrived, send a follow-up. [See the complete example](examples/amazon-cash/README.en.md).

## What you can reuse next quarter

| Task | What stays in the project |
| --- | --- |
| Establish coverage | Versioned materials, source references and working assumptions |
| Update a model | Separate trials, original formulas, forecast errors and review decisions |
| Deliver research | Evidence links, revisions and exports to Word, PDF, PowerPoint or Markdown |
| Work with a team | [Reusable research methods](examples/skills/source-comparison/SKILL.md), roles and [authorized search](deploy/organization/README.md) |

Bring data you have permission to use. The basic installation does not include private histories, a full financial database or a populated vector index. Multi-user identity and team workflows require [additional setup](apps/workbench/README.md). [Architecture](docs/public/architecture.en.md) · [Technical verification](docs/public/research-verification.en.md)
