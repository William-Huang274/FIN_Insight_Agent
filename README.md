# FinSight · 投研工作台

**追溯依据，检验假设。**

FinSight 是一个可自部署的金融研究工作台。研究员把财报、模型和判断放在同一个项目中，让 AI 查找资料、核对公式和比较方案，自己决定是否采纳。

[English](README.en.md) · [安装](docs/public/quickstart.zh-CN.md) · [图文演示](examples/amazon-cash/README.md) · [技术报告](docs/public/research-verification.zh-CN.md) · [全部文档](docs/README.md)

## 平均误差下降了 3.2%，为什么还要否决这次改模？

假设你负责跟踪 Amazon 的扩建支出。把应付账款变动的调整权重减半后，七个季度里有四个预测更接近实际。基金经理追问，**如果我们最怕低估资金缺口呢？**

![研究员在会话中途改变标准，助手保留已完成的工作，重新给出判断](docs/public/images/amazon-steering.png)

最差的一季，修改版比原版又低估了 **6.725 亿美元**的缺口。研究员可以点开回答旁的数字线索，核对当时的工作簿版本，再决定保留原公式还是继续验证。

| 方案 G · 百万美元 | 原版 | 修改版 |
| --- | ---: | ---: |
| 平均绝对误差 ↓ | 5,489.21 | 5,313.68 |
| 均方根误差 ↓ | 8,701.60 | 8,800.70 |
| 2026Q3 绝对误差 ↓ | 21,199.50 | 21,872.00 |

![从回答回到原版与修改版的单元格、实际值和公式](docs/public/images/workbook-proof.png)

这次演示从 13 季已整理的公开输入开始。公式经过事后设计，七季历史回放不能证明未来表现。点击数字线索可以核对同值记录，不能据此认定整段文字有出处。[输入与原始申报编号](examples/amazon-cash/quarters.csv) · [计算与限制](examples/amazon-cash/README.md)

## 三种体验方式

### 1 · 只复算，不用密钥

安装 Git 和 Python 3.10 以上版本。克隆后，复算只用 Python 标准库，可离线运行。

```sh
git clone https://github.com/William-Huang274/FIN_Insight_Agent.git
cd FIN_Insight_Agent
python examples/amazon-cash/replay.py
```

### 2 · 打开可编辑的工作簿

启动 Docker 和 Compose，在仓库根目录运行以下命令。预检会短暂创建并移除一个测试网络。已有部署应保留原有密钥和数据库，跳过初始化。遇到网段耗尽或磁盘空间不足时，先看[安装与排错](docs/public/quickstart.zh-CN.md)。

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

打开[本机项目页](http://127.0.0.1:8765/workspace/projects)，点 **开始研究 · 示例和运行设置 → 打开 Amazon 示例**。选择第 7、9 行的预测值查看公式，再对照第 18、19 行。无需配置模型。

![带公式的七季预测、逐期误差与两组回测](docs/public/images/amazon-sheet.png)

### 3 · 让 Agent 自己找模型

按照[原生研究指南](docs/public/quickstart.zh-CN.md#发起研究)配置 LangSmith，启用原生服务，再在前端保存个人 DeepSeek 密钥。在项目中新建通用对话，勾选工作簿访问权限。授权包含另存回测副本，模型调用会把获准的内容发给服务商并可能计费。

> 请自己找到 Amazon 工作簿，比较两组公式改动的平均绝对误差。先不要改文件。

等检索完成，点 **补充指令** 调整风险标准。若已经回答完毕，直接追问。[完整演示和独立复算](examples/amazon-cash/README.md)

## 一次研究之后还能留下什么？

| 工作 | 下次可以接着用的内容 |
| --- | --- |
| 建立覆盖 | 保存项目资料和原件版本，区分披露事实、假设与个人判断。[项目指南](docs/public/project-work.zh-CN.md) |
| 跟踪与改模 | 在独立副本试算，回看原公式、偏差和折中条件。[Excel 兼容范围](docs/public/analyst-sheets.zh-CN.md) |
| 复核与交付 | 从观点查到引用，比较报告版本，导出 Word、PDF、PowerPoint 或 Markdown。[交付工作流](docs/public/analyst-workspace.zh-CN.md) |
| 团队研究 | 选择研究方法、分配角色并管理授权与预算。[研究方法示例](examples/skills/source-comparison/SKILL.md) · [组织检索](deploy/organization/README.md) |

用户自行接入有权使用的数据。基础安装不含私人研究历史、完整金融数据库或现成的向量索引。多人登录、组织授权和多 Agent 编排另有[配置要求](apps/workbench/README.md)。[系统架构](docs/public/architecture.zh-CN.md) · [验证方法](docs/public/research-verification.zh-CN.md)
