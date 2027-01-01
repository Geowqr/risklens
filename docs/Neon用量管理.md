# RiskLens v5.4.0 用量管理

## 首次配置

1. 用你自己的账号打开 [Neon Console](https://console.neon.tech/)，创建免费 PostgreSQL 项目 risklens-usage。尽量选择靠近应用服务的区域，不需要开启 Neon Auth。
2. 在项目首页点击 Connect。选默认分支、数据库和有建表权限的角色，启用 Connection pooling，复制完整的 PostgreSQL URI。保留问号及其后的 SSL 参数。不要复制 psql 命令或外层引号。[连接文档](https://neon.com/docs/connect/connect-from-any-app)
3. 打开 Streamlit Community Cloud 工作区，找到 RiskLens，点击菜单中的 Settings → Secrets。保留已有模型配置，在任何 [分组] 之前添加下列顶层设置。替换所有示例值，不要把真实值放入源码、日志或聊天。

```toml
NEON_DATABASE_URL = "填入完整连接串"
VISITOR_SECRET = "密码管理器生成的独立随机值，至少32位"
RISKLENS_OWNER_EMAIL = "替换为唯一所有者的 Google 邮箱"
```

4. 保存并等待重新加载。Google 登录后从侧栏锁形图标进入开发者工作台。普通访客无需登录。开发者权限仅限本会话，退出后恢复普通模式。不要频繁更换 VISITOR_SECRET，轮换会改变匿名标识。
5. 在 Neon 的 Tables 中刷新 public 架构，确认出现 risklens_usage。SQL Editor 可只读核对今日汇总。

```sql
SELECT d, COUNT(*) AS calls, SUM(turns) AS turns,
       SUM(input_tokens + output_tokens) AS tokens,
       SUM(micro_yuan)/1000000.0 AS budget_cny
FROM risklens_usage
WHERE d = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai')::date::text
GROUP BY d
```

## 计量口径

每个模型调用预留一条明细，用任务标识合并轮数。仅保存匿名访客、网络摘要、时间、用途和用量，不写入问题、回答或原始文件。按明细汇总个人及全站额度，首次访问自动建表，核验协议时清理已满 30 天的记录。北京时间零点切换统计日期。默认游客每天 10 个任务，Google 账号 30 个任务，均为每日 1 元，全站每日 10 元。取消个人及全站每日 Token 数量限制。剩余 Token 百分比按个人剩余预算计算。普通访客每分钟 5 轮。单次最多输出 3000 Token。共享网络在 60 秒超过 60 轮时暂缓普通访客请求。Cookie 有效期 30 天。禁用 Cookie 或更换浏览器可能被识别为新访客。

请求前按文本长度估算输入并预留输出，返回后按服务商 usage 结算。超时或缺失 usage 会保留预留量。Flash 按请求发起时的北京时间计价，周一至周五（中国节假日除外）09:00–12:00、14:00–18:00 每百万未命中输入、输出、命中输入分别为 2、8、0.04 元，其他时段为 1、4、0.02 元。每次结算向上取整至微元。未发布日历的年份按普通工作周处理。定期更新 chinesecalendar 并核对 [官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。其他模型按 9 元和 27 元估算，缓存按未命中计算，仅其他模型可通过 PRICE_INPUT_CNY_M 和 PRICE_OUTPUT_CNY_M 设置正整数单价。更换模型请同步核对价格。估算存在偏差，严格控制现金支出还应使用服务商侧限额。

没有 NEON_DATABASE_URL 时使用实例内 SQLite，实例重建可能清空额度。已配置 Neon 但连接失败时暂停付费调用，不切换空库。检查连接串、角色权限和网络。额度校验不可用时仍可使用本地工具。

## 个人开发者模式

原密码入口已停用。所有者首次进入时绑定验证邮箱与 Google 账号摘要，后续须同时匹配，身份过期请重新登录。保持 ACCOUNT_IDENTITY_KEY 稳定。协作者通过锁形入口复制账号标识，由所有者授权或撤销。协作者可以查看运营和预警并运行离线实验。所有账号的普通对话按统一账本计量，所有者可按用户类型调整每日任务及 API 上限。

所有者在「历史存档」可查看旧版保存的开发者对话，普通访客消息正文和文件不入库。risklens_developer_chats 独立保存明文记录，直至数据库所有者删除，不适用 30 天用量清理。请勿保存敏感数据，并限制数据库角色访问权限。

## 访客协议

通过签名 Cookie 和访客摘要识别浏览器。risklens_consent 以访客摘要为主键，保存条款版本、确认与到期时间，不记录 IP。确认后固定有效 30 天，浏览不续期，撤回即删除。核验时同步清理过期同意和用量明细。数据库故障时暂停进入工作台，恢复后重新核验。
