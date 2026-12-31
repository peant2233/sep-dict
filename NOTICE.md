# 来源、版权与许可说明

本仓库是一个**非官方、面向本地个人阅读**的 SEP 中文词典项目，与斯坦福大学、SEP 编辑部或 SEP-CN 项目均无隶属关系。

## 本仓库不包含什么

本仓库只包含软件代码、构建脚本、文档和少量元数据缓存。**不包含**：

- `data/sep.db` 或任何由 SEP / SEP-CN 正文生成的数据库；
- SEP-CN 的完整 Markdown 快照；
- SEP 目录页原件；
- API Key、`.env`、`ai_config.json` 或预生成的中文参考。

`python scripts/fetch_sources.py` 会在用户本机从上游获取数据，`python -m sepdict.build` 会在本机生成 `data/sep.db`。这些文件不应提交到本仓库。

## 内容来源

- **中文译文、词条标题与目录结构**：来自 [Rivensa/SEP-CN](https://github.com/Rivensa/SEP-CN)。该项目的 `LICENSE` 为 BSD 3-Clause，已保存在 [`third_party/SEP-CN/LICENSE`](third_party/SEP-CN/LICENSE)。SEP-CN 自身也说明其内容来自 SEP 原文，并包含机器翻译。
- **英文词条、作者信息、英文标题与原文链接**：来自 [Stanford Encyclopedia of Philosophy](https://plato.stanford.edu/)。SEP 各条目的版权归其作者所有。
- **随仓库的元数据缓存**：`source/sep-canonical-titles.json`（从 SEP 条目页补全的英文标题）和 `source/sep-retired-links.json`（已退休条目到当前替代条目的重定向表）。它们不含条目正文，但来源仍是 SEP 页面。
- **构建时的数据快照**：由用户本地下载的上游版本决定，本仓库本身不固定一份正文数据。

## 使用范围

本项目的代码与本地检索索引用于个人学习、检索和阅读。SEP 条目与 SEP-CN 译文可能受各自版权和许可约束；**不要因为本仓库包含构建脚本就推定可以公开再分发其内容**。如需公开部署、批量再发布或商业使用，请先阅读 SEP 的版权与引用说明，并分别联系相关权利人/项目维护者确认。

引用 SEP 条目时，请以 SEP 英文原版为准确认作者、年份、版本与 URL。本词典中的中文标题、摘要与正文不替代原典引用。

## 本项目的代码

除第三方内容外，本项目编写的服务器、界面、构建脚本和本地索引以 MIT License 发布，见 [`LICENSE`](LICENSE)。

## 第三方组件

- **SEP-CN**：BSD 3-Clause，见 [`third_party/SEP-CN/LICENSE`](third_party/SEP-CN/LICENSE)。
- **MathJax 3.2.2**（公式渲染）：Apache License 2.0，见 [`third_party/MathJax/LICENSE`](third_party/MathJax/LICENSE)。本地打包文件为 `static/mathjax/tex-svg.js`。
- **构建期依赖**：`markdown-it-py`、`mdurl`、`nh3`、`lxml`（构建脚本使用）。这些依赖只在重新生成数据库时使用；运行 `server.py` 只需要 Python 标准库。完整依赖及其许可证请参考各项目的发布包。

## 翻译质量声明

SEP-CN 中的中文内容包含机器翻译，可能缺失术语、错译、漏译或与最新版 SEP 英文条目不同步。部分条目的英文标题在 SEP-CN 中被缩写；本词典在可获得时从 SEP 页面标题补全，并在页面中保留官方原文链接。遇到关键论证、直接引语、参考文献或引用格式，请回到 SEP 英文原版。

## AI 参考

“AI 参考”是可选功能：它会把 SEP 英文条目开头（`preamble`）发送给用户配置的 OpenAI 兼容 Chat Completions API，并生成一段中文参考。该功能**不内置 API Key**，也不代表 SEP 编辑或作者的观点。生成结果可能包含错误、遗漏或过度概括，词条页会标注“仅供参考”；引用前请核对 SEP 英文原文。API Key 只保存在用户浏览器 localStorage 中，或保存在本机 `ai_config.json` / 环境变量中；词典数据库只保存生成的中文参考、模型名、Base URL 与时间，不保存 Key。使用第三方 API 时，还须遵守该服务商的条款与隐私政策。
