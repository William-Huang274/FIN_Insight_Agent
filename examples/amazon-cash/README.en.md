# Would you ship this forecast revision?

An analyst changes the weight of payables in an Amazon cash forecast. Average absolute error falls 3.2%. The largest miss gets worse. Should the analyst keep the change?

[中文](README.md) · [Quarterly inputs and filing IDs](quarters.csv) · [Source code](replay.py) · [Installation](../../docs/public/quickstart.en.md)

## Start with an empty workbench

1. Follow the [local quickstart](../../docs/public/quickstart.en.md). Open [Projects](http://127.0.0.1:8765/workspace/projects?lang=en), expand **Get started · Example and setup** and select **Open Amazon example**. This saves a personal copy. Reopening uses the saved version. No model key is required.

![Create the sample from Projects](../../docs/public/images/en/setup.jpg)

2. Compare D in rows 6 and 8, G in rows 7 and 9. H through N cover the seven evaluation quarters. Rows 16–19 summarize MAE, RMSE and the largest miss. Compare N7 and N9 against N5 in millions of dollars.

![Forecasts and calculated scores](../../docs/public/images/en/formula.jpg)

3. Optional paid run. Enable native research per the quickstart. Return to Projects, configure a personal DeepSeek key under **Configure personal API**, choose **New chat** on the project, select general chat and Flash, and authorize workbook access. This also permits the agent to save review copies. Ask it to find the Amazon workbook, compare the two changes over seven quarters and report original and revised MAE without editing files.
4. After the workbook search, use **Additional instructions** to ask which revision to keep if large funding shortfalls matter most. Request RMSE and the difference on the revised model's worst quarter. If the run has ended, send a follow-up instead.

[Original DeepSeek Flash session with the mid-run instruction (Chinese)](../../docs/public/images/amazon-steering.png)

In a fresh deployment the researcher created the example from Projects. Flash found the workbook, diagnosed the seven quarters and inspected the formulas. It incorporated the new criterion and recommended keeping the original G. The agent did not download the thirteen filings or attach a citation to every paragraph. Expand the actions to inspect the diagnostic, then verify the numbers below.

5. In a paragraph or table row that mentions 672.5, select the **Matching values** shortcut. Inspect actual N5, original N7 and revised N9. Read the formulas and open the saved revision. If wording or ambiguous matches prevent a shortcut, inspect the workbook records for that turn. An equal value helps with navigation only.

![The cash flow calculation in N5 traces to two source inputs with the same quarter, unit and accession number.](../../docs/public/images/en/filing.jpg)

**Three-minute walkthrough**

Ask the audience to choose a model on MAE alone. Then introduce a large shortfall and check the worst quarter. Finally open the original formula and ask what evidence could reverse their decision. Without an API key, use the example sheet and label the chat screenshots as a recorded run. [Technical report](../../docs/public/research-verification.en.md)

In [an earlier run (Chinese)](../../docs/public/images/amazon-decision.png) the general calculator rejected an extra calculation. The answer used workbook diagnostics. The updated diagnostic service recomputes statistics from the evaluated cells and pairs uniquely labelled original and revised series on the same sheet, actuals and periods. It does not audit the underlying disclosures or verify every sentence. Use the independent replay below.

## Reproduce the decision

From the repository root, run this with Python 3.10 or later. The default replay works offline without an API key or an existing project.

```sh
python examples/amazon-cash/replay.py
```

We measure cash from operations less gross cash purchases of property and equipment. Amazon also accounts for proceeds and incentives in its free cash flow measure. This exercise uses company-wide spending and does not isolate AI investment. Errors equal actual minus forecast, in USD millions.

| Trial | MAE before → after | RMSE before → after |
| --- | ---: | ---: |
| D · replace the spending trend with a four-quarter mean | 5,350.43 → 12,110.25 | 8,991.62 → 16,594.12 |
| G · halve the adjustment for changes in accounts payable | 5,489.21 → 5,313.68 | 8,701.60 → 8,800.70 |

D deteriorates on both measures. G improves in four of seven quarters. Then the analyst asks a different question.

> Focus on the trial with lower average absolute error. Which quarter had the largest miss after the change?

In [2026 Q3](https://www.sec.gov/Archives/edgar/data/1018724/000101872426000040/amzn-20260930.htm), operating cash of 42,422 less gross purchases of 77,259 left −34,837. G overstated that balance by 21,199.5 before the adjustment and 21,872 afterwards. If large misses matter more, keep the original for now. Root mean squared error rose 1.1%.

In a live native chat, the analyst changed the criterion after workbook retrieval, then narrowed the question after error diagnosis. The assistant reused the search and returned two sentences with a link to the right workbook. A separate run conflated the two baselines and incorrectly recommended D. The replay checks the arithmetic independently. It does not reproduce a model transcript or benchmark model performance.

## Run the product engine

With Node.js 22 and npm, run the following from the repository root. The last command also checks both revisions with the workbook engine used by the agent, including each period, actual, forecast, error and aggregate score.

```sh
npm --prefix apps/workbench/frontend ci
npm --prefix apps/workbench/frontend run build:workbook
python examples/amazon-cash/replay.py --workbook
```

To create an editable Excel workbook with formulas and plain-text SEC URLs, install uv and choose a new output filename.

```sh
uv run --locked --extra workbench-delivery python examples/amazon-cash/replay.py --xlsx amazon-replay.xlsx
```

1. [Start the workbench](../../docs/public/quickstart.en.md), open a project and create a workbook under Models → New workbook. Choose the Excel import, select the file and confirm both sheets.
2. In Amazon, compare rows 6 and 8 for D, 7 and 9 for G. Columns H–N cover the seven test quarters. Rows 16–19 give summary statistics. Blue numbers are inputs in Excel.
3. Optional live exercise with a configured [native research service](../../deploy/agent_server/README.md) and model budget. Save the workbook and start a native project chat with workbook access. Ask for an MAE comparison. After retrieval, use Additional instructions to ask the follow-up above. This may incur provider charges. The example combines both trials in one book and excludes private project history.

## Method and limits

The CSV lists filing dates and accession numbers. Use consolidated cash flows for operating cash, purchases as a positive outflow, and signed changes in accounts payable. For Q4 subtract the first nine months from the fiscal year. See the [2025 10-K](https://www.sec.gov/Archives/edgar/data/1018724/000101872426000004/amzn-20251231.htm) and [September 10-Q](https://www.sec.gov/Archives/edgar/data/1018724/000101872425000123/amzn-20250930.htm).

Let Δx be the mean of the previous two quarters minus the mean of those same quarters a year earlier. Estimate operating cash as the year-ago value plus Δoperating cash. The spending trend is last quarter's purchases plus half the difference between purchases two and four quarters ago, floored at zero. Original D subtracts the trend from forecast operating cash. Revised D substitutes the last four quarters' mean spending. Original G subtracts Δpayables from original D. Revised G subtracts half that amount.

This retrospective comparison uses six quarters of initial history and seven evaluation quarters from 2025 Q1 through 2026 Q3. Each forecast uses only earlier quarters. Those filings may have arrived after the target quarter began. There is no untouched future holdout or proof of live predictive skill.
