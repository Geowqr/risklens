"""Reject only clear unrelated requests. Never require a knowledge-base hit."""
import re

REFUSAL = "我主要协助金融风控、数据分析和相关技术工作。这个问题超出了服务范围。如果涉及具体业务或表格，可以补充场景。"
RELATED = re.compile(r"金融|风控|风险|信贷|信用|贷款|违约|逾期|保险|银行|证券|股票|基金|投资|资金|财务|经济|利率|业务|商业|销售|客户|经营|收入|收益|市场|数据|字段|报表|看板|指标|图表|报告|变量|特征|相关性|相关系数|回归|建模|模型|算法|编程|代码|统计|概率|样本|面试|求职|简历|知识库|人工智能|机器学习|Python|Excel|SQL|Agent|RAG|API|credit|loan|risk|finance|data|insurance",re.I)
OFF_TOPIC = re.compile(r"天气|气温|下不下雨|会下雨|天空.{0,10}(蓝|颜色)|地球.{0,10}(太阳|自转|公转)|(?:推荐|介绍|找).{0,8}(电影|电视剧|动漫|游戏|景点)|(?:写|来|作).{0,8}(爱情诗|情诗|情书)|讲.{0,5}笑话|红烧肉|菜谱|教我做饭|weather|sky.{0,10}blue|earth.{0,15}sun",re.I)


def unrelated(text, columns=(), previous=""):
    q = re.sub(r"\s+","",text)
    if not OFF_TOPIC.search(q) or RELATED.search(q):
        return False
    if any(len(str(c))>=2 and str(c) in q for c in columns) and re.search("表|列|分布|占比|分析|筛选|趋势|提取|计算|缺失|对比",q):
        return False
    if re.match(r"^(那|如果|还有|换成|对于|考虑|这个)",q) and RELATED.search(previous):
        return False
    return True

