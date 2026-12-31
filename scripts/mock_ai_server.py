"""Tiny local OpenAI-compatible mock endpoint for testing the AI reference flow."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0') or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode('utf-8'))
        except Exception:
            body = {}
        prompt = ''
        try:
            prompt = body['messages'][-1]['content']
        except Exception:
            pass
        title_line = next((line for line in prompt.splitlines() if line.startswith('条目：')), '条目：测试词条')
        text = (
            '这是一段由本地模拟服务返回的中文参考，用于验证 API 链路是否畅通。'
            + title_line.replace('条目：', '测试条目：', 1)
            + '。真实使用时，这里会由你配置的模型根据 SEP 英文开头生成约两百字的参考。'
        )
        data = {
            'id': 'mock-chatcmpl-1',
            'object': 'chat.completion',
            'choices': [
                {'index': 0, 'message': {'role': 'assistant', 'content': text}, 'finish_reason': 'stop'}
            ],
        }
        payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        print('[mock]', fmt % args, flush=True)


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 8899), Handler).serve_forever()
