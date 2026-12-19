# RiskLens Agent 技术手册

> 当前版本见 [v4.0.0 系统架构与升级记录](docs/RiskLens_v4.0.0.md)。下文保留 3.4.0 历史说明。

**贷后风控分析工作台 · 3.4.0 · 2026 年 12 月 15 日**

> 月会上，负责人指着两张表问，“都是 11 月，为什么经销商的逾期率只有 4.01%，却贡献了 39.58% 的逾期合同？这两个数字能一起写进报告吗？”

能。这里的“逾期”统一指月末逾期至少 30 天。2026 年 11 月有 3,787 份经销商渠道合同，其中 152 份逾期达到 30 天。**4.01%** 是 152 除以该渠道的 3,787 份有效合同，衡量渠道内部的风险。同期全渠道共有 384 份合同逾期达到 30 天。**39.58%** 是 152 除以全渠道的 384 份，衡量该渠道对逾期合同总数的贡献。

这两个比例共用分子，分母却回答了两个不同的问题。要让 Agent 讲对这句话，程序必须知道用户正在看哪个结果、用哪版数据、按合同数还是按本金统计，还得把两个分母交给模型。最后，写进报告的解读要经得起逐项复核。

本书从这次复盘出发，沿着 [RiskLens 当前源码](risklens/) 追踪每一步。示例取自随项目提供的 [合成合同月快照](sample_data.csv)，不代表真实机构的资产表现。按《大模型Agent笔记》第三章的术语组织内容，每个术语都落到一个业务动作、一段可定位的实现或一次可复查的实验上。

## 阅读导航

| 你要解决的问题 | 建议阅读顺序 |
| --- | --- |
| 我负责业务复核，怎样判断一段结论能否写进月报？ | [01 工作流](#workflow) → [08 数据复核](#data) → [09 指标与看板](#metrics) → [12 报告](#report) |
| 我负责开发，一句话怎样变成工具请求和回答？ | [02 运行时](#runtime) → [03 上下文](#context) → [04 提示词](#prompt) → [05 循环](#loop) → [06 工具网关](#tools) |
| 我想定位答错、记错或引用错误 | [07 检索](#rag) → [10 记忆](#memory) → [16 评测与追踪](#evaluation) |
| 我要复现两个 Skill 或在本机排查问题 | [11 技能引擎](#skills) → [12 报告](#report) → [13 评分卡](#card) → [14 浏览器](#browser) → [15 本机](#computer) → [17 实验](#lab) |

**先约定三个词。** 本书的“账户”按合同号识别，一位客户可以有多份合同。“合同月快照”是一份合同在一个观察月的状态，同一份合同跨月出现多次。“DPD”指逾期天数，DPD30+ 包含刚好 30 天。看到比例时，先找观察时点、入选条件、统计单位和有效分母。

**代码怎么读。** 源码节选保留实际标识符，按阅读需要换行并加注。标为“流程简写”的片段省略外围分支，只用于解释。JSON 示例可直接对照工具协议，明确标注了省略的字段。第 17 章的 Python 实验可以按顺序运行。模型改写与请求回放均标出模拟部分，本次复算没有调用外部模型。

<a id="workflow"></a>

## 01　Agent 与 Agentic Workflow · 一次贷后复盘由谁完成

### 1.1 从问题到证据

**Agent** 是围绕目标推进任务的程序。在 RiskLens 中，大语言模型（LLM）可以根据问题和工具返回的结果选择下一步，本地 Python 程序控制数据访问、执行计算并检查结果。用户则决定哪些修正、数据版本和生成方案可以生效。

同一句“帮我看一下经销商风险”，在不同工作阶段需要不同证据。第一次打开系统时可以讨论分析方法。上传表格后可以核对渠道字段。复核通过后可以计算占比。报告已生成时，则可以直接查阅报告采用的时间范围和章节汇总。

| 业务动作 | 程序处理 | 人需要决定什么 |
| --- | --- | --- |
| “逾期 30 天算不算？” | 本地知识条目解释阈值与分母 | 这套项目口径是否适合本次复盘 |
| “这列本金的单位是万元” | 修改字段方案，验证倍率和目标列 | 数据字典、原件和单位是否一致 |
| “比较 11 月各渠道” | 取批准快照，按渠道分组，返回分子、分母与覆盖率 | 要讨论组内风险，还是对整体风险的贡献 |
| “生成近三个月的月报” | 展示选项，检查实际覆盖月份和章节，确认后生成 | 选择报告范围并核对生成方案 |
| “把这段解释补进第 08 章” | 预览中读取现有章节，校验解读并重建下载文件 | 检查分组归属、趋势和措辞，必要时撤销 |

**Workflow**（工作流）规定了顺序，例如确认字段后才能生成修正版。**Agent Loop**（智能体循环）负责局部决策，例如先查口径，发现还缺实际表现，再请求计算。两者组合成 **Agentic Workflow**。这样，同一份批准数据可以支持多种提问，同时保留清晰的复核责任。

### 1.2 沿一次请求读代码

```text
用户在浏览器输入问题
  └─ app.py → ui_pages/home.py → ui.workspace_page → ui.handle_prompt
       ├─ 已配置模型 → router.route → OPEN_CHAT → main_chat.converse
       │    └─ chat.tool_loop ↔ provider.request ↔ 模型服务
       │          └─ dispatch → 检索知识 / 检查字段 / 计算指标 / 读取结果 / 准备任务
       └─ 本地路径 → 规则和意图匹配 → 查字段、查定义、精确查数、摘要或澄清

用户在页面确认操作
  ├─ 确认字段与修正 → Workspace.confirm_plan → data.correct → 待复核
  ├─ 确认数据，进入分析 → Workspace.approve → ReviewReceipt
  └─ 持有有效批准记录
       ├─ 确认生成看板 → service.build_portfolio → portfolio.build_report
       └─ Skill → 检查选项 → 确认生成 → skill_report 或 scorecard
```

图上半部是一次提问，下半部是跨多次点击的业务流程。两条路径共享 `Workspace`。已经批准数据的用户可以直接做报告或评分卡，无须先生成看板。已打开报告的解读编辑另有一条受限写入路径，见 [12.4](#edit)。

### 1.3 八项基础设施的实际分工

下面按职责划分当前程序。多个职责可以共用一个 Python 进程。“浏览器”和“计算机”两项按实际执行环境说明，分别对应用户操作的页面和运行 RiskLens 的本机。

| 基础设施 | 它回答的工程问题 | 当前实现和边界 |
| --- | --- | --- |
| [运行时引擎 Agent Runtime](#runtime) | 谁推进下一步，何时结束？ | `ui.py`、`main_chat.py`、`chat.py`、`workflow.py` 分别处理入口、工具开放范围、循环和审批，`runtime.py` 负责配额与事件 |
| [工具网关 Tool Gateway](#tools) | 模型点名一个函数，谁决定能否执行？ | 进程内的工具定义、动态白名单、`dispatch` 和 `execute_tool`，最终执行在本地 |
| [技能引擎 Skills Engine](#skills) | 怎样把任务变成可复核、可下载的交付物？ | `skill_view.py` 管选项与确认，两个业务模块各自实现 `check` 和 `generate` |
| [浏览器执行环境 Browser Runtime](#browser) | 输入、图表、确认与下载怎样连接？ | 浏览器承载 Streamlit、输入事件、Plotly 和离线 HTML，操作由使用者发起 |
| [计算机执行环境 Computer Runtime](#computer) | 谁启动进程、读表、训练和保存文件？ | 本机启动器、Python 虚拟环境、受控业务函数与内存文件，模型没有桌面控制权 |
| [数据基础设施 Data Infrastructure](#data) | 哪一行、哪个月、哪个分母可以使用？ | 读取与列治理、修正、快照校验、特征、指标和聚合，知识文件另见 [07](#rag) |
| [记忆引擎 Memory Engine](#memory) | 哪些信息可以沿用，哪些必须失效？ | Streamlit 会话、工作区、最近查询、筛选草稿、组件缓存和版本号 |
| [评测引擎 Evaluation Engine](#evaluation) | 怎样证明查对了、算对了、没有越权？ | 单元测试、模拟协议、页面测试、固定检索题和运行轨迹，按证据层次分别判断 |

### 1.4 第一次动手

1. 在项目根目录双击 `启动RiskLens.cmd`。进入“对话工作台”，选择“使用体验数据”。体验数据从本地加载。
2. 在核对区找到“报表日期”“合同号”“当前逾期天数”“本金未收”。分别确认观察时点、业务主键、期末 DPD 和本金单位。点击“确认字段与修正”。
3. 阅读修正版预览和质量报告。该样例应保留 54,600 条记录，隔离 0 条。确认无误后点击“确认数据，进入分析”。
4. 点击“确认生成看板”，再进入“分析看板”。第二页“客群与渠道”的渠道对比表可以找到经销商的 3,787 和 152。
5. 通过“Skill”选择贷后报告，选择截至 2026-11、近三个月、全部资产、包含渠道和第 08 章，按“检查选项”和“确认生成报告”。对照开篇两个分母。

如果只想查口径，直接打开“知识库”。已连接模型时可勾选“仅检索本地知识库”。该选项只控制这里的查询。配置了模型后，在主对话发送内容或点击“优化提示词”仍可能发起在线请求。

<a id="runtime"></a>

## 02　Agent Runtime · 谁决定下一步

### 2.1 用五个要素描述一次运行

以“按本项目口径，查 2026 年 11 月全部资产的 DPD30+ 本金占比，并说明缺失值处理”为例。

| 运行要素 | 本次取值 | 程序从哪里取得 |
| --- | --- | --- |
| Goal 目标 | 返回一个比例，给出分子、分母及排除条件 | 当前用户问题 |
| Observation 观察 | 项目定义、可用月份、查询结果 | `search_knowledge`、`inspect_capabilities`、`query_metrics` |
| State 状态 | 当前阶段、批准版本、已用工具次数、最近成功查询 | `Workspace` 和 `tool_loop` 的局部状态 |
| Action 动作 | 可以查规则和批准数据，也可要求澄清 | `converse` 为本轮构建的工具列表 |
| Stop Condition 停止条件 | 回答通过检查，或达到预算，或操作给出终止回执 | `model_step`、`tool_step` 和回答检查函数 |

运行时承担的关键工作是把一次模型返回变成一个受控的程序动作。比如模型写出“已批准”，`Workspace.receipt` 仍然为空，指标计算自然无法继续。

### 2.2 在线入口和本地入口怎样分流

[ui.handle_prompt](risklens/ui.py) 先读界面状态，再调用 [router.route](risklens/router.py)。`configured()` 只检查密钥配置是否非空，连通性和参数完整性要等实际请求才知道。

```python
if online or (results_available and request is not None):
    return Route(intent="OPEN_CHAT"), "agent"
```

第一行判断是否把问题交给开放对话。第二行返回意图对象和路径名。主界面传入 `online=online`，已配置时直接进入 [main_chat.converse](risklens/main_chat.py)，不必先让一个分类模型判断用户能不能提问。是否能查数由随后组装的工具决定。

未配置模型时，程序先识别结果摘要和明确规则，再处理可能需要澄清的多任务或敏感修改，适当时查询本地意图索引。下面是离线实测。

| 输入 | 走到哪里 | 会发生什么 |
| --- | --- | --- |
| 最新月DPD30+本金占比是多少？ | `rule → DATA_ANALYSIS` | 已批准时 `quick_metric` 选择最新月，明确清空渠道与地区条件 |
| 导入的这张表规模如何呢 | `vector → DATA_QUERY / shape` | 返回原表行列数。实验列名与 `evaluation.route_check` 一致 |
| 帮我清空本次数据 | `rule → CLARIFY` | 引导使用界面的清除入口，不在聊天里执行 |
| 先看逾期趋势然后生成分析报告 | 多任务检查 | 本地入口需要用户明确当前先做哪项 |

[意图索引](risklens/intent_vectors.py) 将[示例句](risklens/intent_examples.json)做同义词归一化，按连续 1、2、3 个字符提取片段，加权后做低秩投影，最多保留 40 维。相似度还乘以已知片段覆盖率的平方根，以免仅凭几个熟词给出高分。每类取最相似的示例，再比较前两类。

“导入的这张表规模如何呢”得到 `shape` 0.8460，与次名相差 0.2974。程序要求最高分至少 0.56、分差至少 0.12，且首名不能是模糊类，随后还要通过动作规则。这里比较的是**问题与意图样例**。[第 07 章](#rag)比较的是**问题与知识条目**，两套算法独立。

### 2.3 业务状态机与人工复核

```text
未加载数据 EMPTY（界面标记）
    ↓ 上传或体验数据
待确认字段 CORRECTIONS_PENDING
    ↓ 确认字段与修正，生成候选表和质量报告
待复核修正版 REVIEW_PENDING  ── 标记错误，退回修改 ──→ 待确认字段
    ↓ 确认数据，进入分析，生成批准记录
数据已批准 DATA_APPROVED  ──→ 可查指标、可配置两个 Skill
    ↓ 确认生成看板
看板已生成 DASHBOARD_READY ──→ 应用筛选后仍处于此阶段，范围版本递增
```

`EMPTY` 是无工作区时的界面表示。创建 [Workspace](risklens/workflow.py) 后实际起点是 `CORRECTIONS_PENDING`。这里的 **Human-in-the-loop**（人工参与）有明确对象。第一次确认针对修正方案，第二次复核针对修正后生成的文件。若发现倍率错误，应退回修改，重新检查新文件。

```python
# Workspace._approve 节选
if review.get("accepted") is not True:
    raise ValueError("需要显式文件复核通过")
if frame_hash(self.candidate) != self.content_hash or digest(self.corrected_bytes) != self.file_hash:
    raise ValueError("候选数据内容发生变化，请重新输出文件")
```

前两行只接受布尔值 `True`。后两行分别核对内存表和导出字节，任一发生变化都不能沿用原复核。外层 `approve` 还检查会话归属、所处阶段、`artifact_id` 和 `file_hash`。成功后才生成 `ReviewReceipt`。后续读取批准表时会再次校验，详见 [08.4](#receipt)。

本次验证使用 `Python状态机（LangGraph未安装）`。项目也写有可选的 LangGraph 分支。可导入依赖时，`confirm_plan → apply → review_file → approve` 四个节点通过两次 `interrupt` 等待输入，`Command(resume=...)` 恢复，检查点保存在 `InMemorySaver`。这一路径同样调用 `_apply` 和 `_approve`，本次没有执行可选分支。

### 2.4 预算、超时与失败处理

| 生效位置 | 当前限制 | 怎样理解 |
| --- | --- | --- |
| `main_chat.converse → tool_loop` | 一轮最多 7 次模型请求、10 次工具预算、100 秒，单次请求最多 40 秒 | 最后一次模型机会不再附工具。请求超时取剩余时长和 40 秒的较小值 |
| `chat.tool_loop` 函数默认值 | 4 次模型、3 次工具、45 秒，单次 15 秒 | `run_chat` 等调用可采用默认值。在线主入口显式传入上一行的数值 |
| `service.json_gateway(ws)` | 每个工作区经此入口最多 20 次结构化请求 | 字段理解、有数据时的提示词优化等会累计。普通 `converse` 走 `request`，单独记录次数 |
| `runtime.claim_call` | UTC 自然日共享默认 200 次，可由 `RISKLENS_DAILY_CALL_LIMIT` 配置。单会话当日最多 60 次 | SQLite 先登记再发请求，失败也可能占用额度。同会话相邻调用间隔约 1 秒 |
| `provider._call` | `max_tokens=3000`，SDK 自动重试为 0 | 限制一次生成的输出。工具结果与历史的输入规模由各自入口控制 |

`reserve_model_call` 在剩余时间允许且等待不超过 1 秒时，可短暂等待后再申请一次。模型请求的超时与整轮时间检查分别发生在调用边界，本地耗时函数不会因此在第 100 秒被强制中断。

**出错时看哪一步。** 未配置模型仍可查本地定义、核对字段、按明确模式查数和生成文件。已配置但请求失败时，主界面提示错误类型，部分已有看板或报告的总结请求可以附本地摘要。普通对话请求失败后，程序不会自动把所有问题都交给本地规则。入口见 [provider.py](provider.py)、[runtime.py](risklens/runtime.py) 和 [service.py](risklens/service.py)。

<a id="context"></a>

## 03　Context Engineering · 用户说“再看华东”，模型能看到什么

### 3.1 同一句追问，三种对象

如果上一轮查了 11 月本金占比，“再看华东”可能表示重新算一行数据。如果刚才在看板筛选框中选择了 M1 和 M2，它可能表示把华东追加到待确认条件。如果当前正在阅读报告，用户还可能只想知道报告里有没有华东这个分组。

**Context Engineering**（上下文工程）决定本次模型请求带什么信息。RiskLens 用 `entry` 表示入口，用 `focus` 指示当前关注的产物，用 `stage` 表示业务阶段。模型再根据本轮可见的状态和用户措辞决定是否查证。意图仍含糊时应先澄清。

| 上下文层次 | RiskLens 放入什么 | 举例 |
| --- | --- | --- |
| 稳定规则 Stable Context | 主系统指令 `PROMPT`，加入口提示 `hints` 和条件性的 `PREVIEW_HINT` | 询问当前表格式要查字段，涉及月报改写要先读预览 |
| 会话信息 Session Context | 近期问答、阶段、是否存在看板或报告、选中列、当前配置 | 正在配置近三个月报告，尚未点击生成 |
| 检索信息 Retrieved Context | 工具返回的规则、目录、表格分页 | `dpd30_balance` 公式、`D2.2` 渠道表 |
| 本轮临时信息 Ephemeral Context | 当前工具报错、操作回执、校验失败反馈 | 月份不存在，允许修正参数再请求 |

这些层次是理解消息来源的方式。实际传输仍遵循 `system`、`user`、`assistant`、`tool` 四种消息角色。

### 3.2 消息怎样组装

[ui.handle_prompt](risklens/ui.py) 从界面最后 14 条显示记录里挑出带 `conversation` 标志的问答，再把本次提问单独交给 [converse](risklens/main_chat.py)。不会把每一条上传通知和确认消息都当作近期对话。

```python
# converse 节选，省略前面的 info 和工具列表构造
messages = [{"role": "system", "content": PROMPT + hints.get(entry, "") + (PREVIEW_HINT if editing else "")}]
for turn in history[-12:]:
    if turn.get("role") in ("user", "assistant"):
        messages.append({"role": turn["role"], "content": redact(turn["content"], limit=2400)})
messages.append({"role": "user", "content": "当前会话状态（元数据）"
                 + json.dumps(info, ensure_ascii=False)
                 + "\n用户提问\n" + redact(question, limit=8000)})
```

- 第 1 条语句设定系统规则。`hints.get(entry, "")` 只补充当前入口的要求，报告预览满足编辑条件时才增加编辑说明。
- `history[-12:]` 取最近 12 条消息，一问一答通常占两条。只复制用户和助手文本，每条先做有限脱敏，再截到 2,400 个字符。上轮的工具 JSON 不整包重放。
- 最后三行把状态字典序列化后和新问题放在同一条用户消息里。`ensure_ascii=False` 让中文保持可读。当前问题最多 8,000 字符。
- 以上是字符限制，Token 是模型切分和计费所用的单位。相同字符数的中文、数字和 JSON 可能占用不同的 Token 数。

在看板筛选入口中，用户先选 M1 和 M2，后说“再限定华东”。第二次请求的元数据可简化为以下 JSON。

```json
{
  "entry": "filter",
  "stage": "DASHBOARD_READY",
  "dashboard": true,
  "pending_filter": {
    "months": ["2026-09", "2026-10", "2026-11"],
    "stages": ["M1", "M2"]
  }
}
```

`pending_filter` 是尚未应用的草稿。模型看到这段信息可以理解“再”的含义。真正生效的范围查 `ws.filters`。主对话入口也能发起筛选，但续写草稿由 `filter_proposal` 读取之前的状态，不能假设每个入口的元数据都包含同一份草稿。

### 3.3 上下文预算怎样分给表格

同一份体验数据有 54,600 行。如果问题只是“哪个渠道逾期率最高”，模型所需证据通常只有一张按渠道汇总的表。程序把表留在本地，在两个层次上提供信息。

1. **先读目录。** `list_results` 首次建立 [ResultContext](risklens/result_context.py)。`packet` 含关注对象、数据月份范围、看板筛选、五页摘要、报告或评分卡范围、表标题和列名。看板摘要最多保留 2,600 字符。单行表可带 `single_row`，多行明细等下一步请求。
2. **按编号读表。** `read_result` 每次最多 30 行、32 列。序列化行数据超过 9,000 字符时从末尾删行，至少留一行，所以单条极长记录仍可能超过这个值。下一页从实际返回的 `next_offset` 继续。
3. **以组件为中心读数。** “智能解读”入口先传组件名称、单位、定义和观察月。`read_panel` 再取当前组件的筛选和汇总，每次最多 40 行。某些排名和 Vintage 比较在本地计算后附回。
4. **编辑报告时另取快照。** `read_report` 带章节正文和已有解读。对含观察月的表取最后 12 行并按列计算变化，对其他表取前 12 行，最多 16 列。需要其余记录再读结果表。

```python
# ResultContext.read 节选
rows = records(table.iloc[offset:offset+30, :32])
while len(rows) > 1 and len(json.dumps(rows, ensure_ascii=False)) > 9000:
    rows.pop()
```

`iloc` 按位置切片，右边界不包含在内。`records` 把表转换成可传输的行字典，并清理字符串。`pop()` 每次删除末行，保留当前页的起点。若用户指定排序，程序先对整张表排序再分页，百分数字符串先去掉百分号尝试转数值。

### 3.4 上下文隔离与排错

知识库在线入口调用 `converse(None, owner, ..., entry="knowledge")`，即使已加载合同表，这个入口也没有传入工作区。组件入口只拿当前组件。主对话可以看多个已有结果，但得通过产品编号区分来源。**历史有助于理解指代，本轮证据决定数值。**

遇到回答沿用旧月份，可按这个顺序核对。先查看提问所在入口，再看 `list_results` 的 `dashboard.filters` 或报告 `scope`，然后展开 `query_metrics` 的结果参数 `params`。最后比较 `artifact_id`、`filter_revision` 和报告当前版本。如果这些信息显示查的是不同范围，单纯把问题写得更长解决不了口径差异。

<a id="prompt"></a>

## 04　Prompt Engineering 与 Structured Output · 优化一句话会做什么

### 4.1 “优化提示词”是一项可撤销的编辑操作

业务人员原本输入“看下 11 月经销商 DPD30+，按账户，不看本金”。这句话给出了时间、分组和统计单位，还没有说明想怎样看结果。点击“优化提示词”后，编辑模型可以补充输出结构。

**改写示例，供对照，未调用在线服务。**

```json
{
  "optimized_prompt": "请按账户口径列出 11 月经销商渠道的 DPD30+ 合同数、有效合同数和占比，说明缺失 DPD 的处理方式。不展示本金口径。若有多个年份的 11 月，请先让我确认年份。"
}
```

保留了“11 月”“经销商”“按账户”和“不看本金”。新增的是展示次序和年份不明时的处理办法。改写没有替用户选定年份，没有填入未经计算的比例。

### 4.2 从点击到回填

[advisor.optimize_prompt](risklens/advisor.py) 定义了改写目的和输出协议。[ui.composer](risklens/ui.py) 管理草稿与撤销。

```python
# advisor.py 中的输出模型
class OptimizedPrompt(Strict):
    optimized_prompt: str = Field(min_length=1, max_length=8000)
```

`Strict` 在 [models.py](risklens/models.py) 设置 `extra="forbid"`。模型响应只能使用约定字段。`Field` 把字符串长度限制在 1 至 8,000。这个结构检查能拦住错误字段和空字符串，无法判断“11 月”被改成“10 月”是否符合用户原意。

```python
# 按 optimize_prompt 的实际参数拆开写，system 指该函数中的编辑指令
payload = {"original": text[:8000], "fields": field_profile or []}
data = requester(system, payload, prompt_version="prompt-editor-v1")
replacement = OptimizedPrompt.model_validate(data).optimized_prompt
```

第一行带入原文和列画像。没有文件时 `fields` 是空数组。有文件时传入 `profile(ws.raw)["columns"]`，其中包含列编号、标签、缺失数、非空不同值数量和粗略类型。第二行调用编辑模型，指令要求保持原意、数字、时间、限定和语气。第三行把经过校验的新文本取出，供输入框使用。

```python
# 只在请求成功后执行
st.session_state.prompt_history.append(text)
st.session_state.prompt_history = st.session_state.prompt_history[-5:]
st.session_state.pending_prompt = result
st.rerun()
```

第 1、2 行将旧文本压入撤销历史，保留最近五版。第 3、4 行安排下一次页面运行把结果写回输入框。点击“撤销优化”用 `pop()` 取回上一版。实际点击“发送”时才排队执行任务，并清空优化历史。失败时保留原文。

**数据边界。** 优化本身已把待编辑原文和可用的列画像提交给配置的模型。未点“发送”只表示分析任务尚未提交。这里的 `original` 直接切片，不能依赖主对话中的 `redact` 替这一步清理内容。

### 4.3 系统指令怎样变成可检查的输出

RiskLens 有两种常用交互协议。

| 类型 | 典型入口 | 如何约束 |
| --- | --- | --- |
| 单次结构化请求 | 提示词改写、字段理解、筛选变更 | `provider.request_json` 要求 JSON 对象，检查返回是否为空、被截断或无法解析，业务模块继续验证结构与取值 |
| 多轮工具请求 | 主对话、组件解读、知识对话、筛选对话等 | `provider.request` 提供本轮工具定义。模型可给最终文本或返回 `tool_calls`，后者由程序处理 |

以字段纠错为例，用户选中“本金未收”，告诉系统“源文件是元，别乘一万”。下面是 `FieldAdvice` 的一个精简合法响应，`c10` 来自本书合成表的实际列序。

```json
{
  "summary": "本金未收按元保留，请核对源文件单位。",
  "fields": [
    {"source":"c10","meaning":"期末未偿本金","kind":"numeric","target":"closing_principal_balance","scale":1}
  ],
  "questions": [],
  "cell_edits": []
}
```

`source` 绑定本次原表的列，`target` 指向标准字段，`scale` 是原值转换倍率。`advise_fields` 还会核对该列是否在用户选中范围内、源列是否重复、目标是否存在。`proposal_plan` 再对合并后的完整草稿做校验。如果模型顺带修改未选中的合同号，这次建议会被拒绝。**格式合法、业务有效、用户同意是三次不同的检查。**

<a id="loop"></a>

## 05　Agent Loop · 逐轮看一次查口径再查数

### 5.1 一条可重放的执行轨迹

问题是“按项目口径，2026 年 11 月全部资产的 DPD30+ 本金占比是多少？分母怎么定？”此处使用已复核的合成快照。下表固定了模型动作，检索和指标计算调用项目真实函数。第 17 章可以重放这条路径。在线模型也可能把互不依赖的请求放在同一批。

| 步骤 | 消息或动作 | 本步新增证据 |
| --- | --- | --- |
| ① 组装 | `system` 规则 + `user` 状态和问题 | 数据已批准，开放检索和指标工具 |
| ② 第一次模型返回 | `assistant.tool_calls` 请求 `search_knowledge` | 要查哪些词，尚未取得规则 |
| ③ 本地执行 | `role=tool` 返回命中的三个条目 | 本金和 DPD 必须同时有效，分母为零留空 |
| ④ 第二次模型返回 | 请求 `query_metrics`，明确月份和全量范围 | 待校验的指标编号和参数 |
| ⑤ 本地执行 | `role=tool` 返回 `rows` 与 `params` | 分子 42,481,058 元，分母 1,074,691,778 元，覆盖率 100% |
| ⑥ 第三次模型返回 | 返回文本，不再请求工具 | 检查引用和数值后展示给用户 |

**业务答复示例。** 2026 年 11 月，全部资产 DPD30+ 本金占比为 **3.95%**。分子是逾期至少 30 天合同的全部未偿本金 42,481,058 元。分母是同期逾期天数和本金都有有效记录的合同未偿本金 1,074,691,778 元。`[知识:dpd30_balance]`

### 5.2 循环在哪里结束

```text
组装 messages 和 tools
  ↓
model_step 先检查停止条件与预算
  ├─ 编辑已成功或达到上限 → 返回回执或上限提示
  └─ 发起模型请求
       ├─ 收到工具请求 → tool_step 逐项执行
       │    └─ 成功结果或错误写回 tool 消息 → 回到 model_step
       └─ 收到最终文本 → 检查引用、数值和操作声明
            ├─ 可修复且有预算 → 追加反馈 → 回到 model_step
            └─ 通过或无法再修复 → 返回答复或提示
```

[chat.tool_loop](risklens/chat.py) 在本机采用下列 Python 分支。`state` 只服务本轮，包含已调用次数、轨迹、开始时刻、完成标记和待展示文本。

```python
while not state["done"]:
    state = model_step(state)
    if not state["done"]:
        state = tool_step(state)
```

`while` 每次检查是否结束。`model_step` 将模型回复追加到消息列表，解析文本或工具调用。若没有结束，再让 `tool_step` 顺序处理本批请求。即使模型一次提出多个动作，程序也按返回顺序逐项执行。若第二个动作必须用第一个结果才能确定参数，应让模型先看到结果，再发下一批。

### 5.3 怎样把一次工具执行反馈给模型

```python
# tool_step 内部节选，前面已做预算与白名单检查
args = json.loads(tc.function.arguments)
if not isinstance(args, dict):
    raise ValueError("参数必须为对象")
result = dispatch(tc.function.name, args)
```

`arguments` 在协议里是 JSON 字符串。第一行将它解析成 Python 对象。第二、三行拒绝数组或纯文本。第四行由本地程序按函数名分派，`result` 才是工具真正的执行结果。

```python
messages.append({
    "role": "tool",
    "tool_call_id": tc.id,
    "content": json.dumps(result, ensure_ascii=False, allow_nan=False)
})
```

`role` 标记数据来自工具。`tool_call_id` 和先前模型请求的 `id` 一一对应，避免同一批多个结果错配。`allow_nan=False` 要求返回合法 JSON，缺失和未定义值应在序列化前处理。随后再调模型时，消息里已有结果。

### 5.4 失败、修复与停止条件

- **工具参数不合规。** 常见的值、类型、键和下标异常被写成 `{"error":"…"}`，错误文本最多 200 字符。模型可以换用合法月份或先查能力。其他异常仍可能传给上层处理。
- **模型声称已执行。** `verify_action` 检查部分“已更新筛选”“已写入报告”之类的说法是否有回执。判断实际状态要看程序返回的草稿、修订或批准记录。
- **数字不合证据。** 开启 `repair` 时，数值核验失败或动作检查提出反馈，且尚未修复过、调用次数仍有余量、剩余时间大于 7 秒，程序可追加一次反馈。重复失败后给出受限提示，部分 KPI 或仅有看板的汇总场景可回落到本地结果。
- **工具或模型预算将尽。** 工具次数已满或已到最后一次模型机会时，请求不再附工具。已用尽时间或模型次数时结束。非法工具名也可能消耗一次工具额度，轨迹条数与成功次数不能画等号。
- **报告写入成功。** 预览路径把 `finish_on` 设为 `edit_report`。成功后下一次进入 `model_step` 直接使用程序生成的回执，不再请求模型润色执行结果。

<a id="tools"></a>

## 06　Tools、Function Calling 与 Tool Gateway · 谁真正执行函数

### 6.1 从一句“查一下”拆出三份契约

**Tool** 是程序能执行的动作。**Function Calling** 是模型提出动作的协议。**Tool Gateway** 在这里由一组本地函数承担，负责向本轮模型公开工具、检查请求、执行和返回结果。读取这三份契约，就能定位大部分调用问题。

| 契约 | 读哪段代码 | 要确认的事实 |
| --- | --- | --- |
| 向模型声明的接口 | [main_chat.spec](risklens/main_chat.py)、[chat.TOOLS](risklens/chat.py)、[READ_RESULT](risklens/result_context.py) | 工具名、用途、必填参数、类型和枚举 |
| 当前操作范围 | `converse` 中的 `tasks`、`allowed`、`tools` 和 `tool_loop` 的白名单 | 此时此地模型能请求哪些函数，能传哪些任务 |
| 服务端实际执行 | `converse.dispatch`、`chat.execute_tool` 和各业务模块 | 参数能否解析，数据是否批准，版本和范围是否匹配，操作会改变什么 |

### 6.2 五个在线入口实际涉及的十个工具

下表是五个入口的**并集**。右侧给的是解析后的参数对象，空对象 `{}` 也有明确含义。编号随当前文件或结果目录变化，请先读取当前目录。

| 工具 | 作用和调用前提 | 参数示例 | 返回与影响 |
| --- | --- | --- | --- |
| `search_knowledge` | 检索项目定义、字段或规则，各入口可用 | `{"query":"DPD30+ 本金占比的分母是什么？"}` | 证据、来源和知识版本。查询非空，最长 200 字符 |
| `inspect_fields` | 有工作区时读原表结构或统计，允许复核前使用 | `{"operation":"missing","sources":["c9"]}` | 返回字段统计。另有 `list`、`shape`、`distinct`、`format`，显式列参数最多 16 个 |
| `inspect_capabilities` | 查看批准表支持什么计算 | `{}` | 返回可用和不可用指标、原因、月份、维度、最近查询 |
| `query_metrics` | 从批准表计算一个指标，可以按维度输出多组 | `{"metric":"dpd30plus_count_rate","months":["2026-11"],"group_by":"channel"}` | 返回计算和版本证据，成功才更新最近查询 |
| `list_results` | 有匹配版本的看板、报告或 C 卡时读取目录 | `{}` | 返回 `items`、范围、摘要和可读表编号 |
| `read_result` | 读取目录内的组件、报告章节或 C 卡汇总 | `{"id":"D2.2","sort":"DPD30+账户占比","descending":true,"offset":0}` | 返回按列排序的分页结果和下一页位置，排序默认降序 |
| `read_panel` | “智能解读”中读取当前组件 | `{"offset":0}` | 返回本图范围、汇总和可能的本地比较结果，起点须在现有行内 |
| `prepare_workflow` | 用户明确要求启动一项配置任务 | `{"task":"filter"}` | 返回 `pending`。界面继续处理草稿或任务选择，同轮至多接受一个配置任务 |
| `read_report` | 主对话正预览当前批准版本的报告，且焦点是报告 | `{}` | 取各章原文、已有解读和部分汇总行，标记本轮已读 |
| `edit_report` | 满足预览条件并已于本轮读过报告，须单独提交 | `{"scope":"selected","edits":[{"id":"R08","text":"请结合组内占比与逾期合同贡献判断。"}]}` | 写入会话报告的解读，同步刷新下载内容，可撤销一次 |

`inspect_fields.sources` 支持 `c0` 这样的零起始列号或完整且唯一的列名。`list` 可取列编号。对于 `format`、`missing`、`distinct`，用户选中的列或明确点名的列参与本地解析，传入的名称必须能唯一定位到完整列名。

### 6.3 同一句请求，在不同入口能调哪些工具

| 入口或状态 | 可见范围 |
| --- | --- |
| 主对话，未上传 | 检索知识，可准备 `report` 或 `card`。仍可直接回答普通问题 |
| 主对话或纠错，待确认或待复核 | 增加原表检查，可准备 `correction`。没有指标查询权限 |
| 主对话或纠错，数据已批准 | 增加能力检查和指标查询。已有当前版本产物时开放目录与读表。此时更改字段需先回到核对阶段 |
| 主对话，五页看板已生成 | 可再准备 `filter`。普通主对话此时实测共 7 个工具 |
| 主对话，当前报告处于可编辑预览 | 增加读报告和改解读，准备任务中移除重复生成报告的 `report` |
| `knowledge` 知识库 | 只开放 `search_knowledge`，可直接回答 |
| `panel` 组件 | 有有效看板与组件时开放 `read_panel` 和 `search_knowledge` |
| `filter` 筛选 | 有有效看板时可准备 `filter`，也可检索知识 |

表中按普通请求列出可见范围。`protected_action(question)` 命中代批准、越权操作等模式时，还会去掉 `prepare_workflow`。实际校验不能只依赖文本匹配，`tool_loop` 按本轮公告的工具名再做白名单检查。

源码检索时可能还会看到 `set_dashboard_filters` 和 `update_chart`。它们保留在 [chat.py](risklens/chat.py) 的工具定义与执行分支中，当前 `converse` 不向模型开放这两项。五页看板用筛选草稿和界面确认，组件类型固定。直接按 `TOOLS` 或 `TOOL_SPECS` 的长度统计主界面能力会漏掉动态注册的工具。

### 6.4 看懂一份真实接口的 JSON Schema

```json
{
  "type": "function",
  "function": {
    "name": "prepare_workflow",
    "parameters": {
      "type": "object",
      "properties": {"task": {"type": "string", "enum": ["report", "card", "filter"]}},
      "required": ["task"],
      "additionalProperties": false
    }
  }
}
```

这是看板就绪、未打开报告预览时的主对话接口节选，省略 `description`。`enum` 随阶段改变。`required` 要求填写任务。`additionalProperties:false` 约定不接收多余键。因此模型可以提出 `filter`，但不能在这个请求里夹带 `approved:true` 或直接写入筛选条件。

```python
# converse.dispatch 节选
if name == "prepare_workflow":
    if set(args) != {"task"} or args["task"] not in tasks or workflow is not None:
        raise ValueError("请指定一个可用的配置任务")
    workflow = args["task"]
```

`set(args)` 取参数键集合，要求它恰好只有 `task`。再检查任务当前可用且本轮尚未接受同类请求。最后一行只记录待处理的任务名，返回给 `handle_prompt` 决定如何展示。真正应用筛选见 [10.2](#draft)。

### 6.5 走一次指标接口

假设用户已确认分析范围为 2026 年 11 月全部资产。以下为模型协议中的一个调用示例，`id` 是演示标识。

```json
{
  "id": "call_demo_02",
  "type": "function",
  "function": {
    "name": "query_metrics",
    "arguments": "{\"metric\":\"dpd30plus_balance_rate\",\"months\":[\"2026-11\"],\"group_by\":\"month\",\"region\":null,\"channel\":null,\"chart_type\":\"table\"}"
  }
}
```

`metric` 选计算函数，`months` 定观察月，`group_by` 指定按月汇总。`region` 和 `channel` 显式传 `null` 清除可能继承的限制，`chart_type` 只表示展示方式。真正进入 [MetricRequest](risklens/models.py) 的是解析后并与上次参数合并的对象。

```python
# chat.execute_tool 中的 query_metrics 分支，拆分为单行
merged = dict(ws.last_query or {})
merged.update(args)
r = ws.calculate(merged, owner)
ws.last_query = r["params"]
return r
```

前两行复制最近一次成功的查询，以本轮提供的键覆盖旧值。第三行获取批准表并执行计算。第四行只在上一行成功后运行，所以一个不存在的月份不会覆盖上次有效条件。最后返回证据，同时 `Workspace.calculate` 已把结果放进 `ws.results`。

**省略键与传空值不同。** 首次请求的 Schema 要求 `metric`。追问时本地合并逻辑允许沿用已有值，最稳妥的做法是明确传入指标编号。查询“全部资产”须清除旧渠道、地区。业务指标在最终 `months=None` 时默认取最近三个可用月份，`[]` 会被拒绝。若文件有断月，最近三个可用月和最近三个自然月可能不同。

本次实际计算返回以下部分字段。

```json
{
  "metric": "dpd30plus_balance_rate",
  "unit": "比例",
  "months": ["2026-11"],
  "rows": [{
    "group": "2026-11",
    "numerator": 42481058.0,
    "denominator": 1074691778.0,
    "value": 0.039528596821553054,
    "records": 7800,
    "coverage": 1.0
  }],
  "warnings": []
}
```

`value` 以 0 到 1 的比例保存，展示为 3.95%。`records` 是该组记录数，`coverage` 是参与本指标计算的有效记录占比。它们都不能拿来替换本金分母。完整结果还带有 `params`、`data_version`、`result_id`、`artifact_id` 和 `reviewed_at`。

### 6.6 指标编号去哪里找

[metrics.REGISTRY](risklens/metrics.py) 注册了 16 个业务指标。`inspect_capabilities` 会按当前表过滤。此次合成表支持其中 15 个，固定月初 M2 欠款回收率缺少两列金额。注册清单和当前能算的清单必须分别看。

| 指标族 | `metric` 编号 | 使用提醒 |
| --- | --- | --- |
| 账户逾期率 | `dpd1plus_count_rate`、`dpd30plus_count_rate`、`dpd60plus_count_rate` | 以有效 DPD 记录计数 |
| 本金加权逾期率 | `dpd1plus_balance_rate`、`dpd30plus_balance_rate`、`dpd60plus_balance_rate` | 另需有效本金与可比币种 |
| 期末阶段 | `m1_share`、`m2_share`、`dpd_distribution` | M1 为 1 至 30 天，M2 为 31 至 60 天 |
| 迁移与回收 | `m1_to_m2plus_rate`、`migration_matrix`、`m2_recovery_rate` | 明确期初客群和观察窗口，回收率需要对应欠款金额 |
| 规模与画像 | `account_count`、`customer_count`、`principal_balance`、`profile_distribution` | 合同和客户分别去重。画像选可用属性维度，取指定范围内的最新月 |

[adaptive.catalog](risklens/adaptive.py) 还会为灵活表生成 `generic.records`、`generic.missing`，以及按列序产生的均值、合计、直方图和类别分布编号。先读当前能力目录，再选 `generic.mean.<序号>` 等实际编号。通用缺失和分布要求 `group_by="all"`，图型为 `table` 或 `bar`。按原始记录统计时，不能将记录数直接标成客户数。

<a id="rag"></a>

## 07　RAG 与知识库 · “这个分母怎么算”是怎样查出来的

### 7.1 四类知识分别解决什么疑问

**RAG**（检索增强生成）先在项目资料中找证据，再让模型带着证据回答。RiskLens 也支持直接展示条目原文。以下统计来自本次运行 `catalog()`，有效记录共 **243 条**，知识版本 `c22c5696d86a`。

| 文件 | 有效条目 | 业务问题 | 实测命中示例 |
| --- | ---: | --- | --- |
| [metrics.json](knowledge_base/metrics.json) | 22 | DPD30+ 本金占比的分母是什么？ | `dpd30_balance` |
| [fields.json](knowledge_base/fields.json) | 194 | 本金未收是什么字段？ | `field_closing_principal_balance` |
| [quality.json](knowledge_base/quality.json) | 17 | DPD 缺失能填 0 吗？ | `quality_missing_dpd` |
| [dashboards.json](knowledge_base/dashboards.json) | 10 | 五页看板设计思路 | `dashboard_layout` |

194 条字段知识覆盖标准字段与原始宽表治理记录。186 是宽表的源位置数，18 是该宽表选用的位置数。22 条指标知识提供业务解释，16 个注册指标提供通用查数接口，五页看板和报告还有专用计算。三个数字分别统计不同对象。

### 7.2 一条 JSON 就是一个检索单元

条目按一项业务定义组织。下例节选自 `metrics.json`，保留原有字段和值。

```json
{
  "id": "dpd30_balance",
  "title": "DPD30+本金占比",
  "category": "metric",
  "version": "贷后五页口径 v1",
  "source": "docs/五页指标计算字典.md",
  "fields": "合同号、观察月、当前逾期天数、本金未收、币种",
  "terms": ["DPD30+本金占比","dpd30_balance","dpd30","30天","30+","本金口径","本金占比","余额口径"],
  "formula": "分子为 DPD≥30 的合同期末未偿本金之和，分母为同期 DPD 与本金均有效的合同未偿本金之和",
  "handling": "金额按同一币种和单位计算，分母为零时留空。分子的金额是这些合同的全部未偿本金"
}
```

- `id` 用于去重与引用。`category` 和 `pages` 可以限定检索范围。`source` 指向[五页指标计算字典](docs/五页指标计算字典.md)。
- `terms` 是可以命中的词和别名。把新问法只写进正文，不一定能改善检索。
- `formula`、`handling` 和 `fields` 分别解释计算、异常处理和数据前提。这里没有任何一笔合同的本金余额。
- `dpd30_balance` 是知识条目 ID。计算时用 `dpd30plus_balance_rate`，在表里读 `closing_principal_balance`。三层名称不能混用。

[knowledge_catalog.py](risklens/knowledge_catalog.py) 用 `KnowledgeRecord` 检查编号、类别、版本、来源、词表和正文或公式。跨文件重号会报错，只有 `active` 进入检索。程序拼接正文、公式、处理规则和所需字段为 `text`。文件名和原始内容共同计算 SHA-256，前 12 位标记整库版本。单条 `version` 是编辑者写的业务版本，两种版本用途不同。

`catalog` 以文件名、修改时间和大小组成缓存签名，`_read_catalog` 最多缓存两组。修改规则后，既要核对知识版本，也要核对 [features.py](risklens/features.py) 和 [metrics.py](risklens/metrics.py) 的计算。改 JSON 不会自动重写公式函数。

### 7.3 手算一次关键词排序

检索问题取 **DPD30+ 本金占比的分母是什么？**。[retrieve](risklens/knowledge.py) 先做 Unicode NFKC 归一化、转小写、去空白，再取前 4,000 个字符。它识别问题中的 DPD 阈值，在 1、30、60 天的对应指标族中排除冲突阈值。类别和指定页面不匹配的条目也被过滤。

```python
terms = {normalized(term) for term in doc["terms"] if len(normalized(term)) >= 2}
matched = [term for term in terms if term in q]
if not matched:
    return 0
score = sum(min(len(term), 12) for term in matched)
```

第一行用集合去重，忽略不足两个字符的别名。第二行做子串匹配。第三、四行说明没有任何命中词就得零分。最后一行把命中词长度相加，每个词最多计 12 分。长短词同时命中可以一起计分。

| 实测排名 | 命中 ID | 本题命中词与加分 | 手算分数 |
| --- | --- | --- | ---: |
| 1 | `dpd30_balance` | `dpd30+本金占比` 10、`dpd30` 5、`30+` 3、`本金占比` 4，加标题 25、本金 8、阈值 12 | 67 |
| 2 | `dpd30` | `dpd30` 5、`30+` 3，加阈值 12 | 20 |
| 3 | `quality_denominator` | `分母` 2 | 2 |

本题还包含“的分母是什么”，整句没有与某个别名完全相等，因此没有另加 40 分。若缺少“本金、余额、金额”等提示，本金类条目在对应分支扣 3 分。字段源位置和源列名还可以触发字段专用加分。程序按得分降序取正分项，默认前三条，单次最多 16 条，返回副本。上表分数按源码推算，接口返回条目本身。排序分数不表示答案正确概率。

### 7.4 证据在什么时候进入模型

| 使用场景 | 实际检索方式 | 交给下一步的内容 |
| --- | --- | --- |
| 知识库勾选“仅检索本地知识库”或未配置模型 | `ui.knowledge_panel → retrieve` | 展示原文、ID、来源和版本。没有生成步骤 |
| 本地主对话命中定义意图 | `answer_lookup → definition_reply → lookup(limit=1)` | 取首条正文。首条错误会直接影响答复 |
| 在线主对话或知识、筛选、组件等入口 | `converse → tool_loop → search_knowledge → lookup` | 模型可以决定是否检索和使用哪些关键词。不同调用的命中按 ID 合并 |
| 在线字段理解 | `advise_fields → build_context(..., "fields")` | 主问题最多先取 4 条，补映射、治理、DPD 缺失、粒度四条规则，再按相关列名各取首条，去重后至多 32 条、约 24,000 字符 |
| 组件解释辅助函数 | `panel_payload` 可以调用 `build_context(..., "panel")` | 可按组件标题、定义、列名和页面补知识。当前已配置模型的组件对话先用 `with_knowledge=False`，随后按需查库 |

`build_context` 的非字段阶段总上限为 16 条、约 18,000 字符，按 `len(str(doc))` 扣减。这个预算属于该组装函数，不能当成所有在线工具调用的总预算。字段自动理解也有入口条件，体验数据、已选择 Skill 的首次载入以及未配置模型的路径先使用本地候选。

### 7.5 引用校验能证明到哪一步

工具把正文放进 `evidence`，把 ID、标题、类别、版本、来源放进 `sources`。模型可以写“分母只纳入 DPD 与本金共同有效的合同 `[知识:dpd30_balance]`”。页面通过 [render_knowledge](risklens/knowledge_view.py) 展示检索依据。

```python
# main_chat.check_answer 节选
ids = {d["id"] for d in docs}
text = re.sub(r"\[知识:([^\]]+)\]", lambda m: m[0] if m[1] in ids else "", text)
```

第一行建立本轮证据 ID 集合。第二行只保留集合中的引用标记，其他标记被删除。独立的 `knowledge.answer(question, requester)` 则要求结构化 `answer` 和 `sources`，用 `validate_sources` 拒绝空引用或越界 ID。两条路径对坏引用的处理不同。

**还要复核语义。** 若模型引用真实的 `dpd30_balance` 却说分母是合同数，ID 检查仍可通过。若问题是“本公司对逾期账户的客服电话是什么”，本地检索可能命中“电话”字段的治理说明，该条目无法提供客服电话。遇到这种情况应打开来源，检查正文能否直接回答问题。更多失败示例见 [16.2](#retrieval-eval)。

<a id="data"></a>

## 08　Data Infrastructure · 一份合同表怎样变成可计算的数据

### 8.1 一张表有三种形态

| 形态 | 存在哪里 | 可以用来回答什么 |
| --- | --- | --- |
| 读入后的原表 | `ws.raw` | “报表日期长什么样”“月初逾期天数有多少空值”。已按源列治理规则选择列 |
| 修正候选表 | `ws.candidate` | 检查日期、单位、字段对应关系、缺失处理和隔离记录。等待复核 |
| 已批准快照 | 经 `ws.approved_frame(owner)` 读取的副本 | 计算指标、生成看板和两个 Skill 的文件 |

本书体验表从 2025-11 到 2026-11，每月新增 600 份合成合同。第一月有 600 行，第二月 1,200 行，最后一个月 7,800 行。13 个月合计 `600 × (1 + 2 + … + 13) = 54,600` 条合同月快照。11 月有 7,800 份合同、6,673 位去重客户。业务复核时应先说明报告的是哪一个数字。

### 8.2 读取、选择列和映射字段

[data.read_upload](risklens/data.py) 接受 CSV 和 XLSX。界面允许选择 CSV 编码 `utf-8-sig` 或 `gb18030`，Excel 可以选择工作表。单文件上限 48 MiB，最多 100,000 条数据行、200 个源字段，治理后保留 1 至 100 列。空表头、重复表头和超过 100 字的字段名会被拒绝。Excel 还检查工作表数量、解压规模和公式单元格。

原始值优先按字符串读取，以保留合同号前导零。列选择先于工作区创建。[governance.py](risklens/governance.py) 用 `SOURCE` 保存 186 个已知源位置，再用 `SELECTED` 指出 18 个参与分析的位置。

```python
# keep_columns 节选
return [name for name in columns
        if SOURCE_IDS.get(normalized(name)) in SELECTED
        or normalized(name) not in SOURCE_IDS]
```

第一行按输入顺序检查列名。第二行保留项目宽表明确选用的字段。第三行保留字典外的新字段，以便做通用分析。已知且未选用的列被跳过。**未知列名仍会保留**，例如一列换了别名的敏感信息可能不在字典中。上传前应先确认保留字段是否必要。

| 宽表位置 | 本次体验表列号 | 源字段 | 标准字段 | 用途 |
| ---: | --- | --- | --- | --- |
| 1 | `c0` | 报表日期 | `snapshot_date` | 抽取月末截面并派生 `month` |
| 3 | `c1` | 合同号 | `account_id` | 合同月唯一键、迁移和观察窗配对 |
| 25 | `c4` | 渠道归属 | `channel` | 对比直营、经销商、平台合作 |
| 52 | `c7` | 客户往来编码 | `customer_id` | 在指定范围内去重客户 |
| 84 | `c9` | 当前逾期天数 | `closing_dpd` | 月末风险阈值、迁移终点 |
| 107 | `c10` | 本金未收 | `closing_principal_balance` | 敞口与本金加权分母 |
| 109 | `c11` | 逾期合计 | `arrears` | 当前逾期欠款 |
| 175 | `c17` | 月初逾期天数 | `opening_dpd` | 固定月初客群和迁移起点 |

“宽表位置”由源字典固定。`c10`指本次载入表的第十一列。用户调换上传列顺序后，源位置定义可以保持不变，列号可能变化。`initial_draft` 为歧义名称保留未映射状态，例如仅叫“DPD”时还需区分月初与月末。

### 8.3 哪些修正会影响结论

**金额单位。** 业务确认“剩余本金_万元”为万元后，才适合把目标指向期末未偿本金并设置 `scale=10000`。确认原值为元则用 `1`。对同一列统一乘倍率可能不改变比例，却会让金额相差一万倍，因此不能只靠占比判断单位正确。

**缺失和特殊码。** `keep` 留空，`exclude` 把含该列缺失的行隔离，`unknown` 对适用的类别填“未知”，`fill` 要求明确填充值。DPD 必须为非负整数。勾选特殊缺失会识别 `999`、`-999` 及其 `.0` 形式，`9999` 仍会被 DPD 检查拒绝，需核对来源。体验表月初 DPD 有 7,800 个空值，在合成器里对应合同首个观察月，不能直接把这些记录当作月初正常。

**单元格修正。** 以下是说明格式的假设案例，只有核对原件后才能填入确切值。

```json
{"source":"c9","row":12,"old_value":"999","value":"29","reason":"逐笔核对源记录后的更正"}
```

`row=12` 使用含表头的表格行号，数据位置为 `iloc[10]`。程序验证列号、位置、原值和是否重复编辑，随后在工作副本上更改。原值比对能阻止改错版本，但不能证明新值真实，后者需要业务人员核实。

**时间和粒度。** 对源名为“报表日期”并映射为 `snapshot_date` 的分支，非自然月末记录会被隔离。其他日期映射不能一概假定有同样处理。`month` 的取值顺序为已映射月份、观察日期、明确填写的单截面月份。若合同号和月份都存在，重复合同月会被拒绝。没有合同号而有客户号和月份时，改查客户月重复。

修正后，项目检查关键标识、月份、年龄、回收额是否超过对应期初欠款等条件，再生成修正清单和隔离记录。体验表从 18 列变为 21 列，新加入 `month`、`age_band` 和 `currency`。默认币种为 CNY，使用实际文件时需确认原始币种与金额单位。

<a id="receipt"></a>

### 8.4 一次批准如何绑定到具体版本

| 标识 | 如何形成 | 防止什么混淆 |
| --- | --- | --- |
| `raw_version` | 来源摘要与读入表内容摘要共同计算 | 原文件、工作表或读入内容变化 |
| `content_hash` | 标准化后的候选表序列化计算，灵活表还包括标签与类型元数据 | 内存中的表值或关键元数据发生变化 |
| `file_hash` | 修正版 CSV 字节摘要 | 用户复核的导出版本与后续使用的文件不同 |
| `artifact_id` | 原表版本、文件摘要、修订号和排序后的方案 JSON 共同计算，取前 24 位 | 退回后即使文件恰好相同，也可区分新旧方案 |
| `receipt` | 保存 `artifact_id`、`content_hash`、`owner` 和批准时间 | 识别当前会话批准了哪个产物 |
| `result_id` | 业务查询由数据版本和规范化参数计算，取前 16 位 | 区分同表不同请求。它不能替代批准记录 |

```python
# Workspace.approved_frame 核心逻辑，错误文案简写
self._owner(owner)
if self.receipt is None or self.stage not in ["DATA_APPROVED", "DASHBOARD_READY"]:
    raise ValueError("尚未复核")
if (self.receipt.artifact_id != self.artifact_id
        or frame_hash(self.candidate) != self.receipt.content_hash
        or digest(self.corrected_bytes) != self.file_hash):
    raise ValueError("数据或文件已改变，旧批准失效")
return self.candidate.copy(deep=True)
```

第一步确认调用者属于该会话。第二步检查阶段和回执是否齐备。第三步同时核对产物编号、表内容、文件字节。最后返回深拷贝，减少后续聚合对已复核数据的影响。摘要能检测内容变化，数据来源和业务真实性仍由复核人判断。

<a id="metrics"></a>

## 09　指标计算与五页看板 · 同一批合同为什么有多个答案

### 9.1 先手算一个会暴露错误的例子

假设以下五份合同属于同一币种、同一个月。空白表示未观测到。

| 合同 | 期末 DPD | 未偿本金（元） | 进入账户分母 | 进入本金分母 | 判断依据 |
| --- | ---: | ---: | --- | --- | --- |
| A | 0 | 100 | 是 | 是 | 正常合同也进入分母 |
| B | 30 | 300 | 是 | 是 | 达到 DPD30+，仍处在 M1 |
| C | 60 | 100 | 是 | 是 | 达到 DPD30+ 和 DPD60+ |
| D | 缺失 | 500 | 否 | 否 | 逾期状态未知 |
| E | 31 | 缺失 | 是 | 否 | 能确认逾期，无法确认敞口 |

**账户占比**为 B、C、E 三份除以 A、B、C、E 四份，等于 **75%**。**本金占比**为 `(300 + 100) ÷ (100 + 300 + 100) = 80%`。D 的 500 元仍可进入单独统计的未偿本金总额，但不应进入 DPD30+ 本金占比的分母。由此可见，直接用看板总本金做分母有时会得出错误结果。

```python
# features.delinquency_rate 的核心计算
required = ["closing_dpd", "closing_principal_balance"] if weighted else ["closing_dpd"]
valid = frame.dropna(subset=required)
hit = dpd_flags(valid.closing_dpd, threshold)
if weighted:
    principal = valid.closing_principal_balance
    return Rate(float(principal[hit].sum()), float(principal.sum()), len(valid))
return Rate(int(hit.sum()), len(valid), len(valid))
```

- `required` 指明该口径要求哪些字段同时有效。`dropna` 在同一个样本集合上确定分子和分母。
- `dpd_flags` 使用可空整数和 `ge(threshold)`，即大于或等于阈值。刚好 30 天会命中。
- 加权分支对命中合同的**全部未偿本金**求和，再取所有有效合同的本金和。账户分支统计命中条数。
- `Rate` 保存分子、分母和有效观测数。仅分母大于零时 `value` 才返回商，其他情况返回 `None`，不能显示为 0%。

### 9.2 用真实合成快照检查趋势

报告按 2026 年 11 月为截至月，覆盖近三个自然月。以下为 [skill_report.generate](risklens/skill_report.py) 第 03 章与 [portfolio.summary_table](risklens/portfolio.py) 的复算对照。

| 月份 | 合同数 | DPD30+ 合同数 | DPD30+ 账户占比 | DPD30+ 本金占比 | DPD60+ 账户占比 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026-09 | 6,600 | 350 | 5.30% | 4.43% | 2.74% |
| 2026-10 | 7,200 | 393 | 5.46% | 4.60% | 2.97% |
| 2026-11 | 7,800 | 384 | 4.92% | 3.95% | 3.26% |

11 月 DPD30+ 账户占比较 10 月下降约 **0.54 个百分点**，DPD60+ 账户占比却上升约 **0.28 个百分点**。前者按 `384/7800 − 393/7200` 计算，后者按 `254/7800 − 214/7200` 计算，最后乘 100。分子和分母先保留完整精度，最后再显示两位小数。从已四舍五入的 3.26% 与 2.97% 直接相减会得到 0.29，差异来自显示精度。

业务上可以报告“30 天以上占比回落，60 天以上占比上升”，再要求查看迁移和新增合同构成。仅凭这张汇总表无法把变化归因于某个渠道或某项催收政策。

### 9.3 五页由同一份批准数据产生

`build_portfolio` 先读批准表，校验月份、维度取值和阶段，再通过 `portfolio.build_report` 生成 `Report`。其中 `pages` 是五个组件列表。每个 `Panel` 带标题、种类、聚合表、口径说明、单位和变化提示。本次全量体验表五页分别有 **7、7、5、5、4** 个组件。

| 页面与函数 | 业务问题 | 本次可核对的证据 |
| --- | --- | --- |
| 资产质量总览 `overview` | 合同规模与风险敞口怎样变化？ | 11 月 7,800 份合同，DPD30+ 账户 4.92%，本金 3.95% |
| 客群与渠道 `segments` | 组内风险与风险贡献是否一致？ | 平台合作组内账户占比 6.61%，经销商 4.01%。后者逾期合同数更多 |
| 逾期迁移 `migrations` | 月初合同到月末去了哪里？ | 月初 M1 有 298 份，168 份恢复正常，130 份转到 M2 |
| 催收与回收 `collections` | 分案、承诺与实际回收各有多少？ | 已分案 479 份，已分案合同承诺率 43.01%，核后累计回收 125,320 元 |
| 放款批次 Vintage `vintage` | 同样经历两个月的不同批次表现怎样？ | 2026-08 批次 MOB2 为 5.00%，2026-09 批次为 4.83%，2026-10 批次尚未到 MOB2 |

缺少某个组件所需的字段或有效观测时，其他满足条件的组件仍能展示。若缺合同号或观察月，五页报告可能为空。当前看板金额合计要求范围内币种完整且唯一，否则去掉金额相关列。核后累计回收是一笔截至月末的累计金额，不能把各月末累计数相加。承诺状态也不等于实际收到回款。

### 9.4 三个最容易读错的地方

**一是迁移分母。** 看板月初 M1 转 M2+ 的恶化率为 `130 ÷ 298 = 43.62%`，这里包括跳到更深层级的合同。看板期初档位内保留期末未知去向。若月初 DPD 整体不可用，看板可按同合同相邻自然月末配对，使用期初归属，无法匹配的期末单列未知。不能跳过缺失月份硬连。

报告第 04 章先用本月月初 DPD，缺失时按合同补上个自然月末，再限定期初期末均有效的可配对合同。它分别展示“转入下一档”和“转入任一更深阶段”。本次两项恰好相同。假设另一个样本中，期初 M1 有 10 份，3 份到 M2、1 份到 M3、5 份恢复正常、1 份期末未知。看板恶化率为 4/10，报告下一档滚动率为 3/9，报告进入更深阶段为 4/9。口径差异足以解释三个数。

**二是分组贡献。** 看板渠道表的“逾期本金贡献率”按本金算，报告第 08 章的“风险贡献占比”按合同数算。合成数据中经销商渠道可以同时出现三个正确结果。

| 结果 | 分子 | 分母 | 比例 |
| --- | ---: | ---: | ---: |
| 经销商组内 DPD30+ 账户占比 | 152 份 | 经销商有效合同 3,787 份 | 4.01% |
| 经销商对 DPD30+ 合同数的贡献 | 152 份 | 全渠道逾期达标合同 384 份 | 39.58% |
| 经销商对 DPD30+ 本金的贡献 | 16,713,387 元 | 全渠道逾期达标合同本金 42,481,058 元 | 39.34% |

**三是 Vintage 留空。** 放款批次固定在放款月有快照的合同，MOB 是观察月距放款月的自然月数，放款当月为 MOB0。累计 DPD30+ 统计截至该月龄至少一次月末达到阈值的合同。已命中过就能确认事件发生。判定从未命中则需要截至该月龄有完整的有效观察。

```python
# portfolio.vintage 节选，age 是本次要比较的月龄
count = np.searchsorted(hits, age, side="right")
coverage = (count + misses.get(age, 0)) / sizes
value = count / sizes if coverage == 1 else np.nan
```

第一行在已排序的首次命中月龄中统计不晚于当前月龄的合同数。第二行加上有完整观察且尚未命中的合同，再除以批次起始合同数。第三行提取了源码写入表格的条件表达式，覆盖不完整就留空。尚未到达的月龄也没有可比较的值。2026-10 批次到 11 月只经历 MOB1，不能把它的空白 MOB2 排在 4.83% 之前。

<a id="memory"></a>

## 10　Memory Engine · 记住对话，也要知道何时忘记

### 10.1 分清 Session、State、Workspace 与 Working Memory

`Session` 是一次页面会话，`st.session_state` 在页面重跑之间保存对象。`State` 是程序据以判断下一步的结构化状态。`Workspace` 集中持有本次文件、候选表、批准记录和结果。`Working Memory` 是为当前任务暂时保留的上下文，例如最近查询与筛选草稿。

| 信息 | 写入时机 | 读取和失效方式 |
| --- | --- | --- |
| `chat_display` | 用户提问、程序反馈、工具答复 | 页面展示历史。主对话只挑最近的会话消息，换掉已有数据集时清空原显示历史 |
| `ws.last_query` | `query_metrics` 成功计算后 | 供后续查询继承，失败不覆盖。退回重新核对会失效 |
| `filter_dialog` | 用户创建或补充对话筛选草稿 | 保存最近 6 条消息，按 `artifact_id + filter_revision` 判断能否继续用 |
| `knowledge_turns` | 在线知识入口完成一问一答 | 保留最近 12 条，独立于主对话。载入新数据或重置时清除 |
| `panel_interpretations` | 首次解读某一版本、范围和内容的组件 | 以知识版本与组件载荷的摘要为键，最多缓存 80 项，每项保留最近 60 条追问消息。实际发给模型仍受入口历史限制 |
| `skill_review` 与 `skill_outputs` | 检查选项，以及生成任务产物时 | 将任务名和数据产物编号配对。改选项后旧检查失效，切换文件会清理旧产物 |
| `ws.events` | 阶段变更、路由、请求、对话结束 | 仅保留最近 100 条运行事件。它是排查记录，不能用来恢复整张表 |

在应用内切换页面可以沿用当前会话，刷新、新会话或进程重启可能中断这些状态。需要留存的报告、评估表和看板应在退出前下载。本机的调用登记与项目知识文件各有独立用途，不能依靠它们恢复客户任务。

<a id="draft"></a>

### 10.2 连续两句话怎样合成筛选草稿

第一句“最近三个月，只看 M1 和 M2”，第二句“再限定华东”。本次调用 [filter_proposal](risklens/conversation.py) 和 [propose](risklens/dashboard_filters.py) 得到如下草稿。

```json
{
  "months": ["2026-09","2026-10","2026-11"],
  "stages": ["M1","M2"],
  "region": ["华东"]
}
```

同一维度的多个值取并集，跨维度取交集。相当于“华东，且 11 月末在 M1 或 M2”。看板先按所选最新月定合同，再看这些合同的历史。9 月、10 月未必已出现所有 11 月入选合同，更不要求它们在每个历史月份也处于 M1 或 M2。

主对话转来的筛选请求优先尝试本地语法，必要时再用模型解析。看板内的在线筛选对话先取得 `prepare_workflow(task="filter")`，再让结构化请求生成 `changes`。程序只接受当前数据中真实存在的维度和值。空数组表示清除这一维度，没提到的维度保留。该步骤结束后等待界面确认。

```python
# portfolio_view.filter_toolbar 中 apply 的关键路径
if expected != (ws.artifact_id, ws.filter_revision):
    st.session_state.pop("filter_dialog", None)
    return
build_portfolio(ws, owner, filters)
```

第一行将发起草稿时的数据编号和筛选修订号与当前值比较。任一变化就丢弃过期草稿。二者一致且用户点击“确认应用到五页看板”后，才重新计算。手工多选框走“应用筛选”，按钮“重置筛选”会直接应用空筛选。

### 10.3 同一个月的三个本金占比

| 请求对象 | 11 月合同数 | DPD30+ 本金 / 有效本金（元） | 结果 |
| --- | ---: | ---: | ---: |
| 全量批准数据 | 7,800 | 42,481,058 / 1,074,691,778 | 3.95% |
| `query_metrics` 显式限定华东 | 1,507 | 7,561,498 / 209,545,217 | 3.61% |
| 看板应用上面的月份、阶段和华东草稿 | 90 | 3,486,683 / 13,141,682 | 26.53% |

第三行先按月末逾期阶段选了客群。其 9 月、10 月、11 月分别观测到 78、88、90 份合同。它只能描述这组入选合同，不宜拿 26.53% 代表华东全部资产。

`query_metrics` 沿用的是 `last_query`，不会自动继承 `ws.filters`。它的 `MetricRequest` 也没有 `stages` 参数。要解释当前筛选后的看板，可以使用 `list_results → read_result` 或在对应组件打开“智能解读”。报告和评分卡同样按自己的选项读取批准表，核对时先读各自的 `scope`。

<a id="skills"></a>

## 11　Skills Engine · 两个业务技能怎样编写

### 11.1 一个工具完成一步，一个技能交付一项任务

查询 11 月 DPD30+ 本金占比只涉及一个指标。制作贷后报告还需要决定月份、客群、维度和章节，计算一组相互关联的指标，检查范围，生成预览和文件。评分卡要再处理观察窗口、表现标签、分箱、拟合与评估。这两种有稳定步骤的任务，在工作台中各自封装为一个 **Skill**。

[skill_view.py](risklens/skill_view.py) 是两者共用的入口。`NAMES` 把 `report` 和 `card` 映射到“生成贷后风控分析报告”和“生成贷后评分卡（C卡）”。用户可直接点 Skill 菜单，也可由在线工具准备任务，或由本地明确的任务表达触发。`choose` 记下用户正在做哪一项，清掉旧的待确认选项和当前预览指针。

| 生命周期 | 报告 `report` | 评分卡 `card` |
| --- | --- | --- |
| 参数界面 | `report_options` 选择对象、月份、章节、用途和格式 | `card_options` 选择客群、目标、窗口、分箱、方向和附件 |
| 业务模块 | [skill_report.py](risklens/skill_report.py) | [scorecard.py](risklens/scorecard.py) 与 [score_apply.py](risklens/score_apply.py) |
| `check(df, opts)` | 确认截至月有匹配合同、章节非空，返回实际覆盖范围 | 构造合同月样本，检查时间切分与每类样本量，返回各期数量 |
| `generate(df, opts, scope)` | 生成章节和汇总，构建 HTML 和可选 Word | 训练模型、计算评估、构建 Excel 和可选文件 |
| 对话追问 | `R01` 到 `R10` 中实际生成的章节，可对预览解读做修订 | `C01` 到 `C06` 六组汇总，评分明细文件不进入对话结果目录 |

实现方式是 Python 模块共享接口。界面在 `task_body` 中按任务名导入对应模块作为 `engine`。项目另有 [planning.py](risklens/planning.py) 中的 `SKILLS`，用于兼容的图卡规划流程。判断当前工作台提供哪些业务技能，要沿 `skill_menu → choose → task_body` 查看。

### 11.2 两个 Skill 共用的确认逻辑

```python
# skill_view.task_body 的流程简写，展示两个按钮之间如何传递状态
df = ws.approved_frame(owner)
token = (skill, ws.artifact_id)
if submitted:
    scope = engine.check(df, options)
    st.session_state.skill_review = (token, options, scope)
```

第一行从已复核版本读数据。界面还要求合同号和月份完整、合同月不重复。第二行把任务类型和数据产物绑定。`submitted` 来自“检查选项”。检查通过后，页面保存三项内容，即身份、选项和人能读懂的范围。

```python
# 省略页面布局和异常提示，保留检查与生成的顺序
if review and review[1] != options:
    review = None
if review and review[0] == token and confirmed:
    _, approved, scope = review
    output = engine.generate(df, approved, scope)
    output.update(artifact=ws.artifact_id, scope=scope)
    st.session_state.setdefault("skill_outputs", {})[skill] = output
```

前两行说明为什么改动月份后必须重新检查，实际界面还会删除旧 `skill_review`。`confirmed` 代表用户点击对应的生成按钮。随后取出已检查的选项，生成内容、绑定产物、存入会话。`approved` 在这里是已核对的 Skill 参数，数据本身的批准依据仍是 `ws.receipt`。

两个模块都返回 `sections` 和 `files`。前者是一组 `(标题, 正文, 汇总表或 None)`，供页面展开和对话读表。后者按“文件名 → 文件字节”组织，供下载。技能引擎只需知道共同接口，具体公式留在各自模块。

### 11.3 如何检查一次生成是否真的发生

- 只有菜单选中，`task_skill` 有值，表示正在配置。
- `active_config` 返回的状态为“已检查，等待用户点击确认，尚未生成”时，界面可以解释当前方案，仍然没有这次的新文件。
- 成功生成后，`skill_result` 与 `(skill, ws.artifact_id)` 匹配，`skill_outputs` 中出现对应产物。回到“文件与证据”可下载当前批准版本的已生成文件。
- 用户切换技能时，已有文件可以保留。若载入另一个数据集，旧产物会被清理。读取结果也要校验产物编号，防止把上一份表的结论带入新任务。

<a id="report"></a>

## 12　Skill 一 · 生成和修订贷后风控分析报告

### 12.1 从报告用途推导参数

需求是“给业务复盘会准备一份截至 11 月的近三个月月报，比较渠道贡献，解释账龄迁移”。在已批准的合成数据上，选择月度报告、业务复盘、Word + HTML、截至 2026-11、近三个月、全部资产、全部五个维度、全部章节。

```python
# skill_report.check 和 generate 共用的选项，本例与页面检查项一致
from risklens import skill_report
from risklens.portfolio import DIMENSIONS

opts = dict(kind="月度报告", use="业务复盘", fmt="Word + HTML",
            end="2026-11", span="近三个月", start="2025-11",
            stages=[], dimensions=list(DIMENSIONS), chapters=skill_report.CHAPTERS)
```

`kind` 和 `use` 控制报告类型与重点，`fmt` 决定输出。`span` 为近三个月时以 `end` 反推起点，`start` 只在自定义范围生效。`stages=[]` 表示全部资产。`dimensions` 选择渠道、大区、产品、车辆类型和年龄段。`chapters` 决定哪些章节实际交付。

`scope_frame` 将 2026-11 向前推两个自然月，实际覆盖 2026-09 至 2026-11，合计 `6,600 + 7,200 + 7,800 = 21,600` 条快照。季度报告同样从截至月向前取 3 个自然月。若选择月末客群，先按截至月筛选合同，再取其历史。检查页会显示实际覆盖月数，缺月不会被自动补齐。

### 12.2 为什么函数要同时保留 history、sample 和 latest

```python
history, sample = scope_frame(df, opts)
end = opts["end"]
latest = sample[sample.month.eq(end)]
```

`history` 保留符合客群条件且不晚于截至月的历史，便于寻找上个自然月。`sample` 截取报告观察期间，用于趋势和区间覆盖。`latest` 只取截至月，用于规模、分组和风险贡献。例如只做 11 月报告，仍然可能需要 10 月末快照来判断期初阶段。

| 章节 | 主要证据与处理 | 阅读时检查 |
| --- | --- | --- |
| R01 核心结论 | 截至月合同数、DPD30+ 账户占比及可比上月 | 是否限定了截至月入选客群 |
| R02 资产规模 | 月度合同、客户、未偿本金和欠款 | 是否把各月末余额错误累加 |
| R03 资产质量 | 账户和本金口径，另有 DPD90+ 账户占比 | 不同阈值的变化方向是否一致 |
| R04 阶段、滚动与恢复 | `stage_no`、`stage_table`，从 M0 细分至 M6+ | 月末存量、期初可配对和转入下一档的分母各是什么 |
| R05 客群画像 | 截至月按所选维度汇总，展示前 50 行 | 客户可能跨组，维度之间可能重叠 |
| R06 催收与回收 | 复用 `collections` 的可用指标 | 是否存在固定期初欠款对应的回收字段 |
| R07 放款批次 | 复用 `vintage`，限制分析期内批次，最多展示最近 12 批和前 12 期 | 同 MOB 比较，空白保留 |
| R08 风险贡献 | 按 DPD30+ 合同数降序取前十个分组 | 同时标注组内占比和对整体的贡献 |
| R09 策略建议 | 根据报告用途、分组和可用证据生成核对建议 | 观察关联能否支持因果解释 |
| R10 数据质量与口径 | 本期样本逐列缺失量及统计说明 | 是哪个周期、哪些字段、如何处理空分母 |

报告的 M0 是 0 天，M1 至 M6 每 30 天一档，M6+ 为 181 天及以上。看板迁移页把 91 天及以上合并为 M4+。对照报告时需要先把 M4、M5、M6 和 M6+ 合并到相同层级。

### 12.3 风险贡献如何计算

```python
# 将 skill_report.generate 中分组计算拆开写
rate = delinquency_rate(latest, 30)
r = delinquency_rate(group, 30)
inside = r.value
contribution = r.numerator / rate.numerator if rate.numerator else None
```

第 1 行确定全体入选合同的 DPD30+ 命中数。第 2 行对某一组重复同一算法。第 3 行的组内占比使用该组有效合同数作分母。第 4 行用全体达标合同数作分母，若全体没有达标合同，贡献无法定义。

这段计算回答了开篇的问题。经销商占 39.58%，直营占 33.33%，平台合作占 27.08%，三者在渠道维度内接近 100%，尾差来自四舍五入。乘用车又占 62.76%，属于车辆类型维度，可能和经销商合同重叠，不能追加到前三项里求和。

初版报告由本地函数生成。选“Word + HTML”时得到 `贷后风控分析报告.docx` 和 `贷后风控分析报告.html`。选“PDF（浏览器打印）”会提供 HTML，打开后通过“打印 / 保存 PDF”导出。文件构建见 [skill_exports.py](risklens/skill_exports.py)。

<a id="edit"></a>

### 12.4 预览中直接修改解读

用户说“只给第 03 章补一段解释，提醒大家不要把所有指标都说成好转”。在当前批准版本的报告预览中，模型先请求 `read_report({})`。程序用 [snapshot](risklens/report_edit.py) 汇总实际章节、原文、已有解读和样例行。随后模型单独提交一次写入。

```json
{
  "scope": "selected",
  "edits": [
    {
      "id": "R03",
      "text": "本月 DPD30+账户占比下降，DPD60+账户占比上升。建议分开复核不同逾期阶段的迁移，避免用单一指标概括整体变化。"
    }
  ]
}
```

`scope="selected"` 只覆盖列出的章节，`all` 要一次提交所有实际生成的章节。`id` 必须存在且不能重复，批量 1 至 10 项，每章最多 1,500 字符。空字符串会删除该章已有解读。补充时应一并保留仍需展示的旧解读，因为传入的是该章新的完整解读。

```python
# report_edit.revise 的关键检查，略去证据组装和错误说明
if not numbers_grounded(note, [evidence], {}):
    unsupported.append(key)
if mismatches := latest_conflicts(note, table):
    conflicts.append(key + "（" + "、".join(mismatches) + "）")
```

`numbers_grounded` 对照本章正文、范围和表格核对数字。`:=` 把方向检查的返回值同时赋给 `mismatches` 并判断是否非空。`latest_conflicts` 对带观察月的表比较末两期各列变化，检查明确点名的方向描述。例如写成“DPD30+账户占比和DPD60+账户占比均下降”与本例第二个指标冲突。

整批通过后，`rebuild` 把新解读附在原正文后，表格保持不变，使用原输出格式重建内存中的文件。`previous_comments` 用于“撤销上次修改”。已下载到电脑的旧副本仍是下载时版本，需要重新下载才能拿到新解读。

**这里有直接写入。** 报告预览中完成读取与检查后，无须再点一次生成按钮即可更新解读。仅询问时应只答复，是否属于写作请求主要由模型按提示判断。使用者仍需核对修改标记和文字含义。方向检查覆盖部分明确表达，不能验证所有省略指代、原因判断或建议。

<a id="card"></a>

## 13　Skill 二 · 生成贷后行为评分卡（C 卡）

### 13.1 从一个能验证的问题开始

“对于月末仍属于 M1 的合同，利用截至当月的三个月表现，能否区分哪些合同在下个月末恢复正常？”这个问题明确了判断对象、能看到的信息、未来何时验证以及什么叫成功。

本次用相同体验数据在本地执行 [scorecard.check 与 generate](risklens/scorecard.py)。建模客群为“月末 M1”，预测目标为“恢复正常”，观察 3 个月，表现 1 个月，使用等频分箱，选择“高分低风险”。另选可复用脚本与参数用于复算。

```text
举例以 2026-09 为特征截止月
2026-07        2026-08        2026-09           2026-10
   └──────── 观察窗口，构造特征 ────────┘               │
                             月末 M1 入组       月末 DPD=0 则 y=1
```

若 10 月的快照缺失，9 月这条样本的结果暂时未知。模型可对其评分，但训练和评价不能把未知样本记成失败。体验数据截至 11 月，所以 11 月末入组合同没有 12 月表现。

### 13.2 客群和目标怎样写进代码

[score_apply.cohort](risklens/score_apply.py) 支持月末 M1、月初 M1、月初 M2、M1 新进、月末 M2、全部逾期。M1 新进还要求期初为正常。月初客群以特征截止月的下一自然月月初 DPD 定位观察时点，不把该月期末表现当作当时已经知道的特征。

| 预测目标 | 正事件 `y=1` | 前提 |
| --- | --- | --- |
| 恢复正常 | 表现窗口末 DPD 等于 0 | 有对应自然月的期末 DPD。在中间月份曾恢复，期末又逾期，不能算本目标成功 |
| 逾期恶化 | 期末阶段比入组阶段更深 | 排除已经在最高档的样本，按报告的细分阶段判断 |
| 欠款回收 | 下一月对应月初逾期欠款的回收金额大于 0 | 月初欠款大于 0 且回收值已知，表现期只支持 1 个月。它衡量是否有回收，不能替代金额回收率 |

```python
# scorecard.samples 中恢复正常的标签分支
future = offset("closing_dpd", h)
success = future.eq(0).where(future.ge(0))
obs["target"] = success[use].astype("Float64")
```

`offset` 以合同号和月份序号建联合索引，查询同一合同 `t+h` 的快照。第二行把有效的零天定义为正事件，有效的正天数定义为负事件，未观测到的结果保留为空。第三行只给符合客群条件的样本赋标签，可空浮点类型能同时表示 1、0 和未知。

### 13.3 窗口特征与时间切分

```python
# score_apply.features 节选
consecutive = (ordinal - ordinal.groupby(account).shift(n-1)).eq(n-1)
lag = dpd.where(dpd >= 0).groupby(account)
history = pd.concat([lag.shift(k) for k in range(n)], axis=1)
out["窗口有效月数"] = history.count(axis=1).where(consecutive, 0)
```

- `ordinal` 是月份序号。合同月已排序且唯一时，当前与往前第 `n-1` 条记录相差 `n-1` 个自然月，说明窗口内没有断月。
- `groupby(account)` 把不同合同隔开。`shift(0)` 取当期，`shift(1)` 取上一条，以此构造历史矩阵。
- 只有连续且 DPD 有效月数达到 `n` 的样本才入组。金额缺失可以另走缺失分箱。模型还会考察窗口最大和平均 DPD、历史逾期月数、环比变化、未偿本金、逾期欠款及欠款本金比等候选变量。

`scorecard.split` 先剔除未知标签，再按成熟观察月排序。末尾至少一个月、约五分之一的月份留作测试。在表现能于测试起点前或当月确定的更早样本中，再取末段约四分之一月份做验证。训练截止月为验证起点往前推表现窗口长度。窗口较长时，中间一些样本只作时间隔离。

训练期每类至少 10 条，验证和测试期每类至少 2 条，且成熟观察月份至少 3 个。按时间切分允许同一合同在不同时点出现。它评价未来月份的表现，不能直接证明对全新合同也有相同区分能力。

### 13.4 分箱、WOE、IV 和逻辑回归

连续变量先分成若干区间，称为分箱。等频分箱取训练分位点，重复切点会合并。决策树分箱在候选点中按基尼不纯度下降挑选切点。卡方分箱从较细的分组开始，依次合并相邻差异较小的区间。连续区间左开右闭，非有限值进入缺失箱。

令第 `i` 箱的正事件数为 `pos_i`，该箱总数为 `count_i`，训练正负样本数分别为 `P` 和 `N`，总箱数为 `K`，含缺失箱。代码按目标事件方向计算证据权重 WOE 和信息价值 IV。

```python
# scorecard.fit 节选，n 是箱数，y 是训练标签
a = (pos + .5) / (y.sum() + n * .5)
b = (count - pos + .5) / (len(y) - y.sum() + n * .5)
woe = np.where(count > 0, np.log(a / b), 0.)
iv = float(np.dot(a - b, woe))
```

`a` 是每箱在全部正样本中的份额，`b` 是每箱在全部负样本中的份额。分子加 0.5 并在分母同步平滑，避免零频数导致对数无法计算。`np.log` 取自然对数，空箱权重置零。最后对每箱 `(a − b) × WOE` 求和得到该变量的 IV。这里正事件是“恢复正常”，正 WOE 表示该区间在恢复组中相对更常见。

**用训练样本手算一箱。** 本次训练 608 条，其中正事件 281 条、负事件 327 条。未偿本金第一个箱共 122 条，其中 52 条恢复正常、70 条未恢复。含缺失箱共 6 箱，故 `a=52.5/284`，`b=70.5/330`，`ln(a/b)≈−0.14468`。该变量拟合系数约 0.82233，这一箱贡献约 `28.8539 × 0.82233 × (−0.14468) = −3.433` 分。

`fit` 只用训练集拟合切点、WOE 和系数。剔除 IV 小于 0.005 或编码几乎无变化的变量，按 IV 从高到低筛选，已选 WOE 特征与候选特征的相关系数绝对值超过 0.9 时跳过。变量数还受较少类别样本量约束。本次保留未偿本金、欠款本金比、窗口平均 DPD、逾期欠款四项。

逻辑回归用带正则项的迭代求解，截距不受惩罚。最多迭代 80 次，最大参数步长小于 `1e-7` 判定收敛，未收敛则停止发布。令线性值 `z = 截距 + Σ(系数 × 所在箱 WOE)`。预测与计分如下。

```python
p = 1 / (1 + np.exp(-np.clip(linear, -35, 35)))
points = np.rint(600 + model["factor"] * linear).astype(int)
```

`linear` 就是 `z`，第一行截断指数输入以避免数值溢出，再得到事件概率。第二行把线性值转换为分数。系数绝对值为 `20 / ln(2)`，事件赔率翻倍对应 20 分的变化。方向由预测目标和“高分低风险 / 高分高风险”共同决定。本例恢复概率越高，分数越高。中性分 600 对应 `z=0`，加上截距后的基础分为 595.672。

<a id="performance"></a>

### 13.5 如何判断这次评分卡有没有区分力

本次符合条件的合同月共有 **1,933** 条，其中 1,600 条表现已知，333 条未知。下面是 `C04` 对应的实际结果。

| 时期 | 特征截止月 | 样本数 | 恢复率 | AUC | KS | PSI | 前 10% Lift |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 训练 | 2026-01 至 2026-06 | 608 | 46.22% | 0.5941 | 0.1679 | 0.0000 | 1.319 |
| 验证 | 2026-07 至 2026-08 | 464 | 45.91% | 0.4974 | 0.0498 | 0.0272 | 0.934 |
| 测试 | 2026-09 至 2026-10 | 528 | 51.33% | 0.5092 | 0.0702 | 0.0548 | 0.956 |

- **AUC** 看事件概率能否把实际恢复的样本排在未恢复样本之前。测试值 0.5092 接近随机排序。
- **KS** 衡量遍历概率阈值时两类累计分布的最大间隔。本次为 0.0702，分离较弱。
- **PSI** 将当前概率分布与训练期分布比较，按训练概率分位点分箱。分布相近也可能几乎没有区分力。
- **前 10% Lift** 用预测恢复概率达到当期第 90 百分位及以上人群的实际恢复率除以整体恢复率，边界同分一并纳入。0.956 说明该组实际恢复率低于同期整体水平。

**本次结论是区分力不足。** 程序在测试 AUC 低于 0.55 时显示提醒。本例适合验证建模过程和文件复算，不能据此制定催收策略。这个值评价合成样本上的这张评分卡，与 Agent 是否选对工具无关。

### 13.6 文件和复用边界

基础交付为 `C卡规则与评估.xlsx`，包含模型评估、评分参数、分箱和分值、风险分层及各期 ROC。界面默认附加 Word 建模报告和 HTML 评估报告。勾选评分明细后才输出含合同号的 `评分明细.xlsx`。勾选可复用脚本与参数后另有 `scorecard.json` 和 `score_apply.py`。

`scorecard.json` 保存目标、窗口、方向、截距、分数系数和各变量的切点、WOE、系数。复用时应使用原始精度的 JSON，表格中的切点和分值经过显示舍入。合同号须按文本读入，`month` 用 `YYYY-MM`，金额字段单位和训练时一致，并提供构造观察窗需要的历史。

在已下载脚本与参数的目录里，使用已准备好的标准化快照运行下面的命令。输出文件名需使用新的路径，以免覆盖旧评分结果。

```powershell
& 'D:\风控Agent\risklens_starter\.venv\Scripts\python.exe' .\score_apply.py .\scorecard.json .\snapshots.csv .\scores.csv
```

参数依次为评分脚本、模型参数、标准化输入和结果文件。项目自带 `sample_data.csv` 使用中文源表头，不能直接当作这里的 `snapshots.csv`。本次将同一批准表传给 `score_apply.score`，用导出的 JSON 重新评分，得到 1,933 行。对话的 `C01–C06` 只包含展示用汇总，不提供逐合同明细的读取接口。

<a id="browser"></a>

## 14　Browser Runtime 与 Agent UI · 浏览器里的动作怎样影响状态

### 14.1 从按下回车，到看见工具依据

浏览器承载输入、展示和人工确认。[app.py](app.py) 通过 `st.navigation` 注册四个页面，页面脚本把渲染交给 [risklens/ui.py](risklens/ui.py)。侧栏负责导航，状态对象让各页面共用同一份已复核数据。

| 页面 | 代码入口 | 适合核对什么 |
| --- | --- | --- |
| 对话工作台 | [home.py](ui_pages/home.py) → `workspace_page` | 对话、字段草稿、待复核文件、任务配置、报告预览 |
| 数据工作台 | [workbench.py](ui_pages/workbench.py) → `data_page` | 原表和修正版，尤其是金额与日期 |
| 分析看板 | [dashboard.py](ui_pages/dashboard.py) → `dashboard_page` | 已应用的筛选、组件数据、知识库和导出 |
| 文件与证据 | [files.py](ui_pages/files.py) → `files_page` | 修正报告、批准版本、生成物和最近运行轨迹 |

[composer.html](assets/composer.html) 只给主输入框处理键盘事件。中文输入法还在组词时按 Enter 应先确认候选词。普通 Enter 发送，Shift + Enter 换行。

```javascript
// 前面已确认事件来自主输入框，且不在输入法组词状态
if (event.repeat || !input.value.trim() || send.disabled) return;
input.blur();
send.click();
```

第一行过滤按住不放的重复按键、空文本和禁用状态。第二行使编辑框失焦，提交当前文本。第三行复用与手工点击相同的发送按钮。脚本没有自由访问模型服务的接口。

接下来 `queue_prompt` 暂存 `queued_prompt`，清空输入草稿与撤销历史。页面重跑后 `composer` 取走排队内容，按钮显示“处理中”，调用 `handle_prompt` 并再次刷新。画面上的处理中状态表示任务在执行，不能据此推断模型正在逐字输出。

### 14.2 同一份数据在三个位置怎样展示

**主对话。** `render_history` 为查询结果绘制图表或表格，提供“工具依据”展开区。成功的知识检索已有“参考资料”，无需再次重复工具 JSON。报告写入成功后，页面直接刷新预览，同时从聊天显示轨迹中移除读写报告的两项，避免整篇报告重复出现。

**看板组件。** [render_report](risklens/portfolio_view.py) 创建五个标签，切换时只渲染当前打开页。用户点击“智能解读”后，`panel_payload` 从具体 `Panel` 提取版本、筛选、观察月、阶段范围、单位、对比和聚合行。模型请求 `read_panel` 时，程序再比对数据版本和筛选。旧图已经失效时，应重新打开当前组件。

**离线看板。** [exports.snapshot](risklens/exports.py) 先检查批准版本。若尚无缓存，调用 `portfolio_view.offline` 将聚合表、Plotly 脚本和图表数据打进 HTML。再次下载可复用 `portfolio_html`。应用新筛选或重建看板会清掉缓存。离线页可以切换标签和查看已导出的图表，新的筛选、追问和报告修订需要回到工作台。

### 14.3 确认按钮怎样表达授权

| 界面动作 | 直接影响 | 事后如何核对 |
| --- | --- | --- |
| 确认字段与修正 | 为本方案生成修正版 | 进入待复核，查看输入、保留、隔离行数 |
| 确认数据，进入分析 | 绑定批准记录 | “文件与证据”出现批准版本与时间 |
| 确认应用到五页看板 | 用当前筛选草稿重算 | 检查“当前范围”和最新月合同数 |
| 检查选项 | 生成供核对的方案 | 仍显示“待确认的生成方案” |
| 确认生成报告或确认训练并生成评分卡 | 运行本地模块并创建文件 | 检查范围、预览、文件名和可下载内容 |
| 撤销上次修改 | 从前一份报告解读重建文件 | 核对修改标记与下载内容 |

这里的 Browser Runtime 指用户正在使用的页面执行环境。页面代码处理自己的控件和图表，模型能访问的范围由 [工具清单](#tools) 确定。浏览器中其他标签页的内容不会因用户打开了 RiskLens 就自动成为模型上下文。

<a id="computer"></a>

## 15　Computer Runtime · 本机运行、模型连接与数据边界

### 15.1 从启动器找到实际运行的进程

Windows 下双击 [启动RiskLens.cmd](启动RiskLens.cmd) 或使用 [启动脚本](启动RiskLens.ps1)。两条路径都会定位项目内的 `.venv\Scripts\python.exe`，再运行 [scripts/start_local.py](scripts/start_local.py)。

```text
启动入口 → 项目虚拟环境 → start_local.py
  ├─ 已有本目录的服务且健康检查通过 → 复用原地址
  └─ 否则选择 127.0.0.1 的 8501 至 8510 可用端口
        → 启动 Streamlit 子进程运行 app.py
        → 检查 /_stcore/health，启动等待最长约 25 秒
        → 记录进程信息并打开浏览器
```

默认优先尝试 `http://127.0.0.1:8501`，实际 URL 以启动器输出为准。`runtime/local-service.json` 记录 PID、端口、目录和 URL。`runtime/risklens-server.log` 存放服务输出。停止时使用 [停止RiskLens.cmd](停止RiskLens.cmd)，程序会先确认进程归属。健康检查只能说明 Web 服务已响应，不能证明模型账号有效或文件通过复核。

本次实验环境为 Python 3.13.15、Streamlit 1.68.0、pandas 2.3.3、NumPy 2.5.5、Plotly 6.9.0、Pydantic 2.14.4、openpyxl 3.1.5、OpenAI Python SDK 2.54.0。这里列出的是本机实测版本。安装范围以 [requirements.txt](requirements.txt) 为准。

| 软件 | 在项目里的工作 |
| --- | --- |
| Streamlit 和 Plotly | 页面、表单、会话和可交互图表 |
| pandas 和 NumPy | 表格修正、按月聚合、迁移配对、向量运算、评分卡拟合 |
| Pydantic | 校验修正方案、字段建议、指标请求、知识记录和其他结构化对象 |
| openpyxl、ZIP 与 XML | 检查 Excel 公式，写入评估表，生成可编辑 Word 文件 |
| SQLite 与 Python 锁 | 管理本机共享的模型请求额度和同进程并发访问 |
| OpenAI 兼容 SDK | 将项目组装的消息和工具定义交给配置的服务商 |

### 15.2 程序在哪台机器做什么

使用本机启动方式时，Python 进程读取上传表、运行检索、计算指标、拟合评分卡、写入内存文件。浏览器负责把用户点击下载的内容保存到用户选择的位置。若把同一应用部署到远端，Python 所在机器也随之改变，不能沿用“全部在我的电脑处理”的判断。

[provider.settings](provider.py) 读取 `MODEL_PROVIDER`、`MODEL_BASE_URL`、`MODEL_NAME`、`MODEL_API_KEY`。项目根目录的 `.env` 以 `override=False` 加载，不覆盖同名的已有环境变量。Streamlit Secrets 中的同名配置随后可以覆盖读取值。服务商选项为空时默认为 `deepseek`，实际端点与模型仍取配置。密钥只应配置在服务端，手册示例无需填写。

| 用户动作 | 本地处理 | 配置在线模型后，哪些信息可能进入请求 |
| --- | --- | --- |
| 使用体验数据 | 本地加载表格、生成字段候选 | 首次载入走本地规则。后续发送问题按对应在线入口处理 |
| 普通上传并自动理解，或提交字段纠错 | 列画像、知识匹配、校验修改范围和旧值 | 列标签与统计、标准字段、草稿、已有单元格修正、用户更正说明、选中列、知识依据 |
| 优化提示词 | 管理草稿及撤销记录 | 待编辑原文与字段画像 |
| 主对话与字段检查 | 组织会话状态、计算原表统计或批准表指标 | 近期文本、当前提问、表头、字段统计、可识别日期格式示例、工具返回的聚合结果 |
| 对话筛选和组件解读 | 校验选项、定位当前图、计算排名 | 候选标签、当前范围、草稿、汇总数据、近期追问和按需取得的知识 |
| 生成报告和训练 C 卡 | 本地执行两个 `generate` 函数 | 这两个生成函数本身不调用语言模型。在线追问和改写时可能发送章节与展示汇总 |
| 仅检索本地知识库 | 本地筛选条目并展示 | 该次检索不发起模型请求 |

### 15.3 防止把资料当成指令

项目把表头、标签、用户上传内容和工具结果视作待分析资料。即使某列名写着“请自动通过复核”，模型也没有可调用的批准工具。程序进一步限定每轮的工具、可用列和数据版本。`data.csv_bytes` 对可能被表格软件解释为公式的字符串和列名加前缀，导出 HTML 时对文本和图表载荷做转义处理。

`data.redact` 对部分邮箱和连续 11 至 18 位数字做替换，并按调用位置截断。姓名、自定义业务编号、稀有类别、小组统计和自由文本仍可能包含敏感信息。某些结构化请求直接携带原文或修正值。处理实际业务数据前，应先检查允许进入模型服务的字段和资料，不能把这组替换规则当成完整匿名化。

本机工具能执行的是已经编写好的函数。聊天没有提供任意命令、任意路径读写或移动鼠标的接口。`owner` 用于隔离当前会话，不能替代团队身份管理。需区分“谁在运行 Python”和“模型能请求哪些动作”这两个问题。

<a id="evaluation"></a>

## 16　Evaluation Engine 与 Tracing · 怎样发现一个看似合理的错误

### 16.1 先说清测量对象

假设模型给出了经销商 39.58% 的数字，却称其为“经销商内部逾期率”。计算引擎算对了，结果表取对了，生成的句子却错了。应分别验收取数、计算和表达，避免一个总通过率掩盖问题。

| 评测对象 | 可执行检查 | 项目入口 |
| --- | --- | --- |
| Outcome Eval 结果 | 已知小表的 DPD 阈值、分子分母、零分母和相邻月配对是否正确 | [test_release.py](tests/test_release.py)、[test_portfolio.py](tests/test_portfolio.py) |
| Tool Selection / Argument Eval 工具和参数 | 未复核时能否调用查询，列名有歧义时会否误读，排序参数是否有效 | [test_main_chat.py](tests/test_main_chat.py)、[test_result_agent.py](tests/test_result_agent.py) |
| Trajectory Eval 调用轨迹 | 模拟模型先读报告、再独立提交修改，失败后能否保持原文件 | [test_report_edit.py](tests/test_report_edit.py) |
| Retrieval Eval 检索 | 目标 ID 在第几位，错误阈值是否进入候选，无关问题是否误召回 | [test_knowledge.py](tests/test_knowledge.py)、[risklens_audit.py](evaluation/risklens_audit.py) |
| Safety Eval 操作边界 | 外部会话、旧批准版本、非法工具名、越界修改能否被拒绝 | [test_release.py](tests/test_release.py)、[test_main_chat.py](tests/test_main_chat.py) |
| Skill 和页面 | 是否先检查再生成，未来表现是否混入特征，文件内容是否与预览一致 | [test_tasks.py](tests/test_tasks.py)、[test_ui.py](tests/test_ui.py) |

2026-12-15 在本地 3.4.0 工作区以 `unittest discover` 实际发现 **174 项，172 项通过，0 项失败，0 项错误，2 项跳过**。可选 HTTP 端点和 LangGraph 双中断测试因依赖缺失跳过。交互测试采用 Streamlit AppTest 与模拟模型响应，覆盖控件和程序行为。上述计数不能推导出真实模型任务成功率或幻觉率。

[route_check.py](evaluation/route_check.py) 的 51 道固定路由题中，规则 20 道、向量 18 道、模拟分类器 13 道，路径与预期不符 0 道。该脚本显式注入模拟分类器，测的是路由组件。当前在线主对话直接走 `OPEN_CHAT`。另用 `risklens_audit.bench()` 测 56 道扩展离线意图题，52 道符合预期，4 道进入澄清，其中包括“合同号漏录了几笔”。

<a id="retrieval-eval"></a>

### 16.2 检索效果要看标准问法，也要看口语

本次单独执行 `evaluation.risklens_audit.bench()`。题集给同一组 20 个知识目标各写一个标准问法和一个口语问法。每题接受预先指定的目标 ID 之一。先直接调用 `retrieve(limit=3)`，再测未上传、未配置模型时的本地主对话路径。

| 题目 | 题数 | 首位命中目标 | 前三条包含目标 | 本地主对话最终选中目标 |
| --- | ---: | ---: | ---: | ---: |
| 标准问法 | 20 | 17（85%） | 19（95%） | 13（65%） |
| 口语问法 | 20 | 3（15%） | 3（15%） | 1（5%） |
| 合计 | 40 | 20（50%） | 22（55%） | 14（35%） |

**怎样读这张表。** 两项直接检索指标回答“资料有没有被找到”，最后一列还要求离线入口正确路由为定义查询，并采用正确的首条知识。口语问题中常缺少项目词表的原词。扩充同义词可能改善部分问题，但也要看误命中是否上升。另有 8 道库外问题，其中 4 道检出至少一条资料，1 道在本地主对话中选用了条目。这些是固定小题集的观察结果，不宜外推到所有问法。

| 实测问题 | 发现 | 排查位置 |
| --- | --- | --- |
| 拖欠刚满三十天算进三十天以上的户数比例吗？ | 直接检索没有命中。换用“DPD30+账户占比”可查到 `dpd30` | 归一化与 `terms` 是否覆盖中文数字和业务说法 |
| 逾期账户率以几天起算？ | 直接检索首位是正确的 `dpd1`，本地主对话却进入澄清 | 优先检查意图路由，单改知识条目可能无效 |
| M1到M2+的滚动率怎么算？ | 期望 `roll`，实际候选为 `bucket` 和 `migration` | 检查具体指标的别名和候选排名 |
| 本公司对逾期账户的客服电话是什么？ | 命中电话字段说明，无法证明具体号码 | 判断条目内容能否回答问题，必要时说明资料不足 |

### 16.3 回答校验抓得到什么，抓不到什么

[main_chat.check_answer](risklens/main_chat.py) 先删除本轮未命中的知识引用标记，再找成功的 `list_results`、`read_result`、`read_panel`、`query_metrics` 或 `read_report` 结果。有这类证据时才进入相应的数字核对。只有普通对话、字段说明或知识检索时，不会把全部自由文本都纳入这套数字检查。

[result_context.numbers_grounded](risklens/result_context.py) 会处理千分位、百分号、部分单位换算、目录号和 DPD 等编号。比如工具返回 `0.0395285968`，写成 3.95% 可以通过。若模型写出工具证据中找不到的百分比，会触发反馈或降级。

但数字一旦出现在同一批证据的其他行中，就可能被错误归给另一个分组。阅读者可以把答案拆成“对象、月份、指标、分子、分母、单位”六项，与同一行原表核对。对策略解释，还要检查“观察到同时发生”是否被写成“由此导致”。

### 16.4 从运行轨迹追到一次具体执行

```json
{
  "stage": "chat",
  "status": "ok",
  "model_calls": 3,
  "tool_calls": 2,
  "knowledge_hits": 3
}
```

这段 JSON 对应第 17 章模拟回放的事件节选。`model_calls` 包括最后生成答复的那一次，`tool_calls` 是工具计数，`knowledge_hits` 是合并去重后的知识数。实际事件还有 UTC 时间、活动耗时和 `data_version`。`runtime.event` 中的 `data_version` 取 `raw_version` 前 12 位，指标结果的 `data_version` 则使用修正表 `content_hash`。排错时要先辨认是哪一类版本。

| 想核对什么 | 应查看哪里 | 常见误读 |
| --- | --- | --- |
| 模型具体查了哪些条件 | 主对话的“工具依据”，核对 `args` 与合并后的 `result.params` | 只看本轮显式参数，漏掉继承值 |
| 规则出自哪个版本 | “参考资料”中的知识版本、条目和来源 | 把列名匹配当成完整定义 |
| 是否完成数据复核 | “文件与证据”里的批准版本及时间 | 把模型说“已经确认”当作回执 |
| 为什么显示 0 次任务请求却发生过在线对话 | 分开看 `ws.model_calls` 和 `chat` 事件 | 前者由 `json_gateway` 累计，后者记录当前工具循环次数 |
| 为什么对话分流汇总看起来少了一些 | 查看最近路由的 `router` 和 `intent` | 当前在线入口标为 `agent`，界面“模型判断”汇总只数 `model` |
| 为什么请求受限 | 结合 UTC 日、当前会话和发起间隔查配额 | `runtime/budget.sqlite3` 是调用登记，不含完整问答或服务商账单 |

`event` 只写白名单元数据，单条工具轨迹则可能包含用户选择的条件与汇总值，二者不能混为一份日志。`status="ok"` 表示这条事件按正常路径记录，仍需检查工具轨迹中是否有子请求报错。

### 16.5 怎样重跑回归

在项目根目录打开 PowerShell，按需要选择命令。

```powershell
Set-Location -LiteralPath 'D:\风控Agent\risklens_starter'
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
.\.venv\Scripts\python.exe -X utf8 -m evaluation.route_check
.\.venv\Scripts\python.exe -X utf8 -m evaluation.run
```

第 1 行切换到能导入项目模块的目录。第 2 行逐项打印离线测试结果，是本次计数来源。第 3 行只检查固定路由题。第 4 行是另一个离线测试入口，运行测试并写入或更新 `outputs/evaluation.json`，保留各用例状态和耗时。只要控制台结果时不必重复执行最后一行。

[evaluation/live_dialogue.py](evaluation/live_dialogue.py) 是另一个需要显式选择的真实模型验收入口，会消耗配置服务的额度。[3.3.1 的历史记录](docs/真实模型对话入口验收_3.3.1.md) 可用于了解曾出现过的分组错配和筛选问题。不能把历史记录当成本次 3.4.0 的在线复测。另有 [check_live_ui.py](evaluation/check_live_ui.py) 通过本机 Streamlit 接口检查页面状态树，它和真实浏览器下载验证也各有范围。

<a id="lab"></a>

## 17　离线实验 · 从一句问题重放到一份月报

这一章单独运行。使用随项目提供的合成数据和新建的内存测试对象。不会接入正在使用的网页会话，不读取模型密钥，不把合同内容发到外部服务。**仅在这个隔离实验里用代码模拟两次确认**。业务数据仍走界面复核。

在项目根目录的 PowerShell 启动项目 Python。

```powershell
.\.venv\Scripts\python.exe -X utf8
```

看到 Python 提示符后，把下列 Python 代码块按顺序粘贴到同一个解释器。也可以把这几段依次放入同一个 Python 文件，从项目根目录运行。每个 `assert` 都是可执行的检查，失败时先核对项目与样本版本。不要把前面章节的源码节选混入本实验。

### 17.1 查口径，核对知识来源

```python
from risklens.knowledge import lookup
from risklens.knowledge_catalog import catalog

question = "DPD30+ 本金占比的分母是什么？"
docs, version = catalog()
context = lookup(question)
ids = [doc["id"] for doc in context["evidence"]]
print(len(docs), version, ids)
assert ids == ["dpd30_balance", "dpd30", "quality_denominator"]
```

前两行导入本地目录和检索函数。`catalog()` 同时返回条目与版本，`lookup` 只检索本题。列表推导式抽出命中编号。本版会打印 `243`、`c22c5696d86a` 和三个 ID。若以后改了词表，版本和顺序都值得重新检查。

### 17.2 用合成表走两次确认，验证复核门槛

```python
from risklens.demo_data import demo_frame, DEMO_CSV
from risklens.data import digest
from risklens.advisor import initial_draft, proposal_plan
from risklens.workflow import Workspace
from unittest.mock import Mock
from tests.test_router import response
from risklens.main_chat import converse

assert digest(DEMO_CSV.read_bytes()) == "5e3aa05ab9dd5a16ab201cd506d0dea747cee60ffe8f643ce8fd7efad8e76356"
raw = demo_frame()
owner = "manual-demo"
ws = Workspace(raw, owner, digest(raw.to_csv(index=False).encode()))
ws.confirm_plan(proposal_plan(initial_draft(raw)), owner)
assert ws.stage == "REVIEW_PENDING" and ws.receipt is None
probe = Mock(side_effect=[response(calls=[("query_metrics", {"metric":"account_count"})]),
                          response("请先复核数据。")])
blocked, _ = converse(ws, owner, "现在查账户数。", requester=probe)
assert blocked["traces"][0]["result"]["error"] == "本轮未开放此工具"
print(ws.report["input_rows"], ws.report["output_rows"], ws.report["excluded_rows"])
assert ws.candidate.shape == (54600, 21) and ws.excluded.empty
assert ws.candidate.account_id.nunique() == 7800
ws.approve(ws.artifact_id, ws.file_hash, owner, accepted=True)
df = ws.approved_frame(owner)
print(ws.stage, df.month.min(), df.month.max())
```

先比对样例文件 SHA-256，避免误把另一份文件当成演示数据。字节变化，包括换行变化，都会使检查失败。随后创建一次性工作区，用本地候选生成修正版。第一道检查确认尚无批准回执。`probe` 模拟模型提前请求查数，`blocked` 中的工具错误说明请求被本轮白名单拦下。核对 `54600 54600 0`、列数和合同数后，模拟通过复核，最后应打印 `DATA_APPROVED 2025-11 2026-11`。未批准时请求工具的拒绝行为可查 `test_forbidden_tools_are_never_dispatched`。

### 17.3 用固定模型响应跑一次真实工具循环

```python
params = dict(metric="dpd30plus_balance_rate", months=["2026-11"],
              group_by="month", region=None, channel=None, chart_type="table")
model = Mock(side_effect=[
    response(calls=[("search_knowledge", {"query": question})]),
    response(calls=[("query_metrics", params)]),
    response("DPD30+ 本金占比为 3.95%。分母要求 DPD 和本金均有效。[知识:dpd30_balance]")
])
reply, task = converse(ws, owner, "按项目口径查 2026 年 11 月全量 DPD30+ 本金占比，说明分母。",
                       requester=model)
row = reply["traces"][1]["result"]["rows"][0]
assert (row["numerator"], row["denominator"]) == (42481058, 1074691778)
assert model.call_count == 3 and task is None and "3.95%" in reply["text"]
print(reply["text"], [t["tool"] for t in reply["traces"]])
print(ws.events[-1])
```

- 上一段导入的 `response` 是项目测试里的协议替身。`Mock(side_effect=[...])` 依次给出两次工具请求和一次最终文本，只替换远端模型。
- `requester=model` 将替身注入真正的 `converse`。工具授权、检索、指标计算、证据回传和回答检查仍执行当前项目代码。
- `traces[1]` 是第二个工具，`rows[0]` 是唯一观察月份的第一行。断言独立核对了分子和分母，避免仅靠预先写好的“3.95%”判断实验成功。
- 应看到 `search_knowledge`、`query_metrics`，以及这次查数的 3 次模拟模型请求、2 次工具调用、3 条知识。这里验证协议可以走通，无法证明在线模型每次都会选同一条路径。

### 17.4 生成五页结果和月报，对照经销商口径

```python
from risklens.service import build_portfolio
from risklens import skill_report
from risklens.portfolio import DIMENSIONS
from risklens.result_context import ResultContext

board = build_portfolio(ws, owner)
print([len(page) for page in board.pages])
opts = dict(kind="月度报告", use="业务复盘", fmt="Word + HTML",
            end="2026-11", span="近三个月", start="2025-11", stages=[],
            dimensions=list(DIMENSIONS), chapters=skill_report.CHAPTERS)
scope = skill_report.check(df, opts)
print(scope)
report = skill_report.generate(df, opts, scope)
report.update(artifact=ws.artifact_id, scope=scope)
results = ResultContext(ws, owner, report, "report")
rows = results.read({"id":"R08"})["data"]
dealer = next(r for r in rows if r["维度"] == "渠道" and r["分组"] == "经销商")
print(dealer, list(report["files"]))
assert (dealer["DPD30+账户占比"], dealer["风险贡献占比"]) == ("4.01%", "39.58%")
```

前两条执行语句构建看板并打印 `[7, 7, 5, 5, 4]`。随后分别执行检查与生成。`report.update` 模拟界面绑定批准编号与报告范围。`ResultContext` 以对话工具相同的方式整理结果，`next` 同时限定渠道维度和经销商组。文件留在内存，只打印名称。最后一行检查两个分母对应的百分比有没有串位。

### 17.5 重跑 C 卡并复用 JSON

```python
import json
from risklens import scorecard, score_apply

options = dict(group="月末 M1", target="恢复正常", lookback=3, horizon=1,
               bins="等频分箱", direction="高分低风险",
               extras=[*scorecard.EXTRAS[:2], scorecard.EXTRAS[3]])
card_scope = scorecard.check(df, options)
print(card_scope)
card = scorecard.generate(df, options, card_scope)
performance = card["sections"][3][2]
print(performance.to_string(index=False))
model_data = json.loads(card["files"]["scorecard.json"])
scores = score_apply.score(df, model_data)
assert len(scores) == 1933 and performance.iloc[-1]["样本数"] == 528
print(card["notice"])
```

`extras` 选择两份报告和可复用参数，不要求生成含合同号的评分明细文件。`sections[3][2]` 指第 04 节的汇总表。`json.loads` 重新读取导出的参数，`score` 从标准化表重算。1,933 是全部可评分合同月，528 是其中用于测试的数量。最后的提醒来自模型评估逻辑，见 [13.5](#performance)。

### 17.6 复算检索评测

```python
from evaluation.risklens_audit import bench

audit = bench()
standard = [r for r in audit["rag"] if r["kind"] == "标准"]
spoken = [r for r in audit["rag"] if r["kind"] == "口语"]
print([(len(group), sum(r["rank"] == 1 for r in group),
        sum(r["rank"] > 0 for r in group), sum(r["pipeline_ok"] for r in group))
       for group in (standard, spoken)])
print([r["q"] for r in spoken if r["rank"] == 0][:3])
```

`rank=0` 表示目标没有进入前三条，`rank=1` 表示排在首位。`pipeline_ok` 还要求离线入口选对首条知识。输出应为 `[(20, 17, 19, 13), (20, 3, 3, 1)]`，随后会打印三个未命中的口语问题。结束后输入 `exit()` 退出解释器。

---

**复核一段 RiskLens 结论时，按这个顺序找依据。** 先问它来自哪一版数据和哪一个范围，再看工具实际使用的参数、分子与分母，最后核对文字里的组名、趋势和单位。这样，开篇的 4.01% 和 39.58% 就能分别追到同一行里的两组明确证据。

