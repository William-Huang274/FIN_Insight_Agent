# FinSight · AI 投研工作台

**A self-hosted financial research agent that checks forecasts against the formulas in your workbook.**

从财报分析到模型复核。让 AI 找回旧预测，追到当时的公式和原文，再决定这次要不要改。

[English](README.en.md) · [无需密钥，马上复算](#复算示例) · [安装](docs/public/quickstart.zh-CN.md) · [图文导览](docs/public/tour.zh-CN.md) · [技术报告](docs/public/research-verification.zh-CN.md)

![20 秒界面回放。Amazon 的新版预测平均误差更低，最差一季却额外低估了 6.725 亿美元。](docs/public/images/forecast-review.gif)

**四季更准，最差一季却多低估了 6.725 亿美元的缺口。你会换模型吗？** [逐步核对这次回放](examples/amazon-cash/README.md)

<details>
<summary>播放 20 秒演示，可暂停、拖动或全屏查看</summary>

https://github.com/user-attachments/assets/ec8c287b-939e-44ce-a832-6977fa26cade

</details>

[下载 MP4](docs/public/images/forecast-review.mp4?raw=1) · [对照工作簿](docs/public/images/amazon-sheet.png)

## 复算示例

只需要 Git 和 Python 3.10+。克隆后用标准库即可复算，不用 Docker 或 API 密钥。

```sh
git clone --depth 1 https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

看最后两行的 `G` 和 `G revised`。把应付账款变动的调整权重减半后，七季平均绝对误差下降了 3.2%，但对大额失误更敏感的均方根误差反而上升。

| G 组 · 百万美元 | 原版 | 修改版 |
| --- | ---: | ---: |
| 平均绝对误差 MAE | 5,489.21 | 5,313.68 |
| 均方根误差 RMSE | 8,701.60 | 8,800.70 |
| 最差一季的绝对误差 | 21,199.50 | 21,872.00 |

**为什么这次保留原版？** 在一次真实的 DeepSeek Flash 会话里，研究员让助手自己找工作簿，随后补充“如果最怕低估资金缺口呢？” 助手核对了最差一季，建议保留原版。若只看平均偏差，修改版仍值得继续试。

[![同值线索定位 v1 工作簿。实际值 N5、原版 N7 和修改版 N9 可以逐一核对。](docs/public/images/workbook-proof.png)](docs/public/research-verification.zh-CN.md)

本例用 13 季预先整理的公开数据，评估其中七季。Agent 读取了已有工作簿。数字匹配只帮助定位，需再核对单位、期间和公式。历史回放不能证明未来表现。[公开输入与申报编号](examples/amazon-cash/quarters.csv) · [计算脚本](examples/amazon-cash/replay.py) · [失败记录和限制](docs/public/research-verification.zh-CN.md)

## 没有模型，怎样开始覆盖一个行业？

> 明天周会要回答一个问题。客户增加了 TPU 采购，能证明原来的 GPU 任务迁走了吗？

先把“新增算力用在哪里”和“原有负载有没有迁移”分开。在项目中保存两份披露的日期、出处和不同解释。把判断写进一页简报，再写下什么证据会让你改变观点。下次公告到来，打开原来的分歧继续核查。

[![工作台里的周会汇报。把计划上限和签约容量并列展示，避免重复计算。](docs/public/images/brief-deck.jpg)](docs/public/tour.zh-CN.md#行业周会)

[从接任务到交付的图文导览](docs/public/tour.zh-CN.md) · [工作簿与 Excel](docs/public/analyst-sheets.zh-CN.md) · [文稿、图表和 PowerPoint](docs/public/analyst-workspace.zh-CN.md)

## 在本机打开工作台

首次安装需 Docker Compose。已有安装保留密钥、数据库和配置，跳过初始化。[安装前检查与排错](docs/public/quickstart.zh-CN.md)

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

打开[本机项目页](http://127.0.0.1:8765/workspace/projects)，选择 **开始研究 · 示例和运行设置 → 打开 Amazon 示例**。在工作簿里检查第 7、9 行公式和第 18、19 行指标。无需连接模型。

| 要做的事 | 要准备什么 |
| --- | --- |
| 在示例里改公式、看结果 | 基础工作台即可。行业周会展示的个人项目不随安装导入 |
| 让 Agent 找模型、读公式、接受中途补充 | [启用原生研究服务](docs/public/quickstart.zh-CN.md#发起研究)，配置 LangSmith 和模型凭据，授予工作簿访问权限。此权限含另存副本。调用可能发送授权材料并产生费用 |
| 查找资料、运行多角色研究 | [准备授权资料与索引](docs/public/quickstart.zh-CN.md#知识库与检索配置)，按需配置[组织服务和预算](apps/workbench/README.md)。上面的 Amazon 示例使用普通会话 |

## 给开发者

React 与 TypeScript 提供可编辑工作台，Python API 串联资料与计算，Java 和 PostgreSQL 管理项目权限及版本，LangGraph 执行研究会话。查看[系统架构](docs/public/architecture.zh-CN.md)、[工具与数据治理](docs/public/tool-data-governance.zh-CN.md)、[回归检查](tests/contracts/)和[全部文档](docs/README.md)。

如果想在下次财报季再用这套方法，可以 **Star** 收藏。遇到结果不一致，请在 [Issues](https://github.com/William-Huang274/FIN_Insight_Agent/issues) 附上运行命令、版本和脱敏后的差异。请勿上传密钥或私有工作簿。
