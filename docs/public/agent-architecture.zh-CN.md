# 一条研究请求在 FinSight 里怎样执行

[English](agent-architecture.en.md) · [产品演示](../../README.md#与-agent-协作) · [系统与部署](architecture.zh-CN.md) · [离线验证](#离线验证)

> 收入增长了 20%，经营现金流却下降了。先查一下 7 月到底收了多少钱，再决定要不要改预测。

这是首页的教学情境。假设一位分析师正在复盘上半年的应收账款。要回答这句话，Agent 得弄明白三件事。上次的预测用了哪些假设？哪些应收款确实在 7 月结清？按新假设重算时，能用到哪些当时已经知道的数？

从[原生服务配置](../../deploy/agent_server/compose.native.yaml)里的 `LANGSERVE_GRAPHS` 开始读。它注册了三个执行入口。下面的图按研究动作来画，一次任务可以只走其中一条路径。

![普通会话、专题分工和独立复核三种研究动作](images/agent-workflows.zh-CN.svg)

## 研究流程与分工

| 代码入口 | 它负责什么 | 用上面的例子说明 |
| --- | --- | --- |
| [conversation_session](../../src/sec_agent/agent_runtime/conversation_runtime.py) | 为会话装配工具、记忆和调用限制。由 [build_conversation_agent](../../src/sec_agent/agent_runtime/conversation_agent.py) 执行对话与工具调用。 | 让分析师先看上次的预测公式，再补充要查的账期。 |
| [delegated_task](../../src/sec_agent/agent_runtime/delegated_task_graph.py) | 子任务单独检查授权。它使用会话 Agent 的能力，按约定交还选定的原件引用，不能递归委派。 | 把核对合同付款条款这件事交出去，主任务继续掌握研究范围。 |
| [research_session](../../src/sec_agent/agent_runtime/research_session_runtime.py) | 为研究会话装配调查、复核、汇总和写作阶段。[会话状态图](../../src/sec_agent/agent_runtime/research_session.py)决定下一步。 | 对照应收明细、付款条款与到账记录，整理出能够确认和仍有争议的部分。 |

**深度研究也有多条路径。** [主研流程](../../src/sec_agent/agent_runtime/lead_research_graph.py)可以继续用工具，也可以让[专题角色](../../src/sec_agent/agent_runtime/specialist_graph.py)调查，收回底稿后再决定是否继续。普通会话发起的子任务与主研图里的专题节点有各自的入口和状态。

在 `build_research_session_graph` 中，初步调查可以直接结束。单 Agent 稿件可以带着 `single_agent_unreviewed` 状态进入写作。需要独立复核时，[复核流程](../../src/sec_agent/agent_runtime/case_review_agent.py)可以提出异议，例如“同一客户有多张发票，这笔钱对应哪一张？”[汇总阶段](../../src/sec_agent/agent_runtime/research_convergence.py)处理发现和反馈。没有到账明细，就不能仅凭 7 月的收款总额判定 6 月应收已经结清。

## 中途改方向

研究员在工具运行时补了一句“只看已到账的部分”。[RunDirections](../../src/sec_agent/agent_runtime/conversation_steering.py)按用户、会话和运行记录保存这条要求，使用提交标识去重。Agent 准备下一次请求时，才有机会把它带上。已经发送的请求不会被改写。

- **如果还有下一次调用**，检查新请求是否带上了补充要求。接收记录只对应这次取出的指令。
- **如果运行已经结束**，继续追问即可。提交补充要求本身不会启动另一轮计费研究，也不会扩大资料权限、预算或审批范围。

[会话方向测试](../../tests/test_conversation_steering.py)覆盖重复提交、跨会话隔离和调用期间到达的要求。它能检查指令送达，模型有没有按要求查对发票还要读工具结果。

## 记忆与上下文

![在问题、权限和信息截止日的范围内，分别复查历史判断、原始资料和工作簿](images/research-memory.zh-CN.svg)

| 读到什么 | 下一步怎么处理 | 代码 |
| --- | --- | --- |
| 旧笔记里写着“通常晚付几天” | 先确认这是当时的假设、反方意见，还是研究员曾经采纳的判断。重新打开对应版本。 | [项目记忆](../../src/sec_agent/agent_runtime/project_memory.py) · [个人历史](../../src/sec_agent/agent_runtime/personal_history.py) |
| 搜到一份半年报 | 确认公司、报告期、披露日和版本。命中的标题或预览只能帮助找原文。 | [项目资产工具](../../src/sec_agent/agent_runtime/project_asset_tools.py) · [来源工具目录](../../src/sec_agent/agent_runtime/source_toolkit.py) |
| 长会话接近上下文上限 | 压缩较早的消息，保持工具调用与返回配对。复查具体数字时回到授权记录。 | [上下文压缩](../../src/sec_agent/agent_runtime/checkpoint_compaction.py) · [上下文与预算测试](../../tests/test_continuity_budget.py) |

项目记忆会把获准回看的相关标记作为线索，历史引文不能给本轮追加指令。打开受保护的记录时还要检查访问权。[历史检索测试](../../tests/test_personal_history.py)包含撤权、版本和相似问题的区分。要评估几个月后的实际召回率，还需要单独准备带正确答案的项目样本。

## 证据与工作簿

**从回答追到原文。** [reader_evidence](../../src/sec_agent/agent_runtime/reader_evidence.py)从可识别的工具结果中提取可供读者检查的记录，区分预览、实际读取和引用。打开回答中的 **依据**，对照来源、版本和原文位置。多份旧笔记转述同一份公告时，应回到共同的原件。[证据测试](../../tests/test_reader_evidence.py)覆盖无效引用、重名文本和访问权限。

**从预测追到单元格。** [工作簿工具](../../src/sec_agent/agent_runtime/workbook_tools.py)面向已获授权的 FinSight 工作簿。可以按下面的顺序读代码。Agent 也可以根据问题只调用其中几项。

| 工具 | 结果里值得检查的内容 |
| --- | --- |
| `find_model_workbooks` | 比对项目、工作簿标识、版本和工作表名。搜索到文件时还没有读过计算过程。 |
| `diagnose_model_workbook` | 对齐期间、实际值和预测值。误差按实际值减预测值计算。先看最大偏差落在哪一期。 |
| `inspect_model_workbook` | 追到公式和依赖项，检查是否把当期实际值放进了事前预测。 |
| `backtest_model_copy` | 指定要改的假设或首个公式、期间、单位与理由。授权后把配对回测写入新的复验底稿，原版保留。 |

[工作台的工作簿引用](../../apps/workbench/backend/application/workbook_evidence.py)需要匹配具体调用和版本。[引用测试](../../tests/test_workbook_evidence.py)检查重复、失败或来自其他调用的结果。[副本测试](../../tests/test_workbook_tools.py)检查原版是否保留，以及诊断结果能否按期间复算。

**时间边界要自己复核。** 6 月 30 日的余额可能到 8 月才披露。复现 6 月 30 日当时的预测时，连这份半年报也可能用不了。7 月的回款可以用于事后验证。要比较改法，固定原版和副本共同可评估的期间，并单独留出没参与调参的数据。误差更小只说明这组样本上的表现。

## 权限、用量与恢复

[工具授权](../../src/sec_agent/agent_runtime/conversation_agent.py)由工作台在创建 Agent 时声明。增加工具时，先定义输入和访问范围，再用 `GrantedTool` 标出操作的影响。读取原文、另存底稿、修改用户原件分属不同操作。修改用户原件、变更外部系统和正式入库需要对具体操作审批。可以从工作簿工具末尾的 `grants` 和权限测试看一个例子。

| 遇到的问题 | 实现和检查方式 |
| --- | --- |
| 模型请求能否发出 | [调用控制](../../src/sec_agent/agent_runtime/model_dispatch_guard.py)检查预算、已有请求和结算状态。核对调用前的预留与返回后的实际用量。 |
| 连接断了 | [Responses 传输实现](../../src/sec_agent/agent_runtime/response_stream.py)仅在能确认请求还没发出时有限重连。已经发出但用量不明时保留待核状态，不能按免费处理或自动再发。[传输测试](../../tests/test_response_stream.py)覆盖握手失败和接收中断。 |
| 某份底稿没有完成 | [会话图](../../src/sec_agent/agent_runtime/research_session.py)的 `can_continue_remaining_research` 检查阶段、已保存底稿和复核状态。满足条件时可以继续剩余工作。要先核对已完成内容和成本，无法保证所有中断都能原地恢复。 |

## 离线验证

在仓库根目录按[快捷验证](quickstart.zh-CN.md#快捷验证)安装 Python 依赖，再在 `apps/workbench/frontend` 中执行 `npm ci`、`npm run build` 和 `npm run build:workbook`。回到仓库根目录执行以下命令。依赖安装完成后，这些检查无需模型密钥。

```sh
uv run --no-sync python -m pytest -q tests/test_conversation_steering.py tests/test_reader_evidence.py tests/test_workbook_tools.py tests/test_workbook_evidence.py
uv run --no-sync python -m pytest -q tests/test_continuity_budget.py tests/test_response_stream.py tests/test_personal_history.py tests/test_background_research.py
uv run --no-sync python examples/amazon-cash/replay.py --workbook
```

前两行检查执行行为。最后一行用[公开案例](../../examples/amazon-cash/README.md)核对两组预测在七个季度的数字、误差和评分。它不发起研究，也不衡量 Agent 自主找到模型的成功率。要看实际运行曾经遇到的限制，请读[研究验证记录](research-verification.zh-CN.md)。
