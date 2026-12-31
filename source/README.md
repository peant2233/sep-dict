# source

这个目录不包含 SEP-CN 的完整 Markdown 快照，也不包含 SEP 目录页的原件。

本仓库只随附两个小型元数据缓存：

- `sep-canonical-titles.json`：从 SEP 条目页补全的英文标题，用于替代目录页里被截断的标题。
- `sep-retired-links.json`：已退休 SEP 条目到当前替代条目的重定向表。

运行 `python scripts/fetch_sources.py` 会把以下上游文件下载到这里（已被 `.gitignore` 忽略）：

- `SEP-CN-main/`：SEP-CN 项目的 Markdown 快照。
- `sep-contents.html`：SEP 当前目录页。

`python -m sepdict.build` 会读取这些文件并生成 `data/sep.db`。上游内容仍受各自许可与版权约束；本仓库不把这些文件纳入版本控制。
