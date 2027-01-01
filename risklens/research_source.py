"""Read-only code index and independent execution boundary for research."""
import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from functools import lru_cache

ROOT=Path(__file__).resolve().parents[1]
# Security, persistence, model transport and the approval mechanism are not patch targets.
PROTECTED={"cloud_control","cloud_view","accounts","usage","usage_view","consent","console","console_view","workflow","runtime",
           "memory","semantic_memory","ui","turn","approval","governance","evolution","skill_loader"}
LIBS={"math","re","statistics","datetime","decimal","collections","itertools","unicodedata","json","functools","string","fractions","operator","bisect","typing"}
DENY={"open","eval","exec","compile","getattr","setattr","delattr","globals","locals","vars",
      "__import__","breakpoint","input","help","dir","print","quit","exit","memoryview","classmethod","staticmethod"}
VM=Path(__file__).with_name("research_vm.py")


def sha(x):
    return hashlib.sha256(x if isinstance(x,bytes) else x.encode()).hexdigest()


def dump(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False)


def run(code,name,args):
    raw=dump([dict(code=code,name=name,args=args)]).encode()
    if len(raw)>110000 or len(args)>64:
        raise ValueError("候选或样本过长")
    env={k:os.environ[k] for k in ("SystemRoot","WINDIR","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS") if k in os.environ}
    with tempfile.TemporaryDirectory() as wd:
        p=subprocess.run([sys.executable,"-I","-B",str(VM)],input=raw,env=env,cwd=wd,
                         capture_output=True,timeout=25,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if p.returncode:
        raise ValueError("WASI 执行失败或超过资源限额")
    result=json.loads(p.stdout)[0]
    if len(result)!=len(args) or not all(isinstance(x,list) and len(x)==2 and type(x[0]) is bool for x in result):
        raise ValueError("无效隔离进程响应")
    return result


def names(node):
    return {n.id for n in ast.walk(node) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}


def check(code,kind,name,original=None):
    if not isinstance(code,str) or not code.strip() or len(code)>9000:
        raise ValueError("源代码为空或超过限制")
    tree=ast.parse(code,feature_version=(3,12))
    nodes=tree.body
    if not nodes or not all(isinstance(n,ast.FunctionDef) and not n.decorator_list for n in nodes):
        raise ValueError("只允许无装饰器的函数定义")
    funcs={f.name:f for f in nodes}
    if len(funcs)!=len(nodes) or name not in funcs or (kind=="patch" and len(nodes)!=1):
        raise ValueError("函数接口不符")
    if kind=="workflow":
        reachable={name}
        for _ in nodes:
            reachable |= set().union(*(names(funcs[n]) for n in reachable)) & funcs.keys()
        if len(reachable)<3:
            raise ValueError("工作流至少需两个可达的步骤函数")
    if original:
        prev=ast.parse(original).body[0]
        if any(ast.dump(getattr(prev,k))!=ast.dump(getattr(funcs[name],k)) for k in ("args",)) or (
            ast.unparse(prev.returns) if prev.returns else "")!=(ast.unparse(funcs[name].returns) if funcs[name].returns else ""):
            raise ValueError("禁止改变原签名")
    for n in ast.walk(tree):
        if isinstance(n,(ast.Global,ast.Nonlocal,ast.ClassDef,ast.ImportFrom,ast.AsyncFunctionDef)):
            raise ValueError("不支持该语法")
        if isinstance(n,ast.Import) and any(a.name not in LIBS or a.asname for a in n.names):
            raise ValueError("仅允许函数内导入指定的标准库")
        if isinstance(n,ast.Attribute) and (n.attr.startswith("_") or n.attr in ("format_map","system","popen","load","dump","read","write")):
            raise ValueError("不可访问该属性")
        if isinstance(n,ast.Name) and (n.id in DENY or n.id.startswith("__")):
            raise ValueError("不可用的函数或名称 "+n.id[:40])
        if isinstance(n,ast.FunctionDef):
            if n.decorator_list or n.type_params:
                raise ValueError("禁止装饰器和类型参数")
            for val in n.args.defaults+n.args.kw_defaults:
                if val is not None:
                    ast.literal_eval(val)
            if n is not nodes[0] or not original:
                if n.returns or any(a.annotation for a in ast.walk(n.args) if isinstance(a,ast.arg)):
                    raise ValueError("新增函数请省略注解")
    if kind=="patch":
        # Free names must already exist in the original function or be safe builtins.
        import builtins
        new_names=names(tree)-names(ast.parse(original))-set(dir(builtins))
        defined={n.id for n in ast.walk(tree) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
        defined |= {n.arg for n in ast.walk(tree) if isinstance(n,ast.arg)}
        defined |= {n.name for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.alias,ast.ExceptHandler))}
        if new_names-defined:
            raise ValueError("出现未声明的新依赖")
    return ast.unparse(tree)


def eligible(path):
    return (path.parent==ROOT/"risklens" and not path.is_symlink() and path.resolve()==path
            and path.stem not in PROTECTED and not path.stem.startswith(("_","rsi","research"))
            and path.suffix==".py")


def safe_text(text):
    if re.search(r"(?i)api[_-]?key|password|secret|access_token|bearer |connection_string|https?://|[\w.-]+@[\w.-]+\.|[a-zA-Z0-9_-]{58,}", text):
        raise ValueError("材料可能包含敏感信息，请移除后重试")


@lru_cache(maxsize=300)
def parse(path,mtime,size):
    src=path.read_text(encoding="utf8")
    tree=ast.parse(src)
    out={}
    for node in tree.body:
        if isinstance(node,ast.FunctionDef) and not node.decorator_list and node.end_lineno-node.lineno<120:
            body="\n".join(src.splitlines()[node.lineno-1:node.end_lineno])
            try:
                safe_text(body)
            except ValueError:
                continue
            out[node.name]=(node,body)
    return out,tree


def module(path):
    if not eligible(path):
        raise ValueError("该模块受保护")
    stat=path.stat()
    return parse(path,stat.st_mtime_ns,stat.st_size)


def search(q):
    words=set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2}",q.lower()))
    words |= {q[i:i+2] for i in range(len(q)-1) if re.fullmatch("[一-龥]{2}",q[i:i+2])}
    result=[]
    for path in (ROOT/"risklens").glob("*.py"):
        if not eligible(path):
            continue
        functions,_=module(path)
        for name,(node,source) in functions.items():
            ref=path.stem+"."+name
            score=sum(50*(w==name.lower())+10*(w in ref.lower())+min(3,source.lower().count(w)) for w in words)
            if ref in q:
                score+=500
            result.append((score,ref,node.lineno))
    return sorted(result,key=lambda t:(-t[0],t[1]))


def locate(ref):
    if not re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*",ref):
        raise ValueError("无效函数引用")
    mod,name=ref.split(".")
    path=ROOT/"risklens"/(mod+".py")
    functions,tree=module(path)
    if name not in functions:
        raise ValueError("函数已不存在或超出范围")
    node,body=functions[name]
    required=names(node)
    helpers=[]
    for _ in range(4):
        for k,(n,src) in functions.items():
            if k!=name and k in required and src not in helpers:
                required |= names(n)
                helpers.append(src)
    pre=["from __future__ import annotations"]
    for n in tree.body:
        if isinstance(n,ast.Import):
            for a in n.names:
                if a.name in LIBS and (a.asname or a.name) in required:
                    pre.append("import "+ast.unparse(a))
        if isinstance(n,ast.ImportFrom) and n.module in LIBS and n.level==0:
            pre.append(ast.unparse(n))
        if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in required:
            try:
                ast.literal_eval(n.value)
            except (TypeError,ValueError):
                if not (isinstance(n.value,ast.Call) and ast.unparse(n.value.func)=="re.compile"):
                    continue
            pre.append(ast.unparse(n))
    prefix="\n".join(pre+helpers)+"\n"
    safe_text(prefix)
    if len(prefix)>6000:
        raise ValueError("依赖过长，无法隔离复现")
    return path,node,body,prefix


def replace(ref,base,code):
    path,node,old,_=locate(ref)
    raw=path.read_bytes()
    if sha(raw)!=base:
        raise ValueError("基线已发生变化")
    code=check(code,"patch",node.name,old)
    nl="\r\n" if b"\r\n" in raw else "\n"
    lines=raw.decode().splitlines(True)
    ending=nl if lines[node.end_lineno-1].endswith("\n") else ""
    lines[node.lineno-1:node.end_lineno]=[code.replace("\n",nl)+ending]
    new="".join(lines).encode()
    ast.parse(new.decode())
    return path,new,"".join(difflib.unified_diff(raw.decode().splitlines(True),new.decode().splitlines(True),
                                            fromfile=path.name,tofile=path.name))
