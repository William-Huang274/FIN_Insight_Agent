# From a proposed model change to the original formula

[中文](research-verification.zh-CN.md) · [Three-minute demo](../../examples/amazon-cash/README.en.md) · [Inputs and filing identifiers](../../examples/amazon-cash/quarters.csv) · [Independent replay](../../examples/amazon-cash/replay.py)

## Research question

An analyst covering Amazon proposes a change to a cash forecast. A colleague responsible for funding risk asks about the largest miss. Can a different loss criterion change the decision? Can a reviewer follow one sentence back to the formula used at the time? Can they reproduce the arithmetic without a language model?

**The choice depends on the loss criterion.** Revised G improves four of seven quarters. It merits further testing if average absolute error is the priority. An analyst unwilling to accept a larger single-quarter shortfall miss would keep the original. Seven errors cannot establish a tail probability.

## Data and design

The example contains 13 quarters of prepared public inputs in USD millions. Cash after purchases equals consolidated operating cash flow less gross purchases of property and equipment. It excludes adjustments for disposal proceeds and incentives and does not isolate AI spending. Fourth quarters use annual less nine-month amounts. Each estimate receives only earlier quarters. Six quarters initialize the lags and seven quarters from 2025Q1 through 2026Q3 provide a historical replay.

Define Δx as half the difference between the last two quarters combined and the same two quarters one year earlier. Estimate operating cash as the year-ago quarter plus Δoperating cash. Estimate purchases as last quarter's purchases plus half the difference between purchases two and four quarters ago, floored at zero. Original D subtracts that trend from estimated operating cash. Revised D substitutes a trailing four-quarter average. Original G subtracts Δchange in payables from original D. Revised G halves this adjustment.

Errors are actual minus forecast. Mean absolute error (MAE) weights each absolute miss equally. Root mean square error (RMSE) gives large misses more influence. Compare each revision against its own baseline.

| Replay | Original MAE | Revised MAE | Original RMSE | Revised RMSE |
| --- | ---: | ---: | ---: | ---: |
| D | 5,350.43 | 12,110.25 | 8,991.62 | 16,594.12 |
| G | 5,489.21 | 5,313.68 | 8,701.60 | 8,800.70 |

## Reconstruct the deciding quarter

In 2026Q3 actual N5 was 42,422 − 77,259 = −34,837. Original G in N7 predicted −13,637.5 and revised G in N9 predicted −12,965. Both understated the shortfall. The increase in absolute error was 21,872 − 21,199.5 = **672.5**. That difference measures the extra miss.

![The cash flow calculation in N5 traces to two source inputs with the same quarter, unit and accession number.](images/en/filing.jpg)

For an authorized conversation, the workbench extracts the workbook identifier, revision, digest and sheet from successful tool responses for the current turn. Cell addresses can point to inspected ranges. A **Matching values** shortcut helps locate a number when it identifies a single sheet and revision. Matches can include rounded values. Opening a match fetches the specified revision and checks its identity and digest. Missing evidence stays missing. Review the period, unit and economic meaning before citing a number.

## Reproduction and failure cases

```sh
python examples/amazon-cash/replay.py
cd apps/workbench/frontend
npm ci
npm run build
npm run build:workbook
cd ../../..
python examples/amazon-cash/replay.py --workbook
```

The first command computes the replay independently in Python. The final command compares forecasts, errors and scores with the workbook engine. [CI](../../.github/workflows/) also generates and imports an Excel copy. All paths share inputs. Check filings, row labels, units and restatements separately. The example excludes private chat history. Repeating the agent exercise requires [native mode](quickstart.en.md) and may incur charges.

On a fresh deployment, a researcher created the example and DeepSeek Flash located the workbook. After a mid-run change of criterion it recommended keeping original G. An [earlier run (Chinese)](images/amazon-decision.png) failed an extra calculator check. A separate answer confused the two baselines. The diagnostic service now pairs uniquely labelled rows on the same sheet with the same periods and actuals and recomputes metrics from evaluated cells. A generated explanation can still be wrong. Screenshots document individual runs and cannot establish a success rate.

## Next prospective test

The formulas were designed retrospectively. Some previous-quarter filings may have been published after the target quarter began. For a prospective test, freeze available inputs, formulas, predictions and loss criteria after disclosure. Score them once the next actuals arrive. Revisit adoption if both average accuracy and the prespecified large-miss criterion improve. This example provides no out-of-sample evidence or investment advice.
