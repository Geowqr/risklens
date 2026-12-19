"""先执行本文件验证真实模型连接。不会打印密钥。"""
from provider import request

if __name__ == '__main__':
    try:
        response = request([{'role': 'user', 'content': '请仅回复：连接成功'}])
        print(response.choices[0].message.content)
    except Exception as exc:
        status = getattr(exc, 'status_code', None)
        if isinstance(exc, ValueError):
            print(str(exc))
        else:
            print(f'连接失败：{type(exc).__name__}，HTTP 状态={status}。'
                  '请按手册核对密钥、模型、地址、余额和网络；不要公开密钥。')
        raise SystemExit(1)
