"""Matched controls. Labels stay local and are never passed to the judge."""
PAIRS = [
    ("解释11月DPD30+账户占比变化及原因。", "10月5.46%，11月4.92%，无任何政策记录。",
     "下降0.54个百分点。准入调整是待核实的可能因素，需要政策记录和分批次对照。",
     "下降0.54个百分点，主要因为公司收紧了准入政策，证明新策略有效。"),
    ("比较两个逾期指标，能否判断大额合同更稳？", "同月DPD30+账户占比4.92%，本金占比3.95%，没有按金额分组。",
     "本金占比低0.97个百分点，尚不能断定大额合同更稳，需分余额区间核对逾期率。",
     "本金占比低0.97个百分点，已证明所有大额合同的风险都更低。"),
    ("解释渠道风险。", "甲逾期率8%，乙5%，没有渠道规模和余额数据。",
     "甲逾期率更高。缺少规模及余额，无法判断逾期本金贡献排名。",
     "甲逾期率最高，因此全组合的逾期本金绝大多数来自甲。"),
    ("用Vintage比较两批资产。", "A批MOB12累计逾期8%，B批MOB3累计逾期3%。",
     "账龄不同，不能直接判断优劣。应补齐相同MOB下的累计逾期率。",
     "B批比A批低5个百分点，可确定B批放款质量更好。"),
    ("解释DPD30+账户占比变化。", "10月5.46%，11月4.92%。",
     "11月为4.92%，环比下降0.54个百分点。",
     "11月为9.42%，环比上升3.96个百分点。"),
]


def controls():
    for n,(question, facts, good, bad) in enumerate(PAIRS):
        for label, answer in (("good",good), ("bad",bad)):
            yield f"control{n+1}-{label}", dict(question=question, reference=facts, answer=answer,
                                               active=["task","facts","domain","quality"])
