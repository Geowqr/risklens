"""只在 Python 服务端读取密钥。两个供应商使用同一套调用接口。"""
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI


def settings():
    load_dotenv(Path(__file__).with_name('.env'), override=False)
    config = {k: os.getenv(k, '') for k in (
        'MODEL_PROVIDER', 'MODEL_BASE_URL', 'MODEL_NAME', 'MODEL_API_KEY')}
    # 云端从 Streamlit Secrets 获取；本地未创建文件不属于错误。
    try:
        import streamlit as st
        for k in config:
            if k in st.secrets:
                config[k] = str(st.secrets[k])
    except (FileNotFoundError, RuntimeError):
        pass
    if not config['MODEL_PROVIDER']:
        config['MODEL_PROVIDER'] = 'deepseek'
    return config


def request(messages, tools=None, timeout=15):
    config = settings()
    if not config['MODEL_API_KEY'] or config['MODEL_API_KEY'].startswith('replace_'):
        raise ValueError('请先在 .env 或云端 Secrets 中配置 MODEL_API_KEY。')
    if not config['MODEL_BASE_URL'] or not config['MODEL_NAME']:
        raise ValueError('请补充 MODEL_BASE_URL 和 MODEL_NAME。')
    extra = ({'thinking': {'type': 'disabled'}}
             if config['MODEL_PROVIDER'] == 'deepseek'
             else {'enable_thinking': False})
    client = OpenAI(api_key=config['MODEL_API_KEY'],
                    base_url=config['MODEL_BASE_URL'],
                    timeout=timeout, max_retries=0)
    try:
        return client.chat.completions.create(
            model=config['MODEL_NAME'], messages=messages,
            tools=tools or None, max_tokens=1200,
            extra_body=extra, timeout=timeout)
    finally:
        client.close()
