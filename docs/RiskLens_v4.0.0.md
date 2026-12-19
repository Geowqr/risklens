# RiskLens v4.0.0 升级记录与系统架构

2026-12-17 · 基于 v3.12.0 · Python 3.13 · 单 Agent

## 本次决策

保留一个对话 Agent。复用现有的多轮工具调用、人工确认与选择性审核，使用 LangGraph 管理复杂任务的行动、观察和退出条件。简单问题可以直接回答。在线模型通过意图候选获得提示，用户原话、任务状态与服务端权限始终优先。本次没有增加子 Agent、工具向量索引、FAISS、BM25 或 RRF。

## 系统架构

```mermaid
flowchart TB
    UI["Streamlit 工作台 · 上传或合成数据 · 主对话 · 看板 · Skill"] --> G{"入口与当前任务"}
    UI --> D["字段理解与变换预览 · 歧义澄清 · 撤销"]
    D --> A["人工确认修正方案"] --> F["生成修正版 · 文件哈希与数据版本"]
    F --> B["人工复核修正版"] --> DB["获批数据 · 会话归属校验"]
    G --> I["意图匹配 · BGE / NumPy · 低置信度离线回退 TF-IDF + SVD"]
    G --> S["专项入口 · 纠错、筛选、组件解读、报告预览、统计绘图"]
    I --> C["入口提示 · 近期消息 · 已批准数据能力 · 工具白名单"]
    S --> C
    C --> L["主 Agent · OpenAI SDK · LangGraph model"]
    L -->|直接回复或证据已足| V["数字依据 · 引用 ID · 操作回执检查"]
    L -->|请求工具| T["tools · 参数校验 · 权限 · 去重 · 执行预算"]
    T --> K["search_knowledge · RAG"]
    T --> R["检查字段 · 查询指标 · 读摘要与汇总表"]
    T --> P["跨期比较 · 变化贡献 · 异常识别"]
    T --> H["准备配置 · 报告先读后改"]
    H --> SK["确认配置后生成报告或训练 C 卡"]
    S --> CH["create_chart · Plotly 参数校验与绘图"]
    DB --> R
    DB --> P
    DB --> SK
    DB --> CH
    DB --> BOARD["五页看板 · 对话筛选与确认 · 本地摘要"]
    BOARD --> R
    K --> O["observe · 工具回执或错误 · 证据与用量"]
    R --> O
    P --> O
    H --> O
    O -->|需要继续| L
    O -->|预算耗尽| STOP["停止并提示缩小范围"]
    V -->|特定错误且有预算| L
    V --> J{"需要业务审核？"}
    J -->|是| J1["独立评分 · 最多修订与复审各一次"]
    J -->|否| OUT["回答 · 工具记录 · 末尾知识来源"]
    J1 --> OUT
    JSON["七份 JSON · 六类知识 · 内容指纹"] --> E["本地量化 BGE · 512 维"]
    E --> PG["Neon PostgreSQL · pgvector"]
    E --> NP["本地 NumPy 索引"]
    PG --> K
    NP --> K
    L -.-> LED["签名访客 · 任务归并 · 预算预留 · Token 结算"]
    J1 -.-> LED
    LED --> LEDDB["Neon 用量账本 / 临时 SQLite"]
    OUT -.-> QA["离线评测 · AppTest · 检索对照 · LLM-as-a-Judge"]
```

图中的对话与专项入口共用已有业务逻辑。正式报告生成和评分卡训练均需用户确认。绘图通过独立绘图或报告预览入口执行。不存在模型绕过权限、审批或任意执行代码的入口。在线审核只对已有候选答复打分、修订和复审，不独立调度工具。

## 实现与边界

| 模块 | 改动与可核查位置 |
|---|---|
| 语义路由 | [intent_vectors.py](../risklens/intent_vectors.py) 对 11 组 129 句样例建立 BGE 索引。向量单位化后以点积求余弦相似度。首选得分至少 0.72、类别分差至少 0.045，并排除歧义类。离线规则优先，低置信度保留原 SVD 匹配。在线 [main_chat.py](../risklens/main_chat.py) 只把通过门限的标签注入意图提示，不由分类器批准操作。 |
| 执行循环 | [chat.py](../risklens/chat.py) 增加 observe 节点、进度回调，以及已批准主分析对话中的相同成功请求去重。工具名及排序后参数作为本轮去重键。主对话最多 7 次模型请求、10 次工具请求、100 秒。按服务商已返回的累计用量设置 48,000 Token 续调停止线，单次调用可能跨线。费用预留和结算仍由 [usage.py](../risklens/usage.py) 负责。 |
| 权限与审核 | [workflow.py](../risklens/workflow.py) 校验会话与文件版本。[main_chat.py](../risklens/main_chat.py) 仅在复核通过的主对话开放三项新工具。[online_judge.py](../risklens/online_judge.py) 对成功的贡献与异常判断触发审核。校验无法证明因果。 |
| UI | [ui.py](../risklens/ui.py) 复用输入区状态占位，显示任务方向、执行中的工具、核验和审核。回答下保留可展开的成功或失败记录，知识来源放在最后。没有改导航、页面结构或 CSS。 |
| 知识来源 | [knowledge_catalog.py](../risklens/knowledge_catalog.py) 加载原 243 条和新增 9 条。共 25 条指标、194 条字段、17 条质量、10 条看板、3 条策略、3 条模拟案例。新增内容见 [知识补充](知识补充_v4.0.0.md)。案例不代表本次数据事实。 |
| 向量存储 | [embedding.py](../risklens/embedding.py) 运行校验哈希后的 [BGE-small-zh-v1.5 ONNX 文件](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)。[vector_store.py](../risklens/vector_store.py) 通过 psycopg 写入独立表 public.risklens_knowledge_v4，以内容摘要和模型标识判断变更。批量事务写入，按版本隔离退役条目。252 条规模使用 pgvector 精确余弦排序，无需近似索引。 |
| 召回 | [knowledge.py](../risklens/knowledge.py) 优先处理明确名称、别名与 DPD 口径。语义查询默认取前三条，阈值 0.62。在线 search_knowledge 可从 Neon 召回 ID，展示本地同版本 JSON 原文。数据库不可用或版本不齐时使用 NumPy，模型缺失或无高分候选时使用关键词回退，不混排。仅本地检索、字段和组件辅助检索不依赖远端表。 |

## 三个新工具的业务口径

[执行代码](../risklens/risk_tools.py) 复用项目 DPD 有效分母。支持 DPD1+、30+、60+ 的账户和本金占比。继承当前看板月份、渠道、产品、地区、车型、年龄段与阶段筛选。拒绝重复合同月、缺失月份、无效分母和本金混币种。原始逐笔快照不进入新增知识表。

- **compare_periods** 支持环比、同比和指定两期。百分点变化等于两期比例之差乘 100。上期为零时，相对变化留空。
- **risk_contribution** 对每组计算“本期该组逾期分子 / 本期全体有效分母”减“上期该组逾期分子 / 上期全体有效分母”，再乘 100。新增或退出组按该期贡献为零处理。程序验证各组之和与整体变化一致。该分解定位统计变化来源，不证明业务原因。
- **detect_anomaly** 用截止月之前 4–36 个连续月作基准，默认 6 个月。IQR 围栏为 Q1 − 1.5 IQR 到 Q3 + 1.5 IQR，Z-Score 使用均值上下三个总体标准差。基准离散度为零时返回无法判别。方法用于筛查，不能单独支持处置决策。

示例使用合成租赁合同快照。2026 年 10 月 DPD30+ 账户占比 393/7,200，11 月为 384/7,800，从 5.46% 降至 4.92%。未舍入的整体变化约为 −0.5353 个百分点，平台合作、经销商、直营的贡献分别约为 −0.25、−0.22、−0.07 个百分点。11 月占比处于前六个月的 IQR 围栏内。

## 实测与对照

2026-12-17 在现有 Windows 虚拟环境验证。原用例中一次短字段、别名与指代匹配回归经过修正。用精确口径处理 DPD30 分母，补充负号与“下降”方向校验。运行 214 项测试全部通过，含 Streamlit AppTest、LangGraph 审批中断、工具去重、额度停止、异常和贡献复核、来源顺序及降级测试。

| 本地实验 | 基线 | v4.0.0 | 范围 |
|---|---:|---:|---|
| 意图 Top-1 | 26/33，78.79% | 31/33，93.94% | 11 类各 3 个自编问题，排除与样例逐字重复，比较类别最高分，未施加拒答门限 |
| 意图 Macro-F1 | 0.7961 | 0.9377 | TF-IDF + SVD 对照 BGE |
| 知识 Recall@3 | 8/18，44.44% | 14/18，77.78% | 同一 252 条语料，每题 1 个目标 ID，关键词对照 v4 完整本地检索路径 |
| 知识 MRR@3 | 0.3611 | 0.7407 | 未进前三记 0 |

样例由开发时编写，包含已用于定位问题的问法，属于小规模开发回归集。知识增量包含精确匹配与回退效果，不能全部归功于 Embedding。一次预热后的本地批量耗时为意图 2.49 → 52.64 毫秒、知识 43.41 → 93.75 毫秒。召回改善伴随耗时增加。仍存在字段格式与指标口径意图误判，迁徙、缺失 DPD、批次覆盖、期末 DPD 字段四题未命中目标。

**Neon 实测。** 在已配置实例启用 vector，创建独立表。首次同步写入 252 条，复跑编码 0 条。内容版本 ac61a3559a19。公开项目知识查询“逾期率异常上升案例”使用 pgvector，首条 case_rise，余弦约 0.8114。远端接收知识文本、知识向量和检索时的问题向量，不在此表保存用户对话或原始上传记录。

**真实模型对照。** [evaluation/v4.py](../evaluation/v4.py) 在 54,600 行合成数据上使用 deepseek-flash 和单独的模型评审请求。对照组在同一运行时关闭新增三工具、分析提示和去重开关，保留相同的数字核验与上下文。它是功能对照，不能当成原版本的完整复现。每组各 3 道题，涵盖跨期、渠道贡献、IQR 异常。计时与 Token 不含独立评分请求。

| 完整初测 | 对照 | 新工具组 |
|---|---:|---:|
| Agent 模型请求总数 | 11 | 9 |
| 工具请求总数 | 7 | 3 |
| 重复请求 / 工具错误 | 0 / 0 | 0 / 0 |
| Agent 输入输出 Token 总计 | 40,763 | 33,832 |
| 三题 Agent 合计耗时 | 35.86 秒 | 18.94 秒 |
| 评分通过 | 0/3 | 1/3 |
| 跨期 / 贡献 / 异常得分 | 43.06 / 33.33 / 44.44 | 36.11 / 8.33 / 100 |

初测两组多处生成结果被数字校验拦截。修正负百分点后另跑复测，对照组跨期 38.89，新工具组跨期 100、贡献 77.78。贡献回退结果有重复汇总，随后去重并补充合计。命令行当天的 200 次额度用尽，其余三项未获得复测评分。修复 Unicode 负号后，以留存的原始跨期和贡献回答离线回放，均通过数值检查。没有把离线回放计为裁判通过，也不把初测耗时、分数或调用量写成最终线上提升。

## 安装、运行和复测

在项目根目录执行以下命令。本次已在本机完成安装和同步。新环境安装模型需要下载固定版本的公开权重。管理员同步需要现有 NEON_DATABASE_URL 及数据库扩展权限。

```powershell
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m risklens.embedding
.\.venv\Scripts\python -m risklens.vector_store
.\.venv\Scripts\python -m streamlit run app.py
```

模型默认位于 runtime/bge，部署包使用 models/bge。模型文件总计约 24.45 MB，部署脚本只额外复制已固定哈希的两个公开文件。保留原有启动入口。以下命令中只有 --live 会调用已配置的生成模型并消耗模型额度。

```powershell
.\.venv\Scripts\python -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python -X utf8 -m evaluation.route_check
.\.venv\Scripts\python -X utf8 -m evaluation.v4
.\.venv\Scripts\python -X utf8 -m evaluation.v4 --live
```

本地证据位于 runtime/v4_offline.json、runtime/v4_live_initial.json、runtime/v4_live.json 和 runtime/v4_final.log。仅在本地保留评测记录。没有将修改推送 GitHub 或发布至 Streamlit Cloud。
