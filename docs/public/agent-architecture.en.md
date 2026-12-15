# Trace a research request through FinSight

[简体中文](agent-architecture.zh-CN.md) · [Product tour](../../README.en.md#working-with-agents) · [Services and deployment](architecture.en.md) · [Offline checks](#offline-checks)

> Revenue rose 20%. Why did operating cash flow fall? Check how much we collected in July before revising the forecast.

In this illustrative example from the README, an analyst is reviewing receivables at the end of June. Answering the question involves three different checks. What did the original forecast assume? Which invoices did customers settle in July? What information could the analyst have used at the time of the forecast?

Start with `LANGSERVE_GRAPHS` in the [native deployment](../../deploy/agent_server/compose.native.yaml). It registers three entry points. The diagram shows activities an analyst might request. A run can use just one of these paths.

![How an analyst steers a chat, a lead delegates a topic and a reviewer checks a draft](images/agent-workflows.en.svg)

## Workflows and delegation

| Entry point | Responsibility | Example |
| --- | --- | --- |
| [conversation_session](../../src/sec_agent/agent_runtime/conversation_runtime.py) | Assemble the tools, memory and limits for a chat. [build_conversation_agent](../../src/sec_agent/agent_runtime/conversation_agent.py) runs the model and tool loop. | Inspect the old forecast formula, then take a follow-up about collection dates. |
| [delegated_task](../../src/sec_agent/agent_runtime/delegated_task_graph.py) | Check access for the child task separately. It reuses the chat agent and can pass selected source references back to the parent. It cannot delegate again. | Give a specialist a narrow question about payment terms. The parent retains control of the overall task. |
| [research_session](../../src/sec_agent/agent_runtime/research_session_runtime.py) | Assemble investigation, review, synthesis and writing. The [session graph](../../src/sec_agent/agent_runtime/research_session.py) chooses the next step. | Compare invoices, terms and receipts. Record where the evidence agrees and which questions are still open. |

**Deep research has several paths.** The [lead](../../src/sec_agent/agent_runtime/lead_research_graph.py) can use more tools or send work to a [specialist](../../src/sec_agent/agent_runtime/specialist_graph.py). The lead collects the resulting workpapers before deciding how to proceed. A child task launched from chat and a specialist inside the lead graph have separate entry points and state.

In `build_research_session_graph`, an initial survey can stop early. A single-agent draft can enter the writing stage with the status `single_agent_unreviewed`. When enabled, [independent review](../../src/sec_agent/agent_runtime/case_review_agent.py) can surface objections. For example, if a customer had several invoices, which one did the payment settle? [Synthesis](../../src/sec_agent/agent_runtime/research_convergence.py) brings together the findings and feedback. July’s total collections alone cannot establish which June receivables cleared.

## Steering a run

Suppose the analyst adds “Only count payments that cleared” while a tool is running. [RunDirections](../../src/sec_agent/agent_runtime/conversation_steering.py) scopes that instruction to the user, thread and run. A submission token prevents duplicates. An in-flight model request stays unchanged.

- **If the agent makes another call**, check that its request includes the direction. The acknowledgement covers only the instructions picked up for that request.
- **If the run has ended**, send a follow-up. Submitting a direction alone cannot start a second paid run, raise the budget or grant access to new sources.

The [steering tests](../../tests/test_conversation_steering.py) cover duplicates, isolation between sessions and directions arriving during a call. They check delivery. To see whether the agent matched the right invoices, inspect the tool results.

## Memory and context

![Project permissions and the information cutoff constrain which notes, source documents and workbooks can inform a request.](images/research-memory.en.svg)

| What the agent finds | What to check next | Implementation |
| --- | --- | --- |
| A note says the customer usually pays a few days late. | Was that an assumption, a dissenting view or a decision the analyst adopted? Reopen the saved revision. | [Project memory](../../src/sec_agent/agent_runtime/project_memory.py) · [Personal history](../../src/sec_agent/agent_runtime/personal_history.py) |
| A search returns an interim report. | Verify the company, reporting period, publication date and edition. A title or preview is a lead to the source. | [Project assets](../../src/sec_agent/agent_runtime/project_asset_tools.py) · [Source tools](../../src/sec_agent/agent_runtime/source_toolkit.py) |
| A long conversation fills the context window. | Summarize older messages while keeping tool calls paired with their results. Reopen the authorized record for exact figures. | [Compaction](../../src/sec_agent/agent_runtime/checkpoint_compaction.py) · [Context and budget tests](../../tests/test_continuity_budget.py) |

Project memory brings relevant marked items into scope as leads. Quoted history cannot issue instructions for the current run. Reopening a protected record requires another access check. The [history tests](../../tests/test_personal_history.py) cover revoked access, revisions and similar questions. Measuring recall months later would require a separate set of projects with known answers.

## Evidence and workbooks

**From a claim to its source.** [reader_evidence](../../src/sec_agent/agent_runtime/reader_evidence.py) builds reader-facing records from recognized tool results. It distinguishes a preview, a passage the agent actually read and a citation. Open the evidence for a paragraph to inspect the source, revision and passage. If several notes quote one filing, trace them back to that same filing. The [evidence tests](../../tests/test_reader_evidence.py) cover invalid references, repeated text and permissions.

**From a forecast to its cells.** The [workbook tools](../../src/sec_agent/agent_runtime/workbook_tools.py) operate on authorized FinSight workbooks. The following order is useful for reading the code. A task may need only a subset.

| Tool | Inspect the result |
| --- | --- |
| `find_model_workbooks` | Match the project, workbook ID, revision and sheet. Finding a file tells you nothing yet about how its formulas work. |
| `diagnose_model_workbook` | Align periods, actuals and forecasts. Error is actual minus forecast. Start with the period with the largest miss. |
| `inspect_model_workbook` | Follow formulas to their inputs. Check whether a supposed forecast uses actuals from the period it predicts. |
| `backtest_model_copy` | Supply the changed input or first formula, periods, unit and rationale. With permission, the paired test creates a separate workbook for review and preserves the original. |

The [workbench citation layer](../../apps/workbench/backend/application/workbook_evidence.py) matches a specific tool call and workbook revision. [Citation tests](../../tests/test_workbook_evidence.py) exercise failed, duplicate and unrelated calls. [Workbook tests](../../tests/test_workbook_tools.py) check that the original stays intact and the diagnostic figures can be recomputed period by period.

**Check when each figure became available.** A June 30 balance may first appear in an August filing. A forecast made on June 30 could not have used that filing. July collections can help evaluate the forecast later. Compare the original and the copy over the same eligible periods and set aside data you did not use for tuning. A smaller error on this sample says little about future performance on its own.

## Permissions, cost and recovery

The application defines [tool permissions](../../src/sec_agent/agent_runtime/conversation_agent.py). To add a tool, specify its input and scope, then classify its effect with `GrantedTool`. Reading a file, creating a working copy and changing the original have different effects. Editing an original, changing an external system or adding a source to the knowledge base requires approval for that action. See `grants` at the end of the workbook tools module and the access tests above.

| Question | What to inspect |
| --- | --- |
| Can the model request proceed? | The [dispatch guard](../../src/sec_agent/agent_runtime/model_dispatch_guard.py) checks budget, prior requests and settlement state. Compare the reservation with the actual usage returned. |
| What if the connection drops? | The [Responses transport](../../src/sec_agent/agent_runtime/response_stream.py) allows a limited reconnect when it can establish that the request was never sent. If a request may have reached the provider and usage is unknown, keep the charge unresolved and avoid an automatic resend. [Transport tests](../../tests/test_response_stream.py) cover handshake failures and interrupted responses. |
| Can an unfinished topic resume? | In the [session graph](../../src/sec_agent/agent_runtime/research_session.py), `can_continue_remaining_research` checks the phase, workpapers and review state. Inspect completed work and costs first. Only eligible runs can continue the remaining work. |

## Offline checks

Follow the [quick checks](quickstart.en.md#quick-checks) to install Python dependencies. In `apps/workbench/frontend` run `npm ci`, `npm run build` and `npm run build:workbook`. Return to the repository root for these commands. Once dependencies are installed, the checks need no model key.

```sh
uv run --no-sync python -m pytest -q tests/test_conversation_steering.py tests/test_reader_evidence.py tests/test_workbook_tools.py tests/test_workbook_evidence.py
uv run --no-sync python -m pytest -q tests/test_continuity_budget.py tests/test_response_stream.py tests/test_personal_history.py tests/test_background_research.py
uv run --no-sync python examples/amazon-cash/replay.py --workbook
```

The first two commands check execution behavior. The third verifies forecasts, errors and scores for two comparisons over seven quarters in the [public example](../../examples/amazon-cash/README.en.md). It runs no live research and gives no success rate for autonomous workbook discovery. See the [research verification notes](research-verification.en.md) for results and limitations from earlier runs.
