# Contributing

欢迎改进这个本地 SEP 阅读器。提交改动前请先阅读以下边界。

## 可以提交的内容

- `server.py`、`sepdict/`、`static/`、`scripts/` 中的代码与界面改动。
- 构建流程、文档、测试、截图和可复现的元数据缓存。
- 不涉及 SEP / SEP-CN 正文再分发的改进。

## 不要提交的内容

- `data/sep.db` 及任何从 SEP-CN 生成的完整数据库。
- `source/SEP-CN-main/`、`source/sep-contents.html` 或其他上游全文快照。
- `ai_config.json`、`.env`、任何 API Key 或浏览器配置。
- `.builddeps/`、`.venv/`、`work/` 等本机构建产物。

这些路径已经在 `.gitignore` 中。如果你在本地测试时生成了它们，请不要用 `git add -f` 强行加入。

## 本地验证

```powershell
python -m pip install -r requirements-build.txt
python scripts/fetch_sources.py
python -m sepdict.build
python server.py --open
```

如果改动涉及 AI 参考功能，可以用本地 mock 测试，不消耗真实 API：

```powershell
python scripts/mock_ai_server.py
python scripts/test_ai_api.py
```

## 内容与许可

- 不要把本仓库当作 SEP 全文的镜像或再分发渠道。
- SEP 条目版权属于各条目作者；SEP-CN 的许可证并不消除上游版权问题。
- 新增第三方依赖时，请同时更新 `requirements-build.txt` 和 `NOTICE.md` 中的说明。
- 提交界面截图时，请避免包含 API Key、本机路径或其他个人信息。

## 讨论方式

- 功能建议：请描述具体词条、操作步骤与期望结果。
- Bug：请附上复现步骤、运行环境（Python 版本、系统）和必要的报错信息；**不要粘贴 API Key**。
- 涉及上游数据格式变化时，请尽量同时给出 `scripts/inspect_db.py` 或构建日志中的相关输出。
