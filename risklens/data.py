"""Upload, semantic suggestions, explicit corrections and export."""
import csv, hashlib, io, json, re, zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from .features import age_band
from .governance import SELECTED, SOURCE, SOURCE_IDS, keep_columns, normalized
from .models import CorrectionPlan, MappingResponse

FIELDS = {
 "account_id":("Account ID / 账户编号",["account id","账户编号","合同号","借据号","借据编号","贷款账号"]),
 "customer_id":("Customer ID / 客户编号",["customer id","客户编号","客户号","客户id"]),
 "month":("统计月份",["月份","统计月","统计账期","报告期","账期"]),
 "snapshot_date":("观察日期",["观察日期","统计日期","截面日期"]),
 "closing_dpd":("月末DPD",["月末dpd","月末逾期天数","月末逾期日数","期末dpd"]),
 "opening_dpd":("月初DPD",["月初dpd","月初逾期天数","期初dpd"]),
 "closing_principal_balance":("未偿本金（元）",["月末本金","剩余本金","剩余本金_万元","本金余额","月末本金余额"]),
 "opening_overdue_amount":("月初逾期欠款",["月初逾期欠款"]),
 "recovered_opening_overdue_amount":("对应月初欠款回收",["月初欠款回收金额","对应月初欠款回收"]),
 "channel":("渠道",["渠道","获客渠道"]),
 "region":("地区",["地区","区域"]),
 "age":("年龄",["年龄","客户年龄"]),
 "industry":("行业",["行业","客户行业"]),
 "education":("学历",["学历"]),
 "vehicle_type":("车型",["车型"]),
 "dealer":("经销商",["经销商"]),
 "collection_team":("催收组",["催收组","催收小组"]),
 "currency":("币种",["币种","货币"]),
}
for position, (target, purpose) in SELECTED.items():
    label = SOURCE[position][1]
    if target not in FIELDS:
        FIELDS[target] = (label, [])
    FIELDS[target][1].append(label.lower())

NUMERIC={"arrears","post_writeoff_recovered","closing_dpd","opening_dpd","age","closing_principal_balance","opening_overdue_amount","recovered_opening_overdue_amount"}
DIMENSIONS=["product","agency","channel","region","industry","education","vehicle_type","dealer","collection_team","age_band"]
def digest(data):
    return hashlib.sha256(data).hexdigest()
def frame_hash(df):
    metadata=json.dumps(df.attrs,sort_keys=True,ensure_ascii=False) if df.attrs.get("flexible") else ""
    return digest((df.to_csv(index=False, na_rep="")+metadata).encode("utf-8"))
def redact(text, *, limit=100):
    s=str(text)
    s=re.sub(r"[\w.+-]+@[\w.-]+", "[邮箱]", s)
    s=re.sub(r"(?<!\d)\d{11,18}(?!\d)", "[标识]", s)
    return s[:limit]
def csv_bytes(df):
    out=df.copy()
    def safe(v):return "'"+v if isinstance(v,str) and re.match(r"^\s*[=+@-]",v) else v
    out.columns=[safe(c) for c in out.columns]
    for c in out.select_dtypes(include=["object","string"]).columns:
        out[c]=out[c].map(safe)
    return out.to_csv(index=False,na_rep="").encode("utf-8-sig")
def sheets(content):
    if len(content)>48*1024*1024: raise ValueError("文件超过48MB")
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        if len(z.infolist())>2000 or sum(x.file_size for x in z.infolist())>50*1024*1024:
            raise ValueError("xlsx解压规模超限")
    with pd.ExcelFile(io.BytesIO(content),engine="openpyxl") as x:
        if len(x.sheet_names)>20: raise ValueError("工作表超过20个")
        return x.sheet_names
def read_upload(content, filename, encoding="utf-8-sig", sheet=None):
    if not content or len(content)>48*1024*1024: raise ValueError("文件为空或超过48MB")
    ext=Path(filename).suffix.lower()
    if ext==".csv":
        text=content.decode(encoding)
        header=next(csv.reader(io.StringIO(text)),[])
        if not header or any(not c.strip() for c in header) or len(header)!=len(set(header)):
            raise ValueError("CSV表头为空或重复，请修正")
        selected_columns = keep_columns(header)
        if len(header)>200 or len(selected_columns)>100 or not selected_columns:
            raise ValueError("支持最多200个源字段；治理后需保留1—100列")
        df=pd.read_csv(io.StringIO(text),usecols=selected_columns,dtype=str,nrows=100001,keep_default_na=False)
    elif ext==".xlsx":
        names=sheets(content)
        selected=sheet or names[0]
        if selected not in names: raise ValueError("工作表不存在")
        import openpyxl
        book=openpyxl.load_workbook(io.BytesIO(content),read_only=True,data_only=False)
        ws=book[selected]
        if (ws.max_row or 0)>100001 or (ws.max_column or 0)>200:
            book.close();raise ValueError("仅支持100,000行，最多200个源字段；请移除超范围格式与空白区域")
        cells=next(ws.iter_rows())
        if any(c.data_type=="f" for c in cells):
            book.close();raise ValueError("表头存在Excel公式，请转换为固定值")
        header=[c.value for c in cells]
        if any(v is None or not str(v).strip() for v in header) or len(header)!=len(set(header)):
            book.close(); raise ValueError("Excel表头为空或重复")
        for row in ws.iter_rows(min_row=2,max_row=min(ws.max_row,100002)):
            if any(c.data_type=="f" for c in row):
                book.close(); raise ValueError("存在Excel公式，请在原表转为固定值后上传")
        book.close()
        selected_columns = keep_columns(header)
        if not 1 <= len(selected_columns) <= 100:raise ValueError("治理后需保留1—100列")
        df=pd.read_excel(io.BytesIO(content),usecols=selected_columns,dtype=str,sheet_name=selected,engine="openpyxl",nrows=100001,keep_default_na=False)
    else: raise ValueError("仅支持CSV和xlsx")
    if df.empty or len(df)>100000 or len(df.columns)>100: raise ValueError("仅支持1—100,000行，最多100列")
    if any(len(str(c))>100 for c in df.columns): raise ValueError("字段名超过100字")
    df = df.fillna("").astype(str)
    df.attrs["omitted_columns"] = len(header) - len(selected_columns)
    return df
def profile(raw):
    cols=[]
    for i,c in enumerate(raw):
        s=raw[c].str.strip().replace("",pd.NA)
        n=pd.to_numeric(s,errors="coerce")
        cols.append({"source":f"c{i}","label":redact(c),"missing":int(s.isna().sum()),
                     "unique":int(s.nunique()),"kind":"numeric" if n.notna().mean()>.8 else "text"})
    return {"rows":len(raw),"columns":cols}
def suggest_rules(raw):
    hints=[]
    for i,c in enumerate(raw):
        key=str(c).strip().lower()
        target=next((k for k,(_,aliases) in FIELDS.items() if key in [k]+aliases),"")
        source_id = SOURCE_IDS.get(normalized(c))
        if source_id in SELECTED: target = SELECTED[source_id][0]
        reason = SELECTED[source_id][1] if source_id in SELECTED else "别名候选，需核对实际含义"
        if key in ["用户id","用户编号","user_id","userid"]:
            target=""; reason="可能是客户号或账户号，请按真实粒度选择，不能强行匹配"
        if key in ["dpd","逾期天数","回款","实收金额","账龄"]:
            target="";reason="时点或金额/账龄含义有歧义，需要决定"
        hints.append({"source":f"c{i}","column":c,"target":target,"reason":reason,
                      "scale":10000 if "万元" in key else 1})
    return hints
def suggest_model(raw, requester):
    p=profile(raw)
    result=MappingResponse.model_validate(requester(
        "你是字段映射助手。仅根据脱敏画像给json候选，不补客户信息。用户ID要区分account_id/customer_id，"
        "总回款不等于固定月初欠款回收，MOB不等于DPD。仅用给定source ID和标准字段。"
        "返回json {suggestions:[{source,target,reason}]}。",
        {"profile":p,"fields":{k:v[0] for k,v in FIELDS.items()}},prompt_version="mapping-v1"))
    ids={f"c{i}" for i in range(len(raw.columns))}
    out=suggest_rules(raw)
    for h in result.suggestions:
        if h.source not in ids or h.target not in FIELDS: raise ValueError("模型返回不存在的字段")
        item=out[int(h.source[1:])]
        item.update(target=h.target,reason="模型建议（必须核对）："+h.reason)
    return out
def parse_month(value):
    s=str(value).strip()
    if re.fullmatch(r"\d{6}",s): s=s[:4]+"-"+s[4:]
    if re.fullmatch(r"\d{4}[-/]\d{1,2}([-/]\d{1,2})?( [\d:]+)?",s):
        d=pd.to_datetime(s,errors="raise")
        return d.strftime("%Y-%m")
    raise ValueError("月份/日期无法明确解析："+s[:25])
def correct(raw, plan):
    plan=CorrectionPlan.model_validate(plan)
    if not plan.cohort_confirmed: raise ValueError("请确认数据覆盖范围、时点、币种与所选修正")
    if len({x.source for x in plan.columns})!=len(plan.columns): raise ValueError("同一源列重复映射")
    targets=[x.target for x in plan.columns]
    if len(set(targets))!=len(targets): raise ValueError("多个源列不能映射到同一标准字段")
    if any(x.target not in FIELDS and not (plan.flexible and x.target=="source__"+x.source) for x in plan.columns):
        raise ValueError("标准字段不在白名单，原字段只能保留自身来源")
    original=raw.copy(deep=True);working=raw.copy(deep=True)
    edits=set()
    for edit in plan.cell_edits:
        if not re.fullmatch(r"c\d+",edit.source) or int(edit.source[1:])>=len(raw.columns) or edit.row-2>=len(raw):
            raise ValueError("单元格修正位置不存在")
        key=(edit.row,int(edit.source[1:]))
        if key in edits:raise ValueError("同一单元格不能重复修正")
        edits.add(key)
        if str(working.iloc[edit.row-2,key[1]])!=edit.old_value:raise ValueError("单元格原值不一致，请核对行号与当前版本")
        working.iloc[edit.row-2,key[1]]=edit.value
    out=pd.DataFrame(index=raw.index);excluded=pd.Series(False,index=raw.index);changes=[]
    labels={};kinds={}
    for d in plan.columns:
        if not re.fullmatch(r"c\d+",d.source) or int(d.source[1:])>=len(raw.columns): raise ValueError("原始字段不存在")
        source=raw.columns[int(d.source[1:])]
        s=working[source].astype("string").str.strip().replace("",pd.NA)
        if d.special_missing: s=s.mask(s.isin(["999","-999","999.0","-999.0"]))
        missing=s.isna()
        if d.missing=="exclude": excluded|=missing
        elif d.missing=="unknown":
            if d.target in NUMERIC or d.target in ["month","snapshot_date","account_id","customer_id"]:
                raise ValueError("数值/日期/关键标识不能用“未知”字符串填充，请保留空值或隔离")
            s=s.fillna("未知")
        elif d.missing=="fill":
            if not d.fill_value.strip(): raise ValueError("请填写有真实依据的修正值")
            s=s.fillna(d.fill_value.strip())
        if d.target in NUMERIC:
            numeric=pd.to_numeric(s,errors="coerce")
            bad=s.notna() & (numeric.isna() | ~np.isfinite(numeric.fillna(0)))
            if bad.any(): raise ValueError(f"{source}含无法解析数值，先修正原件或隔离")
            if (numeric.dropna()<0).any(): raise ValueError(f"{source}存在负数")
            if d.target.endswith("dpd"):
                if ((numeric.dropna()%1)!=0).any(): raise ValueError("DPD必须为整数")
                if numeric.isin([999,9999]).any(): raise ValueError("DPD含特殊码，请明确选择特殊码作为缺失或修正原件")
            if d.scale!=1 and d.target not in {"closing_principal_balance","opening_overdue_amount","recovered_opening_overdue_amount","arrears","post_writeoff_recovered"}:
                raise ValueError("只有金额字段允许万元转换")
            s=numeric*d.scale
        elif d.scale!=1:
            raise ValueError("原字段通用分析保留原单位；需要万元转换时请确认对应的业务金额字段")
        if d.target in {"origination_month"}:
            keys = s.dropna().unique()
            s = s.map({k:parse_month(k) for k in keys})
        out[d.target]=s
        labels[d.target]=str(source);kinds[d.target]=d.kind
        changes.append({"原字段":str(source),"标准字段":d.target,"倍率":d.scale,"原缺失数":int(missing.sum()),"处理":d.missing,"特殊码转缺失":d.special_missing})
    # Preserve unmapped input as local-only extra columns; never send to the model.
    mapped={int(d.source[1:]) for d in plan.columns}
    for i,c in enumerate(raw):
        if i not in mapped:
            out[f"source__c{i}"]=working[c].astype("string").str.strip().replace("",pd.NA)
            labels[f"source__c{i}"]=str(c);kinds[f"source__c{i}"]="auto"
    if "snapshot_date" in out and normalized(labels.get("snapshot_date","")) == normalized("报表日期"):
        dates = pd.to_datetime(out.snapshot_date, errors="coerce", format="mixed")
        if (dates.isna() & ~excluded).any():
            raise ValueError("报表日期缺失或无效，请修正或隔离")
        excluded |= ~dates.dt.is_month_end
        if excluded.all():
            raise ValueError("五页看板使用月末快照，请上传至少一个自然月末的报表日期")
    issues=original.loc[excluded].copy()
    if not issues.empty: issues.insert(0,"_source_row",issues.index+2)
    out=out.loc[~excluded].reset_index(drop=True)
    if out.empty: raise ValueError("修正后没有可用记录")
    for c in ["account_id","customer_id"]:
        if c in out and out[c].isna().any(): raise ValueError(f"{c}缺失，请补充真实标识或在清单中隔离缺失行")
    if "month" in out:
        if out.month.isna().any(): raise ValueError("月份缺失，请修正或隔离")
        out["month"]=out.month.map({k:parse_month(k) for k in out.month.unique()})
    elif "snapshot_date" in out:
        if out.snapshot_date.isna().any(): raise ValueError("观察日期缺失")
        out["month"]=out.snapshot_date.map({k:parse_month(k) for k in out.snapshot_date.unique()})
    elif plan.snapshot:
        out["month"]=parse_month(plan.snapshot)
    elif not plan.flexible: raise ValueError("请映射观察日期/月份，或明确填写单截面日期")
    key=(["account_id","month"] if "account_id" in out else (["customer_id","month"] if "customer_id" in out else [])) if "month" in out else []
    if key and out.duplicated(key).any(): raise ValueError("标识＋月份重复，先核对冲突，系统不自动去重")
    if "age" in out:
        if (out.age.dropna()>120).any(): raise ValueError("年龄超过120，请核对真实值")
        out["age_band"]=age_band(out.age)
    if "currency" not in out: out["currency"]=plan.currency
    a,b="opening_overdue_amount","recovered_opening_overdue_amount"
    if {a,b}<=set(out) and ((out[b]-out[a])>1e-6).any(): raise ValueError("对应回收超过月初欠款，请核对单位或含义")
    if plan.transforms:
        from .transforms import apply_steps
        apply_steps(out, labels, kinds, changes, plan.transforms, FIELDS)
    out.attrs={"flexible":plan.flexible,"column_labels":labels,"column_kinds":kinds}
    report={"input_rows":len(raw),"output_rows":len(out),"excluded_rows":int(excluded.sum()),
            "changes":changes,"missing":{c:int(out[c].isna().sum()) for c in out},"currency":plan.currency,
            "cell_edits":[e.model_dump() for e in plan.cell_edits],
            "note":"保留额外原字段；通用分析按记录口径，业务指标需满足真实字段与时点条件；缺失DPD不填0。"}
    return out,report,issues
