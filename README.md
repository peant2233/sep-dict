# SEP 哲学词典

一个在本地运行的 SEP（Stanford Encyclopedia of Philosophy，斯坦福哲学百科全书）中文词典 / 阅读器。它把 SEP 的词条结构、作者与英文出处，与 [SEP-CN](https://github.com/Rivensa/SEP-CN) 的中文译文放在同一个本地数据库中，并提供检索、主题浏览、阅读页与可选的 AI 参考。

> 非官方项目，与斯坦福大学、SEP 编辑部或 SEP-CN 项目无隶属关系。中文译文来自 SEP-CN，包含机器翻译；引用请以 SEP 英文原版为准。

![首页（浅色主题）](screenshots/home-light.png)

## 这个仓库不包含什么

**本仓库只包含软件代码、构建脚本和少量元数据，不包含 SEP / SEP-CN 的正文数据，也不包含 `data/sep.db`、API Key 或任何预生成的中文参考。** 原因不是技术问题，而是内容权利问题：

- SEP 英文条目由各条目作者享有版权；SEP 网站提供阅读与引用渠道，但不等于允许批量再分发全文。
- SEP-CN 的仓库使用 BSD-3-Clause，但它翻译/整理的内容仍来自 SEP；把整部译文的数据库直接放进公开仓库存在风险。
- 所以本仓库把“软件”和“内容”分开：用户在自己的机器上从上游获取快照、构建本地数据库，并自行确认使用范围。

`scripts/fetch_sources.py` 会下载 SEP-CN 主分支快照和 SEP 目录页；`python -m sepdict.build` 会在本地生成 `data/sep.db`。这个数据库只应在本机使用，**不要把它提交到公开仓库**。

## 快速开始（从源码构建）

需要 Python 3.10 或更高版本，以及可用的网络连接。

```powershell
python -m pip install -r requirements-build.txt
python scripts/fetch_sources.py
python -m sepdict.build
python server.py --open
```

然后访问 <http://127.0.0.1:8787/>。首次构建大约需要一两分钟，生成的数据库约 208 MB。

- Windows 构建完成后也可以双击 `start.bat`。
- `start.bat` / `start.ps1` 会优先使用 `.venv`，其次尝试 `py -3` / `python`；项目内没有第三方运行依赖，服务器只需要 Python 标准库。
- 构建依赖：`markdown-it-py`、`nh3`、`lxml`，只在生成数据库时使用。
- `source/sep-canonical-titles.json` 与 `source/sep-retired-links.json` 是随仓库提供的元数据缓存，用于补全英文标题和重定向已退休链接；它们不含正文。完整的上游快照由 `fetch_sources.py` 按需下载。

`scripts/fetch_sources.py` 只负责下载和展开文件；是否将内容用于本地阅读、研究或引用，请遵守 SEP 与 SEP-CN 的相应要求。

## 功能

- 中文子串、英文单词前缀、作者与正文全文检索；标题命中优先。
- `/` 或 `Ctrl+K` 打开快捷搜索与标题建议。
- 按 A–Z 或 SEP-CN 主题浏览；支持“仅看中文译文”。
- 词条页：中英文标题、作者、日期、中文速览、自动目录、子条目与相关条目。
- 异名检索、SEP 原文链接、本地收藏、深浅主题、字号调节、MathJax 公式渲染、手机适配。
- 已退休的旧 SEP 链接会重定向到当前替代条目。
- 可选 AI 参考：为暂无中文正文的待译词条，根据 SEP 英文开头生成一段简短中文参考并缓存在本地。

![词条阅读页](screenshots/entry-light.png)

## AI 参考（可选）

点击右上角星形图标，填入一个 OpenAI 兼容的 Chat Completions API。默认预设是：

| 预设 | Base URL | 模型 |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| Ollama（本地） | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` |

- 生成时会读取 SEP 英文条目的 `preamble`（导言），要求模型只依据该材料写一段中文参考。
- 结果缓存到 `data/sep.db` 的 `ai_references` 表；再次打开不会重复调用。
- API Key 只保存在当前浏览器 localStorage 中，不会写入数据库；也可以使用服务器端配置：

  ```powershell
  $env:SEP_AI_BASE_URL = "https://api.deepseek.com/v1"
  $env:SEP_AI_MODEL = "deepseek-chat"
  $env:SEP_AI_API_KEY = "sk-..."
  python server.py --open
  ```

  或复制 `ai_config.example.json` 为 `ai_config.json` 后填写。`ai_config.json` 已在 `.gitignore` 中，**不要提交**。

- 仓库不内置任何 API Key；不配置时，AI 参考区域不会发起调用。Ollama 等本机服务可以留空 Key。
- AI 生成内容不是 SEP 官方译文或作者表述，可能与英文原文有出入；界面会标注“仅供参考”，请对照原典。

![AI 参考示例](screenshots/ai-reference.png)

![AI 参考设置](screenshots/ai-settings.png)

## 目录结构

```text
sep-dict/
├─ server.py               本地 HTTP 服务器（仅标准库）
├─ sepdict/                构建与文本处理
│  ├─ build.py             生成 data/sep.db
│  ├─ official.py          解析 SEP 目录页
│  └─ text.py              标题切分、Markdown、FTS 分词
├─ static/                 单页前端、MathJax、图标
├─ data/                   本地数据库（构建后生成，不提交）
├─ source/                 上游快照（下载后生成）+ 元数据缓存
├─ scripts/                下载、构建、检查与测试脚本
├─ third_party/            SEP-CN / MathJax 的许可证
├─ start.bat / start.ps1 / start.sh
├─ requirements-build.txt  仅重建时需要
├─ NOTICE.md / LICENSE
└─ README.md
```

## 数据与限制

- SEP 原条目数量与目录会变化；不同时间构建得到的词条数可能略有差异。
- SEP-CN 的部分译文是机器翻译，可能存在术语不统一、漏译或错译；部分条目没有中文正文，界面会显示英文标题与 SEP 原文链接。
- SEP-CN 的“专题目录”页不一定对应 SEP 原站的一条独立长词条。
- 内容图片从 SEP 原站加载（联网时）；离线时文字、目录、检索和公式仍可使用。
- 中文译文、SEP 原文、第三方许可和其他限制的完整说明见 [`NOTICE.md`](NOTICE.md)。

## 参与贡献

请先阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)，尤其注意：

- 不要提交 `data/sep.db`、`source/SEP-CN-main/`、`source/sep-contents.html` 或任何 API Key。
- 不要提交 `ai_config.json`、`.env` 或 `.builddeps/`。
- 贡献代码前确认你的改动不引入对 SEP/SEP-CN 正文的再分发。

## 许可

- 本项目自写代码与本地检索部分：MIT，见 [`LICENSE`](LICENSE)。
- SEP-CN 内容与翻译：BSD 3-Clause，见 [`third_party/SEP-CN/LICENSE`](third_party/SEP-CN/LICENSE)。
- MathJax：Apache License 2.0，见 [`third_party/MathJax/LICENSE`](third_party/MathJax/LICENSE)。
- SEP 英文原文版权属于各条目作者。**不要把本仓库当作 SEP 全文的再分发渠道。**
