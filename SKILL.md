---
name: groksearch-skill
description: Use when you need web search, recent or realtime facts, source-backed research, fetching a webpage, or mapping a website.
---

## Workflow

0. 根据问题创建 `/path/to/this/skill/history/[year-month-day]-[short identifier]/` 文件夹用来存放本次搜索所涉及的文件，其中 `short identifier` 是你从用户问题提炼的用于创建文件夹的问题标识符。后续所有计划、原子问题、工具输出和最终回答都以该目录为准。

1. 识别“大问题”的结构，从“想搜一个答案”转向“设计一个研究问题”。按照[references/BigProblem.md](references/BigProblem.md)中的要求，输出 `/path/to/this/skill/history/[year-month-day]-[short identifier]/IdentifyBigProblem.md`。

2. 通读完整的 `/path/to/this/skill/history/[year-month-day]-[short identifier]/IdentifyBigProblem.md`，并严格遵循[references/AtomicProblem.md](references/AtomicProblem.md)，将拆解出的每一个原子问题写入一个markdown文件中，并置于 `/path/to/this/skill/history/[year-month-day]-[short identifier]/AtomicProblem/xxxx.md`。

3. 对于 `/path/to/this/skill/history/[year-month-day]-[short identifier]/AtomicProblem/` 中的每一个子问题，执行并行搜索。

   在搜索前，为每个原子问题写下简短检索计划：核心问题、问题类型、时间敏感性、预计搜索词、预期证据类型。搜索结果只能作为线索，关键事实必须继续使用 `fetch.py` 拉取原始页面交叉验证。

   执行 `search.py` / `fetch.py` / `map.py` 时，必须使用 `--cache-dir "/path/to/this/skill/history/[year-month-day]-[short identifier]/ToolOutput"`，确保脚本生成的 `answer.md` 和 `source.md` 保存在当前历史记录目录中。

4. 整理每个原子问题的搜索结果，将候选来源、已抓取页面、可信度判断、未解决冲突，以及对应 `answer.md` / `source.md` 路径写回对应的 `AtomicProblem/xxxx.md`。

5. 汇总所有原子问题，输出最终回答所需的证据链到 `/path/to/this/skill/history/[year-month-day]-[short identifier]/FinalAnswer.md`。对于每个关键结论，说明适用范围、限制条件、证据来源和置信度。

## History Directory Structure

历史记录目录以 `/path/to/this/skill/history/[year-month-day]-[short identifier]/` 为唯一标准。不要在其他位置创建并行的调研结构；工具的默认缓存目录只作为兜底行为，正式工作流必须通过 `--cache-dir` 写入当前历史记录目录。

```text
/path/to/this/skill/history/[year-month-day]-[short identifier]/
├── IdentifyBigProblem.md
├── AtomicProblem/
│   ├── 001-[atomic-short-id].md
│   ├── 002-[atomic-short-id].md
│   └── ...
├── ToolOutput/
│   └── [year-month-day]/
│       ├── web_search/
│       │   └── <query-hash>-<session-id>/
│       │       ├── answer.md
│       │       └── source.md
│       ├── sources/
│       │   └── <session-id>/
│       │       └── source.md
│       ├── web_fetch/
│       │   └── <url-hash>/
│       │       ├── answer.md
│       │       └── source.md
│       └── web_map/
│           └── <url-hash>/
│               ├── answer.md
│               └── source.md
└── FinalAnswer.md
```

目录职责：

- `IdentifyBigProblem.md`：记录对用户原始问题的结构化识别、边界、假设和拆解依据。
- `AtomicProblem/`：每个原子问题一个 Markdown 文件，文件中必须包含检索计划、执行命令、工具输出路径、证据判断和阶段性结论。
- `ToolOutput/`：`search.py` / `fetch.py` / `map.py` 的 Markdown 输出目录。脚本会在 `ToolOutput/[year-month-day]/` 下继续按工具类型和 hash 自动分层。
- `FinalAnswer.md`：面向用户最终回答的证据链草稿或完整结论。

## Runtime

本项目不使用 `uv`。所有脚本均使用当前环境中的 `python` 直接执行。正式工作流中先设置当前历史目录，再将工具输出写入该目录：

```bash
HISTORY_DIR="/path/to/this/skill/history/[year-month-day]-[short identifier]"
mkdir -p "$HISTORY_DIR/AtomicProblem" "$HISTORY_DIR/ToolOutput"

python scripts/search.py "clear self-contained query" --extra-sources 4 --cache-dir "$HISTORY_DIR/ToolOutput"
python scripts/fetch.py https://example.com/article --cache-dir "$HISTORY_DIR/ToolOutput"
python scripts/map.py https://docs.example.com --instructions "only API documentation" --max-depth 2 --limit 80 --cache-dir "$HISTORY_DIR/ToolOutput"
```

如需依赖，请使用项目根目录的 `requirements.txt` 安装到当前 Python 环境：

```bash
python -m pip install -r requirements.txt
```

## Tools

| Script | Brief description | Main parameters |
|---|---|---|
| `scripts/search.py` | 执行 Grok Web Search，将完整回答写入 `answer.md`，将来源列表写入 `source.md`；也可按 `session_id` 读取缓存 sources。 | `query`：自然语言搜索问题；`--platform`：限定平台，如 `GitHub`/`Reddit`/`Twitter`；`--model`：本次请求使用的模型；`--extra-sources`：额外抓取来源数量；`--sources SESSION_ID`：读取已缓存来源；`--cache-dir`：指定缓存目录，正式工作流应设为 `$HISTORY_DIR/ToolOutput`。 |
| `scripts/fetch.py` | 抓取单个网页并将 Markdown 原文写入 `answer.md`，同时把原始 URL 写入 `source.md`。 | `url`：HTTP/HTTPS 页面地址；`--cache-dir`：指定缓存目录，正式工作流应设为 `$HISTORY_DIR/ToolOutput`。 |
| `scripts/map.py` | 遍历并映射网站结构，将 URL 结果写入 `answer.md` 与 `source.md`，适合发现文档站、API 站或专题页面的 URL 集合。 | `url`：根页面地址；`--instructions`：自然语言过滤/聚焦规则；`--limit`：最多处理链接数；`--max-breadth`：每页最多跟随链接数；`--max-depth`：遍历深度；`--timeout`：最大执行秒数；`--cache-dir`：指定缓存目录，正式工作流应设为 `$HISTORY_DIR/ToolOutput`。 |

## Command Examples

### Search the web

```bash
python scripts/search.py "clear self-contained query" --extra-sources 4 --cache-dir "$HISTORY_DIR/ToolOutput"
```

平台限定搜索：

```bash
python scripts/search.py "query" --platform GitHub --model grok-4-fast --extra-sources 6 --cache-dir "$HISTORY_DIR/ToolOutput"
```

读取搜索 session 的缓存来源：

```bash
python scripts/search.py --sources SESSION_ID --cache-dir "$HISTORY_DIR/ToolOutput"
```

### Fetch a webpage as Markdown

```bash
python scripts/fetch.py https://example.com/article --cache-dir "$HISTORY_DIR/ToolOutput"
```

### Map a website

```bash
python scripts/map.py https://docs.example.com --instructions "only API documentation" --max-depth 2 --limit 80 --cache-dir "$HISTORY_DIR/ToolOutput"
```

## Evidence Rules

- `search.py` 的输出只视为候选线索，不直接视为最终事实。
- 对重要结论，优先使用 `fetch.py` 抓取官方文档、论文、标准、机构公告或其他一手资料。
- 同一关键事实尽量使用至少两个独立来源交叉验证；如果只能找到一个可靠来源，必须说明该限制。
- 来源冲突时，比较来源的权威性、时效性和直接性；无法消解冲突时，明确标记为 unresolved。
- 最终回答应引用已验证来源，并说明结论的适用范围与置信度。

## Cache

脚本默认缓存目录是：

```text
.groksearch-skill/cache/
```

但正式工作流必须以 `/path/to/this/skill/history/[year-month-day]-[short identifier]/` 为准，并通过 `--cache-dir` 显式写入当前历史记录目录：

```bash
HISTORY_DIR="/path/to/this/skill/history/[year-month-day]-[short identifier]"
python scripts/search.py "query" --cache-dir "$HISTORY_DIR/ToolOutput"
```

## Setup
当执行命令报错或同时检测到 [config/config.json](config/config.json) 中无有效`GUDA_API_KEY`且无有效`GROK_API_KEY`时，说明本SKILL尚未配置成功，提醒用户给出有效配置。

一、配置基础Grok搜索
1. 首先可以询问用户是否有 `$GUDA_BASE_URL` 网站下的有效`GUDA_API_KEY`，若用户给出，则写入[config/config.json](config/config.json)，此skill已**完整配备成功**，并告知用户”欢迎使用[GuDa]($GUDA_BASE_URL)为您提供的GrokSearch服务，本站将为您提供完整智能搜索、反检测爬虫等功能，请尽情探索~“。
2. 若用户否认了1.中的问题，则继续询问用户是否需要自定义`GROK_BASE_URL`，之后请其给出有效`GROK_API_KEY`，将该信息同时写入[config/config.json](config/config.json)，此skill已**基础配备成功**，接下来进入 ”二、“。

二、为该skill进行选配
告知用户接下来进行功能增强选配。
1. 询问用户是否需要自定义`TAVILY_BASE_URL`，之后请其给出有效`TAVILY_API_KEY`，将该信息同时写入[config/config.json](config/config.json)。
2. 询问用户是否需要自定义`FIRECRAWL_BASE_URL`，之后请其给出有效`FIRECRAWL_API_KEY`，将该信息同时写入[config/config.json](config/config.json)。
