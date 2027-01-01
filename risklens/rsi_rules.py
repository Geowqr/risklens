"""Finite patch language. Child reads only identifiers and bounded scalar examples."""
import json
import re
import sys
from types import SimpleNamespace

TOPICS = ("指标口径","工具调用","前后矛盾","意图理解","其他质疑")
BASE = {}
BASE['classify'] = '''def classify(text):
    if not re.search("不对|错了|有误|有问题|不一致|矛盾|算错|确定吗|质疑|不一样|是不是没|没调用|理解错|不正确|不合理|不准确|算重|重复统计",text):
        return ""
    for topic, words in zip(TOPICS,("计算|指标|分母|分子|逾期|口径|统计|算|DPD","工具|调用","不一致|矛盾|不一样","理解|意思")):
        if re.search(words,text,re.I):
            return topic
    return TOPICS[-1]'''
BASE['bucket'] = '''def bucket(v):
    if pd.isna(v): return "Unknown"
    if v==0:return "正常"
    if v<=30:return "M1"
    if v<=60:return "M2"
    if v<=90:return "M3"
    return "M4+"'''
TARGETS = {"classify":"console.py","bucket":"metrics.py"}

# Each production is trusted source. User text, model output and test inputs never
# become Python source. Rules are ordered by semantic specificity.
GUARDS = {
    "classify": {
        "intent": ('"理解错" in text or "不是这个意思" in text', "意图理解"),
        "missing": ('"工具" in text and any(w in text for w in ("没调用", "没有调用", "未调用", "没用", "没使用"))', "工具调用"),
        "conflict": ('any(w in text for w in ("不一致", "矛盾", "不一样")) and any(w in text for w in ("上次", "上回", "之前", "前后", "两次", "昨天"))', "前后矛盾"),
        "doubt": ('"确定" in text and any(w in text for w in ("指标", "口径", "分母", "怎么算", "这么算", "这样算")) and any(w in text for w in ("吗", "？", "?"))', "指标口径"),
        "denominator": ('"分母" in text and any(w in text for w in ("用错","重复","有误"))', "指标口径"),
    },
    "bucket": {
        "negative": ("v < 0", "Unknown"),
        "integer": ("v % 1 != 0", "Unknown"),
    },
}


def source(target, selected):
    options = GUARDS[target]
    if type(selected) is not list or any(type(i) is not str or i not in options for i in selected):
        raise ValueError("非法变更")
    lines = BASE[target].splitlines()
    at = 1 if target=="classify" else 2
    lines[at:at] = [f"    if {test}:\n        return {label!r}"
                    for name,(test,label) in options.items() if name in selected]
    return "\n".join(lines)


def validate(target, values):
    if len(values)>128:
        raise ValueError("样本超限")
    for val in values:
        if target=="classify":
            if type(val) is not str or len(val)>200:
                raise ValueError("无效句子")
        elif val is not None and (type(val) not in (float,int) or not abs(val)<=100000):
            raise ValueError("无效 DPD")


def _child():
    def restrict(event, args):
        if event.startswith(("socket.","subprocess.","os.","ctypes.","winreg.","shutil.")) or event in ("open","import"):
            raise PermissionError("blocked")
    if not sys.flags.isolated or not sys.flags.no_site:
        raise RuntimeError("需要隔离模式")
    if sys.platform!="win32":
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(2,2))
        resource.setrlimit(resource.RLIMIT_AS,(128*1024*1024,)*2)
    sys.addaudithook(restrict)
    target, variants, values = json.loads(sys.stdin.buffer.read(65536))
    validate(target, values)
    if len(variants)>32:
        raise ValueError("候选超限")
    env = {"__builtins__":{"any":any,"zip":zip}, "TOPICS":TOPICS, "re":re,
           "pd":SimpleNamespace(isna=lambda x:x is None)}
    results = []
    for ids in variants:
        # Only compile the known baseline and the trusted grammar above.
        exec(compile(source(target,ids),"<fixed-rule>","exec"),env)
        results.append([env[target](value) for value in values])
    sys.stdout.buffer.write(json.dumps(results).encode())


if __name__=="__main__":
    _child()
