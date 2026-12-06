"""运行：python -m streamlit run app.py"""
import hashlib
import io
import zipfile

import pandas as pd
import plotly.express as px
import streamlit as st

from agent import run_agent
from analytics import (FIELDS, METRICS, available_metrics, inspect_dataset,
                       normalize, query_metrics, safe_csv)
from demo import make_demo
from provider import settings

st.set_page_config(page_title='RiskLens', page_icon='📊', layout='wide')
st.title('RiskLens｜贷后风控分析 Agent')
st.caption('第一阶段起步版：看板＋真实工具调用。公开演示仅使用模拟或脱敏数据。')


def reset_chat():
    st.session_state.display = []
    st.session_state.turns = []
    st.session_state.last_query = None
    # 不重置调用计数，避免通过更换数据重复获取会话额度。


for name, value in [('display', []), ('turns', []), ('last_query', None),
                    ('attempts', 0), ('source', ''), ('loaded_source', ''),
                    ('data_version', ''), ('last_call_time', 0.0)]:
    if name not in st.session_state:
        st.session_state[name] = value


def show_result(result, chart_type='line', key='current'):
    if 'rows' not in result or not result['rows']:
        return
    frame = pd.DataFrame(result['rows'])
    st.caption(result['metric_name'] + '｜' + '、'.join(result['months']))
    if '分组' in frame:
        if chart_type == 'line':
            fig = px.line(frame, x='分组', y='比例', markers=True)
        else:
            fig = px.bar(frame, x='分组', y='比例')
        fig.update_yaxes(tickformat='.1%')
    else:
        fig = px.bar(frame, x='渠道', y='变化')
        fig.update_yaxes(tickformat='.1%')
    st.plotly_chart(fig, width='stretch', key=key)
    st.dataframe(frame, hide_index=True)
    st.caption('数值表中的比例为0—1；变化为比例差。' + result.get('note', ''))
    st.download_button('下载这张图的数据 CSV', safe_csv(frame),
                       file_name='risklens_result.csv', key=f'download_{key}')


with st.sidebar:
    st.header('数据入口')
    mode = st.radio('选择数据', ['内置模拟数据', '上传脱敏数据'])
    st.download_button('下载标准样例 CSV', safe_csv(make_demo()), 'risklens_demo.csv')
    upload = None
    sheet = None
    encoding = 'utf-8-sig'
    if mode == '上传脱敏数据':
        st.caption('仅上传脱敏的账户—月份宽表。金额为同一币种、同一单位。')
        upload = st.file_uploader('CSV 或 xlsx，最多10MB', type=['csv', 'xlsx'])
        encoding = st.selectbox('CSV 编码', ['utf-8-sig', 'gb18030'])
        if upload and upload.name.lower().endswith('.xlsx'):
            try:
                if upload.size > 10 * 1024 * 1024:
                    raise ValueError('文件超过10MB。')
                content = upload.getvalue()
                with zipfile.ZipFile(io.BytesIO(content)) as z:
                    if sum(x.file_size for x in z.infolist()) > 50 * 1024 * 1024:
                        raise ValueError('xlsx解压内容超过50MB。')
                book = pd.ExcelFile(io.BytesIO(content), engine='openpyxl')
                sheet = st.selectbox('选择工作表', book.sheet_names)
                book.close()
            except Exception:
                st.error('无法读取xlsx：请检查文件格式、大小和工作表。')
                st.stop()
    config = settings()
    st.caption('模型：' + (config['MODEL_NAME'] or '尚未配置'))
    st.caption(f'本会话模型提问已用 {st.session_state.attempts}/20 次。')
    if st.button('清空对话'):
        reset_chat()

if mode == '内置模拟数据':
    source = 'demo-v1'
else:
    if upload is None:
        if st.session_state.source != 'waiting':
            reset_chat()
            st.session_state.source = 'waiting'
            st.session_state.pop('df', None)
        st.info('请上传文件，或切换到内置模拟数据。')
        st.stop()
    source = hashlib.sha256(upload.getvalue()).hexdigest() + str(sheet) + encoding

if source != st.session_state.source:
    reset_chat()
    st.session_state.source = source
    st.session_state.pop('df', None)

if mode == '内置模拟数据':
    if 'df' not in st.session_state or st.session_state.loaded_source != source:
        st.session_state.df = make_demo()
        st.session_state.loaded_source = source
        st.session_state.data_version = 'demo-v1'
else:
    try:
        if upload.size > 10 * 1024 * 1024:
            raise ValueError('文件超过10MB。')
        raw = (pd.read_csv(io.BytesIO(upload.getvalue()), dtype=str, encoding=encoding, nrows=50_001)
               if upload.name.lower().endswith('.csv') else
               pd.read_excel(io.BytesIO(upload.getvalue()), dtype=str, sheet_name=sheet, nrows=50_001))
        if len(raw) > 50_000 or len(raw.columns) > 100 or raw.empty:
            raise ValueError('请使用1—50,000行、最多100列的数据。')
        st.subheader('字段映射：首次导入请核对含义')
        st.dataframe(raw.head(10), hide_index=True)
        with st.form('mapping_' + source):
            options = ['不使用'] + list(raw.columns)
            mapping = {}
            for field, aliases in FIELDS.items():
                guessed = next((c for c in raw if c in [field] + aliases), '不使用')
                mapping[field] = st.selectbox(field, options, index=options.index(guessed))
            confirmed = st.checkbox('已核对字段、DPD分桶、金额单位与固定月初欠款回收口径；数据已脱敏。')
            accepted = st.form_submit_button('确认映射并生成基础看板')
        if accepted:
            if not confirmed:
                st.error('请先核对并确认口径。')
            else:
                st.session_state.pop('df', None)
                st.session_state.loaded_source = ''
                df = normalize(raw, {k: '' if v == '不使用' else v for k, v in mapping.items()})
                reset_chat()
                st.session_state.df = df
                st.session_state.loaded_source = source
                st.session_state.data_version = hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()[:12]
    except (ValueError, UnicodeError, OSError) as exc:
        st.error(str(exc))
        st.stop()

if 'df' not in st.session_state or st.session_state.loaded_source != source:
    st.info('完成字段确认后开始分析。')
    st.stop()
df = st.session_state.df
st.caption(f'当前数据版本：{st.session_state.data_version}；样例不代表真实经营表现。')
with st.expander('数据范围与指标定义'):
    st.json(inspect_dataset(df))

left, right = st.columns([2, 1])
with left:
    st.subheader('自动基础看板')
    tabs = st.tabs(['月末逾期', '月初M1恶化', '月初M2回收'])
    for tab, metrics in zip(tabs, [['m1_share', 'm2_share'], ['m1_to_m2plus_rate'], ['m2_recovery_rate']]):
        with tab:
            for metric in metrics:
                if metric in available_metrics(df):
                    result = query_metrics(df, {'metric': metric})
                    show_result(result, key='base_' + metric)
                else:
                    st.info(METRICS[metric] + '：缺少必要字段，暂不计算。')

with right:
    st.subheader('与 Agent 对话')
    question = None
    prompts = ['最近三个月的 M1、M2 指标有什么变化？',
               '哪个渠道的风险上升最明显？优先比较M1到M2+恶化率，缺字段时先说明。',
               '请结合数据，生成一份贷后分析摘要。']
    for i, text in enumerate(prompts):
        if st.button(text, key=f'prompt_{i}', width='stretch'):
            question = text
    for index, item in enumerate(st.session_state.display):
        with st.chat_message(item['role']):
            st.markdown(item['text'])
            for j, trace in enumerate(item.get('traces', [])):
                with st.expander('计算依据：' + trace['tool']):
                    st.json(trace)
                if 'metric_name' in trace['result']:
                    show_result(trace['result'], trace.get('args', {}).get('chart_type', 'line'), f'history_{index}_{j}')
    typed = st.chat_input('例如：只看A渠道，换成柱状图')
    question = typed or question
    if question:
        import time
        if st.session_state.attempts >= 20:
            st.warning('本会话已达演示提问上限。该限制不是全站防刷机制。')
        elif time.monotonic() - st.session_state.last_call_time < 3:
            st.info('请稍候几秒再提问。')
        else:
            st.session_state.attempts += 1
            st.session_state.last_call_time = time.monotonic()
            st.session_state.display.append({'role': 'user', 'text': question})
            try:
                with st.spinner('模型正在选择工具，程序正在计算…'):
                    result = run_agent(df, question, st.session_state.turns,
                                       st.session_state.last_query)
                for trace in result['traces']:
                    if trace['tool'] == 'query_metrics' and 'rows' in trace['result']:
                        st.session_state.last_query = trace['result']['params']
                if result['turn']:
                    st.session_state.turns.append(result['turn'])
                st.session_state.display.append({'role': 'assistant', 'text': result['text'], 'traces': result['traces']})
            except Exception as exc:
                status = getattr(exc, 'status_code', None)
                text = str(exc) if isinstance(exc, ValueError) else f'模型连接失败：{type(exc).__name__}，HTTP={status}。请按手册排查。'
                st.session_state.display.append({'role': 'assistant', 'text': text})
            st.rerun()
