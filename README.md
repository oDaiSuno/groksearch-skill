# groksearch-skill

[pi](https://github.com/earendil-works/pi-coding-agent) 框架下的 Web 搜索与来源溯源技能。围绕 Grok Web Search、Tavily、Firecrawl 三类能力，按「识别大问题 → 拆解原子问题 → 并行检索 → 交叉验证 → 汇总证据链」的工作流产出可追溯的研究结论。

## 能力一览

| 脚本 | 作用 | 关键参数 |
|---|---|---|
| `scripts/search.py` | 执行 Grok Web Search，将完整回答写入 `answer.md`，来源列表写入 `source.md`；也可按 `session_id` 读取缓存来源 | `query` · `--platform` · `--model` · `--extra-sources` · `--sources SESSION_ID` · `--cache-dir` |
| `scripts/fetch.py` | 抓取单个网页并以 Markdown 原文保存，同时记录原始 URL | `url` · `--cache-dir` |
| `scripts/map.py` | 遍历并映射站点结构，输出 URL 集合，适合发现文档站 / API 站 | `url` · `--instructions` · `--limit` · `--max-breadth` · `--max-depth` · `--timeout` · `--cache-dir` |

> `search.py` 的结果仅视为候选线索，重要事实必须用 `fetch.py` 抓取一手页面交叉验证。

## 目录结构

```text
groksearch-skill/
├── SKILL.md                        # 技能定义（pi 自动加载）
├── README.md
├── requirements.txt                # Python 依赖：httpx、tenacity
├── assets/
│   └── search-plan-template.json   # 检索计划模板
├── references/
│   ├── BigProblem.md               # 大问题识别方法论
│   └── AtomicProblem.md            # 原子问题拆解方法论
├── config/
│   ├── config.example.json         # 配置模板（可安全提交）
│   ├── config.json                 # 实际配置（含密钥，已被 .gitignore 忽略）
│   └── SEARCH_SYSTEM_PROMPT.md     # 搜索系统提示词
├── scripts/
│   ├── _common.py                  # 公共逻辑：配置加载、缓存、重试、来源解析
│   ├── search.py
│   ├── fetch.py
│   ├── map.py
│   └── groksearch.py
└── history/                        # 每次搜索的历史记录（已被 .gitignore 忽略）
    └── [year-month-day]-[short identifier]/
        ├── IdentifyBigProblem.md
        ├── AtomicProblem/
        ├── ToolOutput/
        └── FinalAnswer.md
```

## 工作流

1. **识别大问题** — 在 `history/<date>-<id>/IdentifyBigProblem.md` 中结构化原问题的边界、对象、时间范围、所需证据类型。
2. **拆解原子问题** — 按 `references/AtomicProblem.md` 将大问题拆为可独立检索的最小证据单元，每个写入 `AtomicProblem/xxxx.md`。
3. **并行检索** — 为每个原子问题编写检索计划后并行执行 `search.py` / `fetch.py` / `map.py`，工具输出统一通过 `--cache-dir` 写入当前历史目录的 `ToolOutput/`。
4. **整理证据** — 将候选来源、已抓取页面、可信度判断、未消解冲突回写到对应原子问题文件。
5. **汇总结论** — 在 `FinalAnswer.md` 中输出证据链，对每个关键结论标注适用范围、来源与置信度。

完整规则与示例见 [SKILL.md](SKILL.md)。

## 快速开始

```bash
# 安装依赖（项目不使用 uv，直接用当前 Python 环境）
python -m pip install -r requirements.txt

# 复制配置模板并填入密钥
cp config/config.example.json config/config.json

# 设置本次搜索的历史目录
HISTORY_DIR="history/$(date +%Y-%m-%d)-my-query"
mkdir -p "$HISTORY_DIR/AtomicProblem" "$HISTORY_DIR/ToolOutput"

# 搜索
python scripts/search.py "clear self-contained query" --extra-sources 4 --cache-dir "$HISTORY_DIR/ToolOutput"

# 抓取一手页面交叉验证
python scripts/fetch.py https://example.com/article --cache-dir "$HISTORY_DIR/ToolOutput"

# 映射文档站结构
python scripts/map.py https://docs.example.com --instructions "only API documentation" --max-depth 2 --limit 80 --cache-dir "$HISTORY_DIR/ToolOutput"
```

## 配置说明

`config/config.json` 字段：

| 字段 | 说明 | 必填 |
|---|---|---|
| `GUDA_BASE_URL` / `GUDA_API_KEY` | GuDa 站点，提供完整 GrokSearch 服务（含反检测爬虫等增强能力）。配置成功即视为完整配备 | 推荐优先 |
| `GROK_BASE_URL` / `GROK_API_KEY` | 自定义 xAI Grok 接入，作为无 GuDa 时的基础配备 | 二选一 |
| `GROK_MODEL` | 搜索所用模型，默认 `grok-4.20-beta` | 否 |
| `TAVILY_BASE_URL` / `TAVILY_API_KEY` | Tavily 搜索增强（选配） | 否 |
| `FIRECRAWL_BASE_URL` / `FIRECRAWL_API_KEY` | Firecrawl 抓取增强（选配） | 否 |

> ⚠️ `config/config.json` 含真实 API Key，已被 `.gitignore` 忽略。请勿提交，也不要将其内容粘贴到公开渠道。需要分享配置时使用 `config/config.example.json` 作为脱敏模板。

## 证据规则

- `search.py` 输出仅作候选线索，不直接视为事实。
- 重要结论优先用 `fetch.py` 抓取官方文档、论文、标准、机构公告等一手资料。
- 同一关键事实尽量用至少两个独立来源交叉验证；仅有一个可靠来源时须明示限制。
- 来源冲突时比较权威性、时效性、直接性；无法消解则标记为 unresolved。
- 最终回答须引用已验证来源，并说明适用范围与置信度。

## License

私有项目，未公开发布。