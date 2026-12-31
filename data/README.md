# data

这个目录不包含数据库文件。

运行下面的命令后，会在这里生成 `data/sep.db`（以及 SQLite 的临时日志文件）：

```powershell
python scripts/fetch_sources.py
python -m sepdict.build
```

`data/sep.db` 由 SEP-CN 的中文译文与 SEP 的元数据在本地构建，内容权利属于上游；不要提交到公开仓库，也不要在没有确认许可的情况下再分发。数据库也不包含任何 API Key 或用户浏览器中的设置。
