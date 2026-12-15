# 启动和使用 FinSight

启动后可打开[中文工作台](http://127.0.0.1:8765/workspace/projects?lang=zh-CN)或[英文工作台](http://127.0.0.1:8765/workspace/projects?lang=en)。首次访问时会采用浏览器优先选择的受支持语言。侧栏底部的语言切换会重新加载页面并记住偏好，请先保存修改。资料原文、会话和已保存的工作簿保持原样，服务商返回的信息和部分服务端提示可能保留原语言。

从左栏的项目名称进入研究工作台。展开项目前的小箭头可继续会话，点项目旁的「＋」可新建。如何查看每轮动作、整理证据、保存假设并在下一轮复用，见[个人项目工作指南](project-work.zh-CN.md)。

## 行情与原文对读

研究会话版工作台从市场行情进入。可切换中国内地、中国香港和美国，查看精选股票、债券、场内 ETF 和指数。星号把标的加入当前浏览器的自选。页面每分钟检查一次，公开数据可能延迟。请核对每项报价旁的来源、时间和单位。香港债券的当日逐券参考与统计月报中的历史收益率分开显示。

进入知识库，选择主体和原文。点“与项目文件对读”后可在旁边打开有权限的个人项目文件。点击报告中带下划线的数字可在原文查找，同一数字可能出现在不同科目或期间。点“带入研究问题”可编辑问题和来源线索。组织空间、原有分类浏览和项目入口仍可使用。组件署名、数据使用和独立副本配置见[工作台说明](../../apps/workbench/README.md)。

## 启动工作台

安装 Git、Python 3.10+ 和 Docker Compose。从仓库根目录执行：

```sh
python scripts/deployment/preflight.py
python scripts/deployment/initialize.py
docker compose up -d --build --wait
```

**首次构建前**，预检会显示代码和 Docker 存储盘的可用空间，创建并立即移除一个空的临时网络。远程 Docker 需在宿主机检查。若未识别虚拟盘，请在 Docker Desktop 的资源设置中手动核对存储位置。建议两处各留 12 GB 以上，实际需求随构建缓存与镜像而变。低于 6 GB 或网段申请失败时先解决问题。已有 .env 时跳过初始化，保留原密钥和数据库。

若出现 all predefined address pools have been fully subnetted，先核对本机路由、VPN 和 docker network inspect。选择未占用的私有网段。下面以 PowerShell 为例，替换示例值。macOS 或 Linux 使用 export FINSIGHT_DOCKER_SUBNET=10.248.79.0/24。以后保留相同环境变量，并在每次 Compose 命令中将 -f deploy/network-subnet.yaml 加在最后一个配置文件之后。

```powershell
$env:FINSIGHT_DOCKER_SUBNET = "10.248.79.0/24"
python scripts/deployment/preflight.py
# Only on the first installation
python scripts/deployment/initialize.py
docker compose -f compose.yaml -f deploy/network-subnet.yaml up -d --build --wait
```

进入[项目工作台](http://127.0.0.1:8765/workspace/projects)，创建项目并填写问题。默认服务仅监听本机。初始化会生成数据库连接及凭据加密密钥。部署时一起备份私有设置、密钥和数据卷。升级时沿用同一组设置。

## 登录中断与草稿

若只显示「暂时无法同步模型和额度」，请保留当前页面。页面可见时会逐步延长重查间隔，最长一分钟。也可以点「重新核对额度」。重查只读取权限和余额，保留输入，不会发送问题、启动研究或重复提交设置。明确无权限时请先核对账号与项目。

短暂断网时保留当前页。工作台会重新核对登录，持续无法核实时遮住工作区。资源访问被拒会按权限处理，不会自动重发研究或消息。

如果看到「需要重新登录」，保持原标签页打开，点「在新标签页登录」并使用原账户。回到原页会自动核对，也可以点「已登录，重新核对」。当前标签页中的新研究、项目开题和对话输入及其待上传文件可以随原账户恢复。请单独保存重要内容。刷新、关闭、主动退出或切换账户可能清除未发送的内容，其他表单也可能需要重新填写。

若另一标签页切换了账户，原页会停止原账户的操作，点「进入新账户的工作区」再继续。工作台不会把原草稿带到新账户。登录服务真正到期或撤权时仍须按要求登录。

查看公开网页依据时，「打开发布方页面」会另开网站。网站内容可能已经变化，复核研究时请优先对照当时保存的原文。只有服务返回可验证的公开地址时才提供该链接。

## 发起研究

只在本机单人使用时，可直接看下方「启动原生研究服务」。多人登录需要 uv 和 Docker Compose 2.24.4 或更高版本。

多人工作区可使用本地 Keycloak 登录。在已初始化的仓库中运行以下命令，信任本次生成的 `.secrets/identity/tls/ca.pem` 后打开 [HTTPS 工作台](https://localhost:18866/workspace)。点击注册，完成邮箱、账号和密码设置。登录后的「我的账户」用于维护身份资料，团队内的资料访问由组织、项目及空间角色管理。

```sh
uv run --locked --extra workbench-auth python scripts/deployment/initialize_identity.py
docker compose --env-file .env --env-file .secrets/identity/identity.env -f compose.yaml -f deploy/identity/compose.identity.yaml up -d --build --wait
```

**启动原生研究服务。** 在私有 `.env` 填写 `LANGSMITH_API_KEY`。个人研究可在「账号与设置 → API 连接」保存 DeepSeek 官方连接并确认「用于个人研究」，也可继续使用「个人模型密钥」。其他服务、代理、向量、重排和计费边界见[模型与额度](model-access.zh-CN.md)。单用户本机部署使用以下命令。

```sh
docker compose -f compose.yaml -f deploy/agent_server/compose.native.yaml up -d --build
```

**已启用多人登录时**，请在同一目录改用以下组合命令，并从 HTTPS 工作台进入「新建个人研究」。后续启动保持相同的环境文件、配置文件和 Compose 项目名。

```sh
docker compose --env-file .env --env-file .secrets/identity/identity.env -f compose.yaml -f deploy/agent_server/compose.native.yaml -f deploy/identity/compose.identity.yaml up -d --build --wait
```

单用户部署可直接打开[个人研究会话](http://127.0.0.1:8765/workspace/session)，设置问题、截止日期、附件和研究模式。保存准备草稿可先检查输入。正式启动研究会产生模型服务商费用。普通研究由研究者取证并形成稿件，再交给独立复核者。深度研究适合需要拆分专题、处理反证和汇总多条判断的问题。个人密钥在自己的账户下保存；可用模型以部署实际接入为准。已使用的个人研究模型包括 DeepSeek V4 Flash，组织原生运行可按授权配置 GPT-6.2 Sol high 与 DeepSeek Flash 的组合。

研究附件属于该会话。要让同一项目持续检索某份资料，应从项目资料入口上传，确认正文可查找。组织研究可选用已发布并关联到项目的文件版本，直接用 BM25 搜回原文。向量和重排服务需要另行配置。SEC 等数据源使用部署者自己的联系信息和 API 授权。详见[部署说明](../../deploy/agent_server/README.md)。

外部数据授权填写在私有 `.env`。SEC EDGAR 使用 `SEC_USER_AGENT` 或 `FINSIGHT_SEC_CONTACT_EMAIL` 标识请求者。Alpha Vantage、韩国 OpenDART、同花顺分别读取 `ALPHAVANTAGE_API_KEY`、`OPENDART_API_KEY`、`HITHINK_FINANCE_API_KEY`。这些是部署侧数据工具凭据，与个人研究页面保存的模型密钥分别管理。留空时相应的付费或受限接口不可用。

金融历史查询可以直接给出证券代码和观察日。基金久期以对应日期的事实表为准，保留原文的平均久期或有效久期口径。银行间单券没有相应数据时，已核实同券的沪市收盘和同日基金披露的质押券估值可作为补充。回执分别标记这些参考数值、银行间成交和官方中债估值，缺少原记录的字段留空。

有明确官方身份时，Agent 可先通过 `discover_source_tools` 查看 `query_official_research_data` 的字段，再按 DOI、NCT 编号、美国国债 CUSIP、EIA 电厂编号或 GitHub 仓库和版本标签取证。入口也可定位 SEC 13F 和 N-PORT 批量档案。回执保留发布机构和历史版本核验状态。引用时应核对原件，逐项持仓应定位到具体申报或基金系列。

查加拿大披露时，可给工作台公司英文名、准确报告期末日期和文件类型，例如「查找 Enbridge Inc 截至 2024 年 12 月 31 日单独发布的经审计财务报表」。配置 FinancialFilings 后，工作台可按需查询该供应商的 SEDAR+ 数据，读取匹配的英文年报、中期财务报告和单独发布的经审计年度财务报表 PDF，并核对文件中的发行人与报告期。原版或修订版按供应商的目录标签判断。供应商文件号和阅读回执中的文件标识与监管机构的正式申报号分别记录，供应商没有提供完整的修订历史。可用回执里的定位继续读指定页。

如果供应商没有匹配的原版年报，而该发行人也向美国 SEC 申报，工作台可核对 EDGAR 中对应报告期的原版 Form 40-F，并查同日 Form 6-K 的年报 PDF 附件。回执会标明 SEC 附件及原 SEDAR+ 查询结果。需要加拿大申报身份时，可指定「只查 SEDAR+」。该备用入口只提供确证的原始附件及能查到的 SEC 更正记录。

研究服务从只读挂载的 `/run/secrets/financialfilings.key` 读取供应商密钥，也可用 `FIN_FINANCIALFILINGS_KEY_FILE` 指定密钥文件。已核验的官方档案仍可优先读取。档案目录包含 `manifest.json` 和按官方文档 ID 命名的 PDF，默认容器路径为 `/mnt/finsight-sedar-verified`，也可用 `FIN_SEDAR_VERIFIED_REPORTS_DIR` 指定。登记需核对官方文档类型、发行人、报告期、提交时间、核验日和 PDF SHA-256。档案回执提供官方文档 ID 及页定位，正式申报号按核验状态填写。

已有 Windows 用户环境变量 `OpenDart` 或私有 `.env` 中的 `DART_API_KEY` 可供原生 Compose 复用。部署使用 `OPENDART_API_KEY` 时优先读取该设置。通过工具目录查看 `search_korean_disclosures` 的申报类型、原件归档和附件定位选项。归档回执列出完整 ZIP 的文件、哈希及正文的翻页参数。

在同一工具实例中，使用回执给出的发行人、申报版本和文件哈希继续读，可以直接使用已核验的 OpenDART ZIP。查 EDINET 半年报时保留原问的具体月份。`E` 号定位发行人，`S` 号定位原件。用户允许替代来源时，可以读取跨境上市公司的 SEC 附件，并注明实际提交机构和版本。

`query_official_research_data` 支持 FCA 的半年报 RNS 正文、AFM 和 EDINET 的半年报 PDF，以及 ASX 的 Appendix 4D、4C 和 5B。按各入口要求给出发行人和报告期或公告日。EDINET 半年报的报告期从原件封面核对，目录标题里的完整财年另行保留。只查数值时，优先用 SEC 的 `sec_companyfacts` 或 `read_korean_financial_statements`，并核对报告期、单位、口径和申报号。TWSE 的 `twse_financial_snapshot` 只返回当前快照的原始字段，金额单位与季度或累计口径以对应申报为准。A 股和港股可用 AKTools 获取供应商表格。需要历史时点或正式引用时，用对应日期的监管申报核对。

组织连续研究支持由 GPT-6.2 Sol high 主持、按需调用 DeepSeek Flash 调查。管理员需要为指定组织、草稿和执行准备模型凭据及独立预算。工作台部署文档提供从公开配置开始生成私有设置、授权和检查预算的三条命令。通过检查后，在对应草稿的“模型组合”中选择。[组织模型组合部署步骤](../../apps/workbench/README.md#provision-the-optional-organization-model-combination)

## 知识库与检索配置

**先用原文试一次关键词检索。** 在启用多人身份和原生执行的部署中，加载[组织检索的 Compose 配置](../../deploy/organization/README.md)。登录后将项目文件版本发布到组织空间，关联项目并选入研究准备单。准备执行后，打开「检索本次研究资料」，搜一个原文中出现的词，点「读取原文」。BM25 可直接读取绑定资料，外部检索调用为零。若看不到入口，先检查组织检索是否启用、执行是否已准备；若没有命中，核对选定的版本和正文。项目文件查找目前不覆盖图片或扫描页中的文字。

**按需开启语义检索。** 导出执行获准使用的文本，准备文档向量，发布、校验并登记索引，再在新的准备单中选用该检索版本。在私有 `.env` 中设置 `FINSIGHT_ORGANIZATION_QUERY_EMBEDDING=qwen` 及 `QWEN_API_KEY` 可为新查询生成向量。对具备完整分块索引的版本，可另设 `FINSIGHT_ORGANIZATION_RERANK=qwen`。按组织部署指南执行 `fin up -d` 应用设置。嵌入服务会收到待嵌入的文本，重排服务会收到查询与授权候选段落，这些操作可能产生费用。上传文件本身不会触发付费向量化。[生成、登记与选用索引的命令](../../deploy/organization/README.md#publish-a-release)

## 快捷验证

在仓库根目录使用 uv 和 Python 3.11（公开 CI 使用的版本）执行以下命令。

```sh
uv sync --locked --extra agent-runtime --extra workbench-auth --extra workbench-delivery
uv run --no-sync python -m scripts.dev.verify_public_checkout
```

看到 `Workbench HTTP smoke check passed.` 表示本地测试客户端已验证健康端点，以及缺少服务时就绪端点按预期返回 503。这一步无需启动 Docker 或填写模型密钥。要生成一份合成报告用于检查导出，可追加 `--output-directory .local/sample-report` 并使用尚未存在的目录。在 `apps/workbench/frontend` 运行 `npm ci` 和 `npm run build` 检查前端类型和生产构建。

部署时请保留带摘要的旧版 JavaScript 和 CSS 文件，并保证同名文件内容不变。工作台允许浏览器长期复用这些公开构建文件。更新时先放入新资源，再替换入口 HTML。项目目录每次读取仍按当前权限检查，同一次目录读取可以复用同一会话和固定版本的核对结果。

### 在项目研究工作台浏览与编辑

打开项目后，从研究首页进入「我的研究」「工作计划」「文件与成果」和「跟踪与复盘」。已关联的办公文件可在工作记录里选择「打包交付」，同时下载 Word 交接清单和版本记录。已有项目可直接查阅原记录。参见[从接手覆盖到下一轮复盘](analyst-workspace.zh-CN.md)和[表格、模型与 Excel 互通](analyst-sheets.zh-CN.md)。

#### 发布三张主表供工作台与研究工具共用

已有可信的公开研究库、清单、可读 SEC 申报原件和财务表时，执行下列命令生成独立财务库。输出路径必须尚不存在。

```bash
python -m sec_agent.research_foundation.statement_release LIBRARY.sqlite FINANCIAL.sqlite
```

可选参数 `--reviewed-pdf REVIEW.json` 需安装 PyMuPDF。复核清单按来源编号组织，记录原件摘要、复核日期、单位、倍率、页码、原始行、科目、所属报表和两个列值，每列用同页同期间已有事实编号做锚点。复核前须人工确认原页列序、币种、倍率及期间。发布时再次比对摘要、证据、锚点和数值，拒绝重复写入。纯日期及年份表头移至 `excluded_headers` 备查。未提供清单时不处理 PDF。

在工作台及研究服务中以只读方式提供数据库文件。将生成的 `FINANCIAL.sqlite.json` 中的 `path` 指向服务内的数据库绝对路径，保留两个摘要。将两侧 `FINSIGHT_STATEMENT_RELEASE` 指向受信任的只读清单，或在模块目录放置同名约定文件 `statement-release.json`。未配置时沿用旧库。换版须针对新的基础库重建和复核，摘要不符时拒绝混读。回退时撤下两侧清单配置并重启，原库与历史事实编号不变。

Agent 从资料库公司目录进入科目树，按 `data_kind=financial` 使用 `balance/reported`、`income/reported` 和 `cashflow/reported` 查 SEC 三表。无后缀的报表路径同时保留原有经济分类。查询支持原表行名及标签。按披露日控制可见范围，财年和期间有明确依据时才标记。原表包含比较期、股份及每股数字，按单位、维度、期间和申报分别核对。返回值 `value` 保留标签定义，`statement_occurrences` 中的 `displayed` 为原表方向，`is_current` 表示属于该份申报本期，`in_label` 标识行名内的数字。同一事实可用于多张表，重复列示不可累加。引用前仍须回读原件。没有内嵌标签的文件、未取得的附件和未识别的格式需要另行复核。

在「数据库 → 实体数据」选择已收录数据的公司或投资机构。财报、持仓和交易表现按该主体实际拥有的数据开放。点「同业对比」搜索并勾选最多两家有同类数据的主体，确认后一起更新。财务表可以横向滚动。点顶部「创建图表」或科目行的绘图按钮，选定期间口径、预览折线或柱形后保存。图表保存在当前浏览器，随基准主体和表格切换，拖动分隔线调整高度。缺失或披露有分歧的点留空。「市场行情」按实际收录日期展示价格和成交量。

现金流量表优先读取已保存且可读的 SEC 10-Q、10-K、20-F 和修订件。选择「原表列示」时，系统提取现金流量主表内可识别的本期金额，保留列示符号及期初期末余额。点击金额可核对原文行名、期间、XBRL 标签值及来源。跨期列表汇总各次申报，筛选截止日可缩小范围。选择「标准科目」时使用已归类的结构化数据，金额方向遵循标签定义，支出可为正值。缺少适用原件时仅提供标准科目。两种视图均不推算缺失的单季数。

财报默认按百万显示金额，机构持仓默认显示原值。可切换到亿、百万或原值，币种以表头或行内标注为准。每股数据、股数和成交量各用自己的单位。把鼠标移到科目或数字上可以核对原名、原值和披露信息。点数字查看来源，点带虚线的数值展开多次披露。空格中的横线表示当前已加载记录里缺少对应值。比较公司时，先核对截止日和期间口径，悬停列头可以看到起止日期。

在「底稿与记忆 → 工作底稿」按文件或来源会话查找，点击文件名即可编辑。保存后可重新打开检查正文与修订记录。「研究记忆」查看允许复用的内容和使用记录。「项目动态」可回到近期修改的文件。知识库支持查看已保存的原件与检索摘录。研究归档支持为 PDF 记录入库用途和标签，再决定是否允许复用。

## 用例和部署边界

只想先验证模型，请从[七季现金流案例](../../examples/amazon-cash/README.md)开始。默认 Compose 提供本机项目和编辑工作台。它没有预装私人历史会话、证券数据库、向量索引或模型额度。使用模型需要下文的原生服务和自己的凭据。运行工具合同检查前，请在前端目录运行 `npm ci`、`npm run build` 和 `npm run build:workbook`，确保工作簿回测也能执行。

若 Docker 提示 `all predefined address pools have been fully subnetted`，请在本机核对 Docker 网络和 VPN 路由，再用仅限本次部署的 Compose 覆盖文件为默认网络配置未占用的私网子网。后续启动时使用同一组文件。无需清理其他项目的数据卷。
