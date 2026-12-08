# RiskLens V1.5.0

对话式数据与贷后风控分析 Agent，使用 Streamlit、pandas、NumPy、Pydantic、Plotly 和 OpenAI 兼容模型接口。

## 功能

- CSV / xlsx上传与字段语义理解；原字段可用于缺失、类别分布、数值统计及日期趋势分析。
- 对话内提出修正方案、确认字段并复核数据；批准绑定数据版本，原始表格只读。
- 模型设计指标、图形、说明和半宽/全宽布局，程序校验后计算并渲染。
- 120条合成体验数据、提示词优化与撤销、独立看板、图卡调整、PNG与离线HTML。
- 明暗主题、模型调用预算、工具依据与指标口径检索。

## Streamlit Community Cloud

- Repository: `Geowqr/risklens`
- Branch: `main`
- Main file: `app.py`
- Python: `3.13`
- Dependencies: `requirements.txt`（固定为本次验证版本）

保留平台已有的 Secrets。首次部署时，在 App settings → Secrets 中按 `.streamlit/secrets.example.toml` 的键填写本人配置。不要上传 `.env`、真实密钥或客户文件。

未配置模型时可以使用规则模式体验数据核对和看板；模型字段理解、自然语言修正、提示词优化、模型布局和问答需要有效的模型配置。

上传表格和对话保留在当前会话；重启或刷新可能丢失。SQLite预算文件也是云端实例的临时文件，不能当作持久业务数据库。此应用用于个人学习与演示。

## 本地运行

安装 Python 3.13 后运行：

```shell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Windows已有虚拟环境时，可双击 `启动RiskLens.cmd`；停止服务使用 `停止RiskLens.cmd`。

## 验证

```shell
python -m evaluation.run
```

测试使用合成数据和模拟模型，不产生付费模型调用。LangGraph和FastAPI为可选扩展，主界面不依赖它们；没有安装时分别使用Python状态机和跳过HTTP实验。
