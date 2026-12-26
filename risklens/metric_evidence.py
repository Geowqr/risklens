"""Preload local definitions for domain questions, never for a pure data request."""
import re
from .knowledge_catalog import catalog, source_refs


def definition_ids(question, entry):
    if entry not in ("knowledge", "main"):
        return ()
    q = re.sub(r"\s+", "", question.lower())
    definition = re.search(r"口径|定义|公式|分[子母]|如何计算|怎么算|怎么计算|含义|解释|什么|差异|区别|区分|是否包括|如何确定|为何|为什么|作用|能否混用|是否相同|影响相同|是否等于", q)
    if entry == "main" and (not definition or re.search(
            r"绘制|画图|看板|报告|运行|生成|训练|本月|最新月|20\d\d[-年]|环比下降|排名|筛选|趋势|风险归因", q)):
        return ()
    ids = []
    if re.search(r"(逾期|本金|渠道|风险).{0,8}贡献", q) and not re.search(r"百分点贡献|变化贡献|贡献分解", q):
        ids.append("contribution")
        if re.search("逾期率|账户占比", q):
            ids.append("dpd30")
    if re.search("vintage|(?<![a-z])mob(?![a-z])|放款批次|同账龄", q):
        ids.append("vintage")
    if re.search("迁移|滚动率|恶化率|恢复正常|逾期变为正常|转正常", q):
        ids.append("migration")
        if re.search("滚动|恶化", q):
            ids.append("roll")
        if re.search("正常|治愈", q):
            ids.append("cure")
    if re.search("未偿本金|本金余额|期末余额|月末余额|原始放款金额|本金未收", q):
        ids.extend(("balance", "field_closing_principal_balance"))
    if re.search("合同号|合同编号|月快照|跨月", q):
        ids.extend(("field_account_id", "field_month"))
    thresholds = re.findall(r"dpd(1|30|60)(?!\d)", q)
    amount = re.search("本金|金额|余额", q)
    account = re.search("账户|合同数|笔数", q)
    if not thresholds and amount and account and "占比" in q and "contribution" not in ids:
        # Use the same threshold for both definitions, explicitly as an example.
        thresholds = ["30"]
    for threshold in dict.fromkeys(thresholds):
        if account or not amount:
            ids.append("dpd"+threshold)
        if amount:
            ids.append("dpd"+threshold+"_balance")
    if definition or entry == "knowledge":
        # Additional registered metric names, including new catalog entries.
        for doc in catalog()[0]:
            title = re.sub(r"\s+", "", doc["title"].lower())
            if doc["category"] == "metric" and title in q and not doc["id"].startswith("dpd"):
                ids.append(doc["id"])
    return tuple(dict.fromkeys(ids))


def preload(ids):
    records, version = catalog()
    index = {d["id"]:d for d in records}
    docs = [index[k] for k in ids if k in index]
    return dict(stage="chat", knowledge_version=version, retrieval="项目口径预检索",
                evidence=docs, sources=source_refs(docs), status="命中" if docs else "无命中")


HINT = """
本轮已从项目知识库检索口径，见当前会话状态中的 metric_evidence。仅用相关条目，引用格式 [知识:条目ID]。
按条目逐一核对指标、观察时点、分子、分母、单位、阈值及缺失处理。账户占比按有效合同数，本金占比按未偿本金，
渠道内部逾期率与逾期本金贡献率不可共用分母。若用户没指定阈值，应明确标注举例口径。
条目不足时可补查 search_knowledge，不能编造；真实数据仍需调用数据工具。不要重复查询已有条目。"""


CHANNEL_UNITS = """
核对两个分式的量纲：逾期本金贡献率＝渠道 DPD30+ 未偿本金金额 / 组合可计算 DPD30+ 未偿本金金额（元/元）。
渠道内部 DPD30+ 账户逾期率＝渠道内 DPD≥30 的合同数 / 渠道内 DPD 有效合同数（份/份）。
请明确写出两套分子和分母，渠道内部账户率的分子和分母都不得使用本金金额。"""


def validate_definition(text, docs):
    """Guard explicit amount/count mixups in channel comparison formulas."""
    index = {d["id"]: d for d in docs}
    if not {"contribution","dpd30"} <= index.keys():
        return text
    plain = re.sub(r"[*_ \t]", "", text)
    plain = re.sub(r"\[知识:[^\]]+\]", "", plain)
    sections = re.split(r"(渠道(?:内部|内|自身)?(?:DPD30\+)?(?:账户)?逾期率|内部率|账户逾期率|账户占比|账户率|贡献率|本金占比)", plain, flags=re.I)
    for label, body in zip(sections[1::2], sections[2::2]):
        account = label not in ("贡献率", "本金占比")
        body = re.split(r"。|\n#|\n\||；|，(?=[^，\n]{0,12}率的?分[子母])", body, maxsplit=1)[0]
        incompatible = r"本金|金额|资产规模" if account else r"合同数|账户数|合同笔数"
        for match in re.finditer(r"(?:[=＝÷/]|分[子母](?:是|为|取|用|：|:))([^。；\n，、|]{1,55})", body):
            part = re.split(r"不是|不能|不可|而非|并非|不应|不含|不按|无需|不使用|不得", match[1])[0]
            if re.search(incompatible, part):
                return ("高贡献不一定意味着渠道内部逾期率高，渠道规模也会影响贡献。按项目 DPD30+ 口径：\n\n"
                        "逾期本金贡献率（元/元）：" + index["contribution"]["text"] + " [知识:contribution]\n\n"
                        "渠道内部账户逾期率（份/份）：限定在同一渠道，" + index["dpd30"]["text"] + " [知识:dpd30]")
    return text
