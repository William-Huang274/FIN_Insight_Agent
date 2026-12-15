<h1 align="center"><img src="docs/public/images/mark.svg" width="38" alt=""> FinSight</h1>
<p align="center"><strong>面向金融研究的 AI Agent 工作台</strong><br>让每一次研究，成为下一次研究的起点。</p>
<p align="center"><b>简体中文</b> · <a href="README.en.md">English</a>　｜　<a href="#快速开始">快速开始</a> · <a href="#agent-架构">Agent 架构</a> · <a href="docs/README.md">文档</a> · <a href="https://github.com/William-Huang274/FIN_Insight_Agent/releases">版本</a> · <a href="https://github.com/William-Huang274/FIN_Insight_Agent/issues">反馈</a></p>

**FinSight** 是一款可以自托管的金融研究工作台，集成 AI 对话、知识库问答（RAG）、多 Agent 研究、财务分析和 Excel 建模。

如果你用过 Codex，接手一个研究项目就像接手一个已有的代码仓库。Agent 可以在你授权的范围内翻阅材料、检查模型、提出修改。你可以随时追问、纠正方向，最后决定哪些结论值得留下。

如果你也在开发 Agent，可以[跟着一次研究请求读源码](docs/public/agent-architecture.zh-CN.md)，看看 FinSight 怎样选择工具、分派任务，把回答中的一句话追溯到原文。

> 收入增长了 20%，经营现金流却下降了。和上次的判断相比，哪里变了？

![在 FinSight 中提出问题，Agent 查找旧笔记、核对财报并列出需要复查的变化，研究员继续追问期后回款](docs/public/images/zh-CN/agent.jpg)

*工作台界面示例。设备企业、算力场景和对话均为教学示例。下方另有可独立复算的公开案例。*

**1 分 55 秒看完常见操作**　[核对原文](#demo-01) · [同业对比](#demo-02) · [修改假设](#demo-03) · [导出汇报](#demo-04)

[与 Agent 协作](#与-agent-协作) · [知识库与记忆](#知识库与记忆) · [财务分析](#财务分析) · [建模与验证](#建模与验证) · [研究交付](#研究交付) · [案例](#案例) · [部署与运维](#部署与运维) · [Agent 架构](#agent-架构) · [系统架构](#系统架构)

## 与 Agent 协作

### 像对话一样开始研究

把公告、调研纪要或工作簿放进项目，按平常的说法提问。你可以只问一条数据，也可以让 Agent 围绕一个问题连续查找资料、计算和撰写。研究过程中能看到阶段汇报，展开操作可以核对工具收到了什么、返回了什么。

| 你手头的工作 | 可以直接这样问 |
| --- | --- |
| 盘前读公告 | “把昨晚这份公告和上次的指引对一下，哪些数字变了？” |
| 跟踪一个行业 | “新增的几笔订单，有没有和之前公布的采购计划重复计算？” |
| 更新已有模型 | “找出我上季用的工作簿，列出依赖销量假设的公式。先别改。” |
| 准备一场周会 | “把我们最有分歧的两个问题放到一页里，分别列出支持和反对的证据。” |

### 研究进行到一半，也可以改变方向

上面的例子里，应收账款增速高于收入增速。你想先确认客户是否按期付款，可以在运行中补一句 **“先查 7 月实际到账的金额，再决定要不要调整预测。”** 已完成的工作可以保留。若本轮已经结束，接着追问即可。

点击回答旁的 **依据**，查看这一段引用了哪份资料、哪个版本和哪段原文。你可以自己判断，半年报里的数字究竟能支持多强的结论。

![从回答的一段判断打开原文，左边选来源，右边对照引文与披露版本](docs/public/images/zh-CN/proof.jpg)

<a id="demo-01"></a>

**操作演示 01 · 从回答打开原文，再查上次的回款假设**　`0:39`

这里回放一段已保存的示例会话，演示如何查证、起草追问，再从知识库进入项目记忆。

https://github.com/user-attachments/assets/99da4cee-57d6-416d-9a9b-35f2a3bcc03d

### 复杂问题可以交给多个 Agent 分工

例如，想弄清一家公司的扩产计划会不会遇到资金压力，可以把需求、资本开支和融资安排分开查。主研汇总各专题的发现与引用，你再检查其中的分歧。

| 方式 | 适合的工作 | 你来决定 |
| --- | --- | --- |
| 普通会话 | 快速问答、查文件、核对一个数 | 允许访问哪些资料，是否继续追问 |
| 深度研究 | 跨多份资料取证、计算和写报告 | 研究问题、信息截止日、模型与预算 |
| 多 Agent 协作 | 拆分专题、独立复核、汇总成稿 | 角色分工、哪些发现可以采纳 |

可用工作流取决于部署和授权。[研究服务配置](deploy/agent_server/README.md) · [个人研究](docs/public/personal-research.zh-CN.md)

## 知识库与记忆

### 从文件里找答案，也能回到文件里核对

将自己有权使用的年报、公告、行业资料和笔记组织到项目中。通过关键词或已配置的向量检索找到相关材料，打开正文、表头和上下文，再围绕选中的材料提问。归档时记录用途，几个月后仍能看懂当初为什么保存它。

![知识库按文件展示报告与公告，阅读区保留财务表格、章节和原始片段](docs/public/images/zh-CN/kb.jpg)

### 三个月前，我们在担心什么？

把值得继续跟踪的判断、反方意见和假设从会话中摘出来。每条记录可以保留出处、备注和标签。你可以指定哪些内容允许新会话按问题查找，哪些只留作历史，也能查看实际使用记录。

![项目研究记忆中的回款假设、独立意见、跟踪状态和允许回忆的范围](docs/public/images/zh-CN/review.jpg)

新会话能读到什么，取决于项目权限、资料版本和复用设置。允许查找一条记忆，并不保证每次都会命中。[检索设置](docs/public/quickstart.zh-CN.md#知识库与检索配置) · [项目历史](docs/public/research-history.zh-CN.md)

## 财务分析

### 读财报时，把同业和时间放在一起看

同样是上半年，设备甲的经营现金流从 8,000 万元降到 6,000 万元，设备乙却从 6,500 万元升到 7,400 万元。看到这组差异后，可以先查客户结构和付款周期，再判断有没有行业共性。

在已接入的数据库中切换公司和三张报表，选择可比的期间、金额单位和同业。选中一行就能画图，也可以把数据写入工作簿。

![人民币口径的两家公司半年现金流对照，表格下方按同一科目绘制四期柱状图](docs/public/images/zh-CN/plot.jpg)

<a id="demo-02"></a>

**操作演示 02 · 选择同业，把经营现金流画成柱状图**　`0:20`

https://github.com/user-attachments/assets/f66a4fac-808f-443c-8bab-bf6b92bb4d3a

| 常见问题 | 工作台里的操作 |
| --- | --- |
| 两份报表都写着 6 月 30 日，能直接相减吗？ | 查看起止日，区分单季、半年累计和期末余额 |
| 这个指标的口径是什么？ | 对照原表、标准科目和财务字段的计算方式 |
| 哪家公司出现了异常变化？ | 选择同业、切换单位，观察同一指标的跨期趋势 |
| 机构披露和行情能否一起查？ | 按已接入的数据源查看持仓和交易表现，核对日期与覆盖范围 |

工作方法可以迁移到不同市场。可自动取得的报表、持仓、行情和历史区间依赖实际数据源。上图是人民币教学示例，不代表安装后自带全市场数据。

[财务字段和公式](docs/public/financial-fields.zh-CN.md) · [跨期取数](docs/public/period-analysis.zh-CN.md) · [数据来源](docs/public/personal-research-sources.zh-CN.md)

## 建模与验证

### 已有 Excel 模型，从原工作簿接着做

导入工作簿，保留基准版本。你可以自己改动假设，也可以授权 Agent 查找历史工作簿、读取公式和来源，提出改法，再在独立副本上计算。复核时，先看它实际读过哪些单元格，再看改动是否符合原来的业务逻辑。

### 换一个假设，哪些结果会变？

在算力项目教学模型里，可计费利用率的基准是 68%。分别改成 50% 和 80%，观察收入和现金余量如何变化。即使利用率升到 80%，这组假设下仍有约 808 万美元的缺口。下次调研就可以继续追问电价、收费方式和付款进度。

![模型检验把两组利用率情景与基准值并排显示，并列出具体修改的输入单元格](docs/public/images/zh-CN/inputs.jpg)

<a id="demo-03"></a>

**操作演示 03 · 修改利用率，跨表查看收入和现金缺口**　`0:33`

https://github.com/user-attachments/assets/854b6f7d-95ce-4213-99c5-25d2653c94c6

### 怎样判断新公式更好？

用同样的历史区间和实际值比较两版模型。除了平均误差，也要检查大额偏差出现在哪一季，哪些输入在预测当时已经可得。把保留旧版的理由、支持新版的证据和下次验证的条件一起存下来。

[Excel 兼容范围](docs/public/analyst-sheets.zh-CN.md) · [持续跟踪与复盘](docs/public/ongoing-research.zh-CN.md) · [查看可复算案例](#案例)

## 研究交付

### 不建模型，也可以建立自己的行业研究库

接到一个新问题时，把公司、产品和技术路线关联到同一个项目。项目首页能看到当前任务、笔记、工作簿和最近的研究成果。下次打开时，从上次没有查清的地方继续。

![行业研究项目首页，当前工作旁边是近期成果、研究对象、跟踪事项和动态](docs/public/images/zh-CN/sector-home.jpg)

### 从研究任务到一页汇报

例如，客户增购 TPU，是否意味着原有 GPU 订单减少？将采购计划、签约规模和实际部署分别列出，标注每条信息能证明什么、还缺什么。把最重要的反方意见留给会上讨论。

![演示文稿编辑器中的一页研究简报，对照采购计划、合同和实际部署的证据](docs/public/images/zh-CN/sector-deck.jpg)

<a id="demo-04"></a>

**操作演示 04 · 从晨会简报到周会演示，放映并导出 PowerPoint**　`0:23`

https://github.com/user-attachments/assets/335c87f4-896d-4490-b2fe-26ec5ba3e4d1

- **研究底稿**可整理到文件夹，在文档中插入图片、表格和出处，保存不同版本。
- **跟踪与复盘**可记录暂时的判断、不同意见和改判条件，等新披露出现后回看。
- **交付材料**可导出 Word、Excel 和 PowerPoint，在任务中把文件、交接清单和版本记录一起打包。

[完整研究流程](docs/public/analyst-workspace.zh-CN.md) · [版本与交付](docs/public/publishing.zh-CN.md)

## 案例

### Amazon 的新公式值得采用吗？

一个研究员修改了应付账款调整项的权重。七个季度里有四季更准，但如果最怕低估资金缺口，应该选哪一版？从这里可以亲自检查计算结果。

![工作簿公式检查器显示模型输入、季度、单元格和披露编号](docs/public/images/zh-CN/trace.jpg)

| 七季历史回放，单位为百万美元 | 原版 G | 修改版 G |
| --- | ---: | ---: |
| 平均绝对误差 | 5,489.21 | **5,313.68** |
| 最差一季的绝对误差 | **21,199.50** | 21,872.00 |

这个案例展示了为什么同一组结果可以支持不同的研究决定。仓库提供 13 个季度的输入、公式和回放脚本。七期结果只说明这组历史输入下的表现。

在仓库根目录运行 `python examples/amazon-cash/replay.py` 即可离线复算。基础工作台也能从 **开始研究 · 示例和运行设置 → 打开 Amazon 示例** 创建个人副本。

[输入与披露编号](examples/amazon-cash/quarters.csv) · [工作簿操作指南](examples/amazon-cash/README.md) · [历史会话、失败记录与验证边界](docs/public/research-verification.zh-CN.md)

## 快速开始

首次安装需要 Git、Python 3.10+ 和 Docker Compose。建议提前给代码和 Docker 数据所在盘各留至少 12 GB 空间。已有部署请保留密钥和数据，跳过初始化。

```sh
git clone --depth 1 https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

打开 [本机中文工作台](http://127.0.0.1:8765/workspace/projects?lang=zh-CN) 或 [English](http://127.0.0.1:8765/workspace/projects?lang=en)。可以先建项目、编辑文档、打开示例工作簿，无需模型密钥。切换界面语言前请保存编辑内容。

## 部署与运维

### 模型和 API 接入

在 **模型与额度 → API 连接** 里分别管理大语言模型、向量模型和重排模型。接入前检查服务地址和网络。按服务商支持情况测试直连、延迟或向量维度，并查看可同步的余额。余额和工作台内部预算分开管理。

![个人 API 连接设置按对话、向量和重排分开管理](docs/public/images/zh-CN/providers.jpg)

| 使用场景 | 需要额外准备的内容 |
| --- | --- |
| 让 Agent 实际执行研究 | [原生研究服务、LangSmith 凭据和模型预算](docs/public/quickstart.zh-CN.md#发起研究) |
| 在自己的材料中检索 | [文档授权、版本、关键词或向量索引](docs/public/quickstart.zh-CN.md#知识库与检索配置) |
| 团队协作 | [身份认证、HTTPS 和项目访问权限](apps/workbench/README.md) |
| 维护和迁移 | 备份数据库、资料存储及配套密钥，记录部署使用的配置文件 |

自托管时，外部模型仍可能收到授权材料并产生费用。请在调用前检查资料范围和预算。演示中的个人笔记、研究会话和付费数据不会随基础安装提供。

[安装与故障排查](docs/public/quickstart.zh-CN.md) · [模型接入与额度](docs/public/model-access.zh-CN.md) · [组织检索配置](deploy/organization/README.md)

<a id="技术架构"></a>

## Agent 架构

回到开头的问题。分析师补了一句“先核对 7 月回款”。如果会话还在运行，Agent 可以在下一次请求中收到这条要求，接着用已经查过的资料继续工作。找不到收款记录时，研究员仍然可以看到哪些判断缺少依据。

![三种研究路径。普通会话接受补充要求，主研按需分派专题，独立复核检查底稿中的证据缺口](docs/public/images/agent-workflows.zh-CN.svg)

只查一笔回款，普通会话就够了。要分清是合同账期变了，还是客户逾期，主研可以安排不同的 Agent 分别查合同和到账记录。若启用独立复核，复核者还可以追问 **“这笔钱结清的，真是 6 月底那几张发票吗？”** 具体分工取决于任务和配置。

[沿着一次请求读源码](docs/public/agent-architecture.zh-CN.md) · [研究流程与分工](docs/public/agent-architecture.zh-CN.md#研究流程与分工) · [离线验证](docs/public/agent-architecture.zh-CN.md#离线验证)

### 研究记忆与上下文

上次的笔记写着“客户只是晚付了几天”。Agent 可以根据当前问题找到获准回看的记录。要核实这句话，还得打开当时的底稿，找到对应的合同、发票或回款记录。

![历史判断、原始资料和工作簿分别用来追溯假设、检查事实和复算结果](docs/public/images/research-memory.zh-CN.svg)

**你问的时间点也很重要。** 今天复盘时，可以用 7 月回款检验旧预测。要重现 6 月 30 日当时能做出的判断，就得把后来才知道的结果留在预测之外。

[历史记录如何进入上下文](docs/public/agent-architecture.zh-CN.md#记忆与上下文) · [从回答追到原文和单元格](docs/public/agent-architecture.zh-CN.md#证据与工作簿)

## 系统架构

基础安装就能创建项目、整理文件和试算工作簿。要让 Agent 运行研究，再接入 LangGraph Agent Server、模型和获准使用的工具。业务数据与研究执行状态分别保存。

![基础部署包含浏览器工作台、Python 接口和 Java 业务服务。研究服务另行配置运行存储、队列、工具和模型](docs/public/images/system-architecture.zh-CN.svg)

[系统与数据流](docs/public/architecture.zh-CN.md) · [部署研究服务](docs/public/quickstart.zh-CN.md#发起研究) · [工具与数据治理](docs/public/tool-data-governance.zh-CN.md) · [工程验证](tests/contracts/) · [贡献说明](AGENTS.md)

欢迎通过 [Issues](https://github.com/William-Huang274/FIN_Insight_Agent/issues) 分享你希望完成的研究任务，或提交带版本、步骤和脱敏样例的问题。请勿上传密钥、私有研究材料或客户信息。
