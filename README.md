# RiskLens 第一阶段起步代码

这是供从零搭建教程使用的可运行参考起点，不是完整V1.1的全部实现。原执行方案不修改。

## 已提供

- Streamlit网页、三个示例问题、聊天历史。
- 1,440条固定模拟账户—月份记录。
- CSV/xlsx上传、手动字段映射与常见中文别名建议。
- M1/M2占比、月初M1到月末M2+恶化率、月初M2固定欠款回收率。
- 基础看板、查询结果图、CSV下载与工具执行依据。
- 支持DeepSeek或千问的真实Function Calling、轻量Harness、会话上下文。
- 不需要API的确定性计算测试和模拟模型工具调用测试。

## 本地启动（Windows PowerShell）

在本文件所在目录执行。先安装Python 3.13或已有的3.12，以及VS Code。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

编辑`.env`填写自己的API配置。已有`.env`不要重复覆盖。

```powershell
.\.venv\Scripts\python.exe check_api.py
.\.venv\Scripts\python.exe -m unittest -v test_core.py
.\.venv\Scripts\python.exe -m streamlit run app.py
```

若已有Python3.12，第一条使用`py -3.12 -m venv .venv`即可；后续命令不变。

## 配置

DeepSeek示例（模型与端点按2026-12-05核对的官方文档）：

```dotenv
MODEL_PROVIDER=deepseek
MODEL_BASE_URL=https://api.deepseek.com
MODEL_NAME=deepseek-flash
MODEL_API_KEY=填写你自己的密钥
```

千问示例：将Base URL替换为你的百炼业务空间、地域对应的OpenAI兼容地址，模型也要在该地域可用。

```dotenv
MODEL_PROVIDER=qwen
MODEL_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
MODEL_NAME=qwen-plus
MODEL_API_KEY=填写你自己的百炼密钥
```

上面千问地址是北京地域仍兼容的通用地址。优先复制控制台显示的业务空间专属地址；不能混用地域或Token Plan专属密钥。

`openai`只是兼容协议的Python SDK，此项目请求发往你配置的供应商，不要求另开OpenAI服务账号。

## 云端部署

把代码、requirements、README、PHASE2_BACKLOG和`.streamlit/config.toml`提交到GitHub；绝不上传`.env`、`.venv`、secrets或真实业务数据。进入Streamlit Community Cloud，选择仓库、分支和`app.py`，在Advanced settings的Secrets中配置四个变量，值使用TOML双引号字符串。Python选择3.13或3.12。

## 边界

- 已进行的真实验证记录见随附操作手册；没有使用用户API密钥，真实供应商连接和公网部署需按教程执行。
- 当前仅手工映射＋确定别名建议，没有大模型语义字段识别、自动单位换算、完整Vintage和自由看板布局。
- 当前导出CSV，不将未来的HTML/Excel能力标成已实现。
- 聊天中的结果图跟随工具参数更新；基础看板单独展示，尚未实现整页自然语言筛选。
- 每会话20次提问、每轮最多3次工具和4次模型请求、45秒总预算。会话额度不能替代全站防刷和账户侧费用控制。
- 只将结构化汇总与必要业务类别发送给模型，不传账户逐行明细。仅使用脱敏输入。
- 聊天输入会发送给模型供应商；当前未实现完整PII自动识别，请自行确保问题和业务类别也已脱敏。
- 依赖使用兼容版本范围，实测环境记录在手册；部署成功后可导出专属锁定版本文件。

## 后续

用户要求的失败案例、低样本、单位冲突和Excel对照实验均记录于[PHASE2_BACKLOG.md](PHASE2_BACKLOG.md)。
