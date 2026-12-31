import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

BASE = 'http://127.0.0.1:8787'
PROJECT = Path(__file__).resolve().parent.parent


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode('utf-8'))


status, body = post('/api/ai/reference', {
    'slug': 'beauty',
    'base_url': 'http://127.0.0.1:8899/v1',
    'api_key': 'test-key',
    'model': 'mock-model',
    'force': True,
})
print('AI reference status', status)
print(json.dumps(body, ensure_ascii=False, indent=1)[:1200])

with urllib.request.urlopen(BASE + '/api/entry/beauty', timeout=20) as resp:
    entry = json.loads(resp.read().decode('utf-8'))
print('entry ai_reference:', json.dumps(entry.get('ai_reference'), ensure_ascii=False, indent=1)[:800])

# Remove the mock result so the shipped database does not pretend it is real.
conn = sqlite3.connect(PROJECT / 'data' / 'sep.db')
conn.execute('DELETE FROM ai_references WHERE slug=?', ('beauty',))
conn.commit()
conn.close()
print('mock reference removed')
