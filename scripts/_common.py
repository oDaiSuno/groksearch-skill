from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_random_exponential
from tenacity.wait import wait_base

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
DEFAULT_MODEL = "grok-4.20-beta"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.json"
CONFIG_PATH = Path(os.environ.get("GROKSEARCH_CONFIG") or DEFAULT_CONFIG_PATH).expanduser()

MD_LINK_PATTERN = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
URL_PATTERN = re.compile(r"https?://[^\s<>\"'`，。、；：！？》）】\)]+")
SOURCES_HEADING_PATTERN = re.compile(
    r"(?im)^"
    r"(?:#{1,6}\s*)?"
    r"(?:\*\*|__)?\s*"
    r"(sources?|references?|citations?|信源|参考资料|参考|引用|来源列表|来源)"
    r"\s*(?:\*\*|__)?"
    r"(?:\s*[（(][^)\n]*[)）])?"
    r"\s*[:：]?\s*$"
)
SOURCES_FUNCTION_PATTERN = re.compile(
    r"(?im)(^|\n)\s*(sources|source|citations|citation|references|reference|citation_card|source_cards|source_card)\s*\("
)


def env_first(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def load_config() -> dict[str, Any]:
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
    return {}


def save_config(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def config_first(*names: str) -> str:
    data = load_config()
    for name in names:
        for key in (name, name.lower()):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if value is not None and not isinstance(value, str):
                return str(value).strip()
    return ""


def env_or_config(*names: str) -> str:
    return env_first(*names) or config_first(*names)


def default_model(explicit: str = "") -> str:
    return explicit or env_or_config("GROK_MODEL", "model") or DEFAULT_MODEL


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def resolve_keys() -> tuple[str, str, str]:
    guda = env_or_config("GUDA_API_KEY")
    grok = env_or_config("GROK_API_KEY") or guda
    tavily = env_or_config("TAVILY_API_KEY") or guda
    firecrawl = env_or_config("FIRECRAWL_API_KEY") or guda
    return grok, tavily, firecrawl


def _configured_service_base(service_key_name: str, *base_names: str) -> str:
    env_base = env_first(*base_names)
    if env_base:
        return env_base.rstrip("/")
    if env_or_config(service_key_name):
        return config_first(*base_names).rstrip("/")
    return ""


def _normalize_grok_base(base: str) -> str:
    base = base.rstrip("/")
    if base == "https://api.x.ai":
        return f"{base}/v1"
    return base


def resolve_bases() -> tuple[str, str, str]:
    guda_key = env_or_config("GUDA_API_KEY")
    if guda_key:
        guda_base = (env_or_config("GUDA_BASE_URL") or "https://code.guda.studio").rstrip("/")
        grok_default = f"{guda_base}/grok/v1"
        tavily_default = f"{guda_base}/tavily"
        firecrawl_default = f"{guda_base}/firecrawl"
    else:
        grok_default = "https://api.x.ai/v1"
        tavily_default = "https://api.tavily.com"
        firecrawl_default = "https://api.firecrawl.dev/v2"

    grok_base = _configured_service_base("GROK_API_KEY", "GROK_BASE_URL", "GROK_API_URL") or grok_default
    tavily_base = _configured_service_base("TAVILY_API_KEY", "TAVILY_BASE_URL", "TAVILY_API_URL") or tavily_default
    firecrawl_base = _configured_service_base("FIRECRAWL_API_KEY", "FIRECRAWL_BASE_URL", "FIRECRAWL_API_URL") or firecrawl_default
    return _normalize_grok_base(grok_base), tavily_base.rstrip("/"), firecrawl_base.rstrip("/")


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.ConnectError, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS_CODES
    return False


class WaitWithRetryAfter(wait_base):
    def __init__(self, multiplier: float = 1.0, max_wait: int = 10):
        self._base = wait_random_exponential(multiplier=multiplier, max=max_wait)

    def __call__(self, retry_state):  # type: ignore[no-untyped-def]
        if retry_state.outcome and retry_state.outcome.failed:
            exc = retry_state.outcome.exception()
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                header = exc.response.headers.get("Retry-After", "").strip()
                if header.isdigit():
                    return float(header)
        return self._base(retry_state)


def time_context() -> str:
    try:
        local_now = datetime.now().astimezone()
    except Exception:
        local_now = datetime.now(timezone.utc)
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return (
        "[Current Time Context]\n"
        f"- Date: {local_now.strftime('%Y-%m-%d')} ({weekdays[local_now.weekday()]})\n"
        f"- Time: {local_now.strftime('%H:%M:%S')}\n"
        f"- Timezone: {local_now.tzname() or 'Local'}\n"
    )


def new_session_id() -> str:
    return uuid.uuid4().hex[:12]


def extract_unique_urls(text: str) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_PATTERN.finditer(text):
        url = match.group().rstrip(".,;:!?")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def merge_sources(*source_lists: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for sources in source_lists:
        for item in sources or []:
            url = (item or {}).get("url")
            if not isinstance(url, str) or not url.strip():
                continue
            url = url.strip()
            if url in seen:
                continue
            seen.add(url)
            merged.append(item)
    return merged


def split_answer_and_sources(text: str) -> tuple[str, list[dict[str, Any]]]:
    raw = (text or "").strip()
    if not raw:
        return "", []
    for splitter in (_split_function_call_sources, _split_heading_sources, _split_details_block_sources, _split_tail_link_block):
        result = splitter(raw)
        if result:
            return result
    return raw, []


def _split_function_call_sources(text: str) -> tuple[str, list[dict[str, Any]]] | None:
    matches = list(SOURCES_FUNCTION_PATTERN.finditer(text))
    if not matches:
        return None
    for match in reversed(matches):
        open_idx = match.end() - 1
        extracted = _extract_balanced_call_at_end(text, open_idx)
        if not extracted:
            continue
        _, args_text = extracted
        sources = _parse_sources_payload(args_text)
        if sources:
            return text[: match.start()].rstrip(), sources
    return None


def _extract_balanced_call_at_end(text: str, open_idx: int) -> tuple[int, str] | None:
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] != "(":
        return None
    depth, in_string, escape = 1, None, False
    for idx in range(open_idx + 1, len(text)):
        ch = text[idx]
        if in_string:
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == in_string:
                in_string = None
            continue
        if ch in ("'", '"'):
            in_string = ch
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                if text[idx + 1:].strip():
                    return None
                return idx, text[open_idx + 1: idx]
    return None


def _split_heading_sources(text: str) -> tuple[str, list[dict[str, Any]]] | None:
    matches = list(SOURCES_HEADING_PATTERN.finditer(text))
    if not matches:
        return None
    for match in reversed(matches):
        sources = _extract_sources_from_text(text[match.start():])
        if sources:
            return text[: match.start()].rstrip(), sources
    return None


def _split_details_block_sources(text: str) -> tuple[str, list[dict[str, Any]]] | None:
    lower = text.lower()
    close_idx = lower.rfind("</details>")
    if close_idx == -1 or text[close_idx + len("</details>"):].strip():
        return None
    open_idx = lower.rfind("<details", 0, close_idx)
    if open_idx == -1:
        return None
    sources = _extract_sources_from_text(text[open_idx: close_idx + len("</details>")])
    if len(sources) < 2:
        return None
    return text[:open_idx].rstrip(), sources


def _split_tail_link_block(text: str) -> tuple[str, list[dict[str, Any]]] | None:
    lines = text.splitlines()
    if not lines:
        return None
    idx = len(lines) - 1
    while idx >= 0 and not lines[idx].strip():
        idx -= 1
    if idx < 0:
        return None
    tail_end = idx
    link_count = 0
    while idx >= 0:
        line = lines[idx].strip()
        if not line:
            idx -= 1
            continue
        if not _is_link_only_line(line):
            break
        link_count += 1
        idx -= 1
    if link_count < 2:
        return None
    sources = _extract_sources_from_text("\n".join(lines[idx + 1: tail_end + 1]))
    if not sources:
        return None
    return "\n".join(lines[: idx + 1]).rstrip(), sources


def _is_link_only_line(line: str) -> bool:
    stripped = re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", line).strip()
    if not stripped:
        return False
    if stripped.startswith(("http://", "https://")):
        return True
    return bool(MD_LINK_PATTERN.search(stripped))


def _parse_sources_payload(payload: str) -> list[dict[str, Any]]:
    import ast

    payload = (payload or "").strip().rstrip(";")
    if not payload:
        return []
    data: Any = None
    try:
        data = json.loads(payload)
    except Exception:
        try:
            data = ast.literal_eval(payload)
        except Exception:
            pass
    if data is None:
        return _extract_sources_from_text(payload)
    if isinstance(data, dict):
        for key in ("sources", "citations", "references", "urls"):
            if key in data:
                return _normalize_sources(data[key])
        return _normalize_sources(data)
    return _normalize_sources(data)


def _normalize_sources(data: Any) -> list[dict[str, Any]]:
    items = list(data) if isinstance(data, (list, tuple)) else [data]
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            for url in extract_unique_urls(item):
                if url not in seen:
                    seen.add(url)
                    normalized.append({"url": url})
            continue
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            title, url = item[0], item[1]
            if isinstance(url, str) and url.startswith(("http://", "https://")) and url not in seen:
                seen.add(url)
                out: dict[str, Any] = {"url": url}
                if isinstance(title, str) and title.strip():
                    out["title"] = title.strip()
                normalized.append(out)
            continue
        if isinstance(item, dict):
            url = item.get("url") or item.get("href") or item.get("link")
            if not isinstance(url, str) or not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            out = {"url": url}
            title = item.get("title") or item.get("name") or item.get("label")
            if isinstance(title, str) and title.strip():
                out["title"] = title.strip()
            desc = item.get("description") or item.get("snippet") or item.get("content")
            if isinstance(desc, str) and desc.strip():
                out["description"] = desc.strip()
            provider = item.get("provider")
            if isinstance(provider, str) and provider.strip():
                out["provider"] = provider.strip()
            normalized.append(out)
    return normalized


def _extract_sources_from_text(text: str) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for title, url in MD_LINK_PATTERN.findall(text or ""):
        url = (url or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        title = (title or "").strip()
        sources.append({"title": title, "url": url} if title else {"url": url})
    for url in extract_unique_urls(text or ""):
        if url not in seen:
            seen.add(url)
            sources.append({"url": url})
    return sources


def extra_results_to_sources(
    tavily_results: list[dict[str, Any]] | None,
    firecrawl_results: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    if firecrawl_results:
        for result in firecrawl_results:
            url = (result.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            item: dict[str, Any] = {"url": url, "provider": "firecrawl"}
            if title := (result.get("title") or "").strip():
                item["title"] = title
            if desc := (result.get("description") or "").strip():
                item["description"] = desc
            sources.append(item)
    if tavily_results:
        for result in tavily_results:
            url = (result.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            item = {"url": url, "provider": "tavily"}
            if title := (result.get("title") or "").strip():
                item["title"] = title
            if content := (result.get("content") or "").strip():
                item["description"] = content
            sources.append(item)
    return sources


def format_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def truncate_preview(text: str, limit: int = 200) -> str:
    clean = (text or "").strip()
    if len(clean) <= limit:
        return clean
    head = clean[: limit // 2]
    tail = clean[-(limit // 2):]
    return f"{head}...[Truncated for Exceeding 200 characters]...{tail}"


def source_display_line(source: dict[str, Any], index: int) -> str:
    url = str(source.get("url") or "").strip()
    title = str(source.get("title") or "").strip()
    provider = str(source.get("provider") or "").strip()
    label = title or url or "Untitled source"
    suffix = f" ({provider})" if provider else ""
    if title and url:
        return f"{index}. {label}{suffix} - {url}"
    return f"{index}. {label}{suffix}"


def source_markdown_line(source: dict[str, Any], index: int) -> str:
    url = str(source.get("url") or "").strip()
    title = str(source.get("title") or "").strip()
    provider = str(source.get("provider") or "").strip()
    description = str(source.get("description") or "").strip()
    label = title or url or "Untitled source"
    if url:
        line = f"{index}. [{label}]({url})" if title else f"{index}. {url}"
    else:
        line = f"{index}. {label}"
    details: list[str] = []
    if provider:
        details.append(f"provider: {provider}")
    if description:
        details.append(description)
    if details:
        line += "\n   - " + "\n   - ".join(details)
    return line


def format_sources_markdown(sources: list[dict[str, Any]], *, heading: str = "Sources") -> str:
    if sources:
        body = "\n".join(source_markdown_line(source, idx) for idx, source in enumerate(sources, 1))
    else:
        body = "No sources found."
    return f"# {heading}\n\n{body}\n"


def source_preview_lines(sources: list[dict[str, Any]], limit: int = 20) -> list[str]:
    lines = [source_display_line(source, idx) for idx, source in enumerate(sources[:limit], 1)]
    if len(sources) > limit:
        lines.append("... ...")
    return lines


def source_preview_lines_from_markdown_file(path: str, limit: int = 20) -> list[str]:
    try:
        numbered = [
            line.strip()
            for line in Path(path).read_text(encoding="utf-8").splitlines()
            if re.match(r"^\d+\.\s+", line.strip())
        ]
    except Exception:
        return []
    lines = [re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 - \2", line) for line in numbered[:limit]]
    if len(numbered) > limit:
        lines.append("... ...")
    return lines


def result_sources_from_urls(urls: list[str]) -> list[dict[str, Any]]:
    return [{"url": url} for url in urls if isinstance(url, str) and url.strip()]


def front_matter(title: str, metadata: dict[str, Any]) -> str:
    rows = [f"# {title}", ""]
    for key, value in metadata.items():
        if value is None or value == "":
            continue
        rows.append(f"- {key}: {value}")
    rows.append("")
    rows.append("---")
    rows.append("")
    return "\n".join(rows)


class FileCache:
    def __init__(self, base_dir: str | Path | None = None):
        self.base_dir = Path(base_dir or env_first("GROKSEARCH_CACHE_DIR") or Path.cwd() / ".groksearch-skill" / "cache").expanduser()

    @staticmethod
    def _hash(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    @staticmethod
    def _date_dir(ts: float) -> str:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

    def _write_json(self, path: Path, data: Any) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return str(path)

    def _write_markdown(self, path: Path, content: str) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content.rstrip() + "\n", encoding="utf-8")
        return str(path)

    def store_search_markdown(self, query: str, answer: str, sources: list[dict[str, Any]], session_id: str) -> dict[str, str]:
        now = time.time()
        h = self._hash(query)
        result_dir = self.base_dir / self._date_dir(now) / "web_search" / f"{h}-{session_id}"
        metadata = {"Query": query, "Session ID": session_id, "Created At": format_timestamp(now)}
        answer_file = self._write_markdown(result_dir / "answer.md", front_matter("Search Answer", metadata) + answer)
        source_file = self._write_markdown(result_dir / "source.md", front_matter("Search Sources", metadata) + format_sources_markdown(sources, heading="Sources"))
        return {"answer_file": answer_file, "source_file": source_file}

    def store_sources_markdown(self, session_id: str, sources: list[dict[str, Any]]) -> str:
        now = time.time()
        result_dir = self.base_dir / self._date_dir(now) / "sources" / session_id
        metadata = {"Session ID": session_id, "Created At": format_timestamp(now)}
        return self._write_markdown(result_dir / "source.md", front_matter("Cached Sources", metadata) + format_sources_markdown(sources, heading="Sources"))

    def store_fetch_markdown(self, url: str, content: str) -> dict[str, str]:
        now = time.time()
        h = self._hash(url)
        result_dir = self.base_dir / self._date_dir(now) / "web_fetch" / h
        sources = [{"url": url}]
        metadata = {"URL": url, "Created At": format_timestamp(now)}
        answer_file = self._write_markdown(result_dir / "answer.md", front_matter("Fetched Markdown", metadata) + content)
        source_file = self._write_markdown(result_dir / "source.md", front_matter("Fetch Source", metadata) + format_sources_markdown(sources, heading="Sources"))
        return {"answer_file": answer_file, "source_file": source_file}

    def store_map_markdown(self, url: str, result: dict[str, Any]) -> dict[str, str]:
        now = time.time()
        h = self._hash(url)
        result_dir = self.base_dir / self._date_dir(now) / "web_map" / h
        urls = [item for item in result.get("results", []) if isinstance(item, str) and item.strip()]
        sources = result_sources_from_urls(urls)
        metadata = {
            "Root URL": url,
            "Base URL": result.get("base_url", ""),
            "Response Time": result.get("response_time", 0),
            "Results Count": len(urls),
            "Created At": format_timestamp(now),
        }
        results_body = "\n".join(f"{idx}. {item}" for idx, item in enumerate(urls, 1)) or "No URLs found."
        answer_file = self._write_markdown(result_dir / "answer.md", front_matter("Website Map", metadata) + "## Results\n\n" + results_body)
        source_file = self._write_markdown(result_dir / "source.md", front_matter("Map Sources", metadata) + format_sources_markdown(sources, heading="Sources"))
        return {"answer_file": answer_file, "source_file": source_file}

    def find_source_file(self, session_id: str) -> str:
        if not self.base_dir.exists():
            return ""
        candidates = sorted(self.base_dir.glob(f"*/web_search/*-{session_id}/source.md"), reverse=True)
        candidates.extend(sorted(self.base_dir.glob(f"*/sources/{session_id}/source.md"), reverse=True))
        for path in candidates:
            if path.exists():
                return str(path)
        return ""

    def get_sources(self, session_id: str) -> list[dict[str, Any]]:
        filename = f"{session_id}.json"
        if not self.base_dir.exists():
            return []
        metadata_candidates = sorted(self.base_dir.glob(f"*/web_search/*-{session_id}/metadata.json"), reverse=True)
        for path in metadata_candidates:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("sources"), list):
                    return data["sources"]
            except Exception:
                continue
        candidates = sorted(self.base_dir.glob(f"*/sources/{filename}"), reverse=True)
        for path in candidates:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("sources"), list):
                    return data["sources"]
                if isinstance(data, list):
                    return data
            except Exception:
                continue
        return []


class GrokClient:
    def __init__(self, grok_api_key: str, tavily_api_key: str = "", firecrawl_api_key: str = ""):
        self.grok_api_key = grok_api_key
        self.tavily_api_key = tavily_api_key
        self.firecrawl_api_key = firecrawl_api_key
        self.grok_base, self.tavily_base, self.firecrawl_base = resolve_bases()
        timeout = httpx.Timeout(connect=6.0, read=120.0, write=10.0, pool=None)
        self.http = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self.retry_max_attempts = int(os.environ.get("GROK_RETRY_MAX_ATTEMPTS", "3"))

    async def close(self) -> None:
        await self.http.aclose()

    async def _stream_chat(self, payload: dict[str, Any], headers: dict[str, str]) -> str:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.retry_max_attempts + 1),
            wait=WaitWithRetryAfter(),
            retry=retry_if_exception(is_retryable),
            reraise=True,
        ):
            with attempt:
                async with self.http.stream(
                    "POST",
                    f"{self.grok_base}/chat/completions",
                    headers=headers,
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    return await self._parse_sse(response)
        return ""

    @staticmethod
    async def _parse_sse(response: httpx.Response) -> str:
        content = ""
        buffer: list[str] = []
        async for raw_line in response.aiter_lines():
            line = raw_line.strip()
            if not line:
                continue
            buffer.append(line)
            if not line.startswith("data:"):
                continue
            payload = line[5:].lstrip()
            if payload == "[DONE]":
                continue
            try:
                data = json.loads(payload)
                choices = data.get("choices", [])
                if choices:
                    delta = choices[0].get("delta", {})
                    if "content" in delta:
                        content += delta["content"]
            except (json.JSONDecodeError, IndexError, TypeError):
                continue
        if not content and buffer:
            try:
                data = json.loads("".join(line[5:].lstrip() if line.startswith("data:") else line for line in buffer))
                if data.get("choices"):
                    content = data["choices"][0].get("message", {}).get("content", "")
            except Exception:
                pass
        return content

    async def web_search(
        self,
        query: str,
        *,
        system_prompt: str,
        platform: str = "",
        model: str = "",
        extra_sources: int = 0,
    ) -> dict[str, Any]:
        effective_model = default_model(model)
        platform_prompt = (
            f"\n\nYou should search the web for the information you need, and focus on these platform: {platform}\n"
            if platform else ""
        )
        user_content = time_context() + "\n" + query + platform_prompt
        headers = {"Authorization": f"Bearer {self.grok_api_key}", "Content-Type": "application/json"}
        payload = {
            "model": effective_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "stream": True,
        }

        has_tavily = bool(self.tavily_api_key)
        has_firecrawl = bool(self.firecrawl_api_key)
        firecrawl_count = tavily_count = 0
        if extra_sources > 0:
            if has_firecrawl:
                firecrawl_count = extra_sources
            elif has_tavily:
                tavily_count = extra_sources

        async def safe_grok() -> str:
            try:
                return await self._stream_chat(payload, headers)
            except Exception:
                return ""

        async def safe_tavily() -> list[dict[str, Any]] | None:
            if not tavily_count:
                return None
            try:
                return await self._tavily_search(query, tavily_count)
            except Exception:
                return None

        async def safe_firecrawl() -> list[dict[str, Any]] | None:
            if not firecrawl_count:
                return None
            try:
                return await self._firecrawl_search(query, firecrawl_count)
            except Exception:
                return None

        coros = [safe_grok()]
        if tavily_count > 0:
            coros.append(safe_tavily())
        if firecrawl_count > 0:
            coros.append(safe_firecrawl())
        gathered = await asyncio.gather(*coros)

        grok_result = gathered[0] or ""
        tavily_results = None
        firecrawl_results = None
        idx = 1
        if tavily_count > 0:
            tavily_results = gathered[idx]
            idx += 1
        if firecrawl_count > 0:
            firecrawl_results = gathered[idx]

        answer, grok_sources = split_answer_and_sources(str(grok_result))
        extra = extra_results_to_sources(tavily_results, firecrawl_results)
        all_sources = merge_sources(grok_sources, extra)
        session_id = new_session_id()
        return {"session_id": session_id, "content": answer, "sources_count": len(all_sources), "sources": all_sources}

    async def _tavily_search(self, query: str, max_results: int = 6) -> list[dict[str, Any]] | None:
        endpoint = f"{self.tavily_base}/search"
        headers = {"Authorization": f"Bearer {self.tavily_api_key}", "Content-Type": "application/json"}
        body = {"query": query, "max_results": max_results, "search_depth": "advanced", "include_raw_content": False, "include_answer": False}
        async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
            response = await client.post(endpoint, headers=headers, json=body)
            response.raise_for_status()
            results = response.json().get("results", [])
            return [
                {"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("content", "")}
                for r in results
            ] if results else None

    async def _firecrawl_search(self, query: str, limit: int = 14) -> list[dict[str, Any]] | None:
        endpoint = f"{self.firecrawl_base}/search"
        headers = {"Authorization": f"Bearer {self.firecrawl_api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
            response = await client.post(endpoint, headers=headers, json={"query": query, "limit": limit})
            response.raise_for_status()
            data = response.json().get("data", {})
            results = data.get("web", []) if isinstance(data, dict) else data
            return [
                {"title": r.get("title", ""), "url": r.get("url", ""), "description": r.get("description", "")}
                for r in results
            ] if results else None

    async def _tavily_extract(self, url: str) -> str | None:
        endpoint = f"{self.tavily_base}/extract"
        headers = {"Authorization": f"Bearer {self.tavily_api_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                response = await client.post(endpoint, headers=headers, json={"urls": [url], "format": "markdown"})
                response.raise_for_status()
                data = response.json()
                if data.get("results"):
                    content = data["results"][0].get("raw_content", "")
                    return content if content and content.strip() else None
        except Exception:
            return None
        return None

    async def _firecrawl_scrape(self, url: str) -> str | None:
        endpoint = f"{self.firecrawl_base}/scrape"
        headers = {"Authorization": f"Bearer {self.firecrawl_api_key}", "Content-Type": "application/json"}
        for attempt in range(self.retry_max_attempts):
            try:
                body = {"url": url, "formats": ["markdown"], "timeout": 60000, "waitFor": (attempt + 1) * 1500}
                async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
                    response = await client.post(endpoint, headers=headers, json=body)
                    response.raise_for_status()
                    markdown = response.json().get("data", {}).get("markdown", "")
                    if markdown and markdown.strip():
                        return markdown
            except Exception:
                continue
        return None

    async def web_fetch(self, url: str) -> str:
        if self.tavily_api_key:
            result = await self._tavily_extract(url)
            if result:
                return result
        if self.firecrawl_api_key:
            result = await self._firecrawl_scrape(url)
            if result:
                return result
        if not self.tavily_api_key and not self.firecrawl_api_key:
            raise ValueError("TAVILY_API_KEY and FIRECRAWL_API_KEY are both unset")
        return "Extraction failed: all configured extraction services returned no content"

    async def web_map(self, url: str, *, instructions: str = "", limit: int = 50, max_breadth: int = 20, max_depth: int = 1, timeout: int = 150) -> dict[str, Any]:
        if not self.tavily_api_key:
            raise ValueError("TAVILY_API_KEY is unset")
        endpoint = f"{self.tavily_base}/map"
        headers = {"Authorization": f"Bearer {self.tavily_api_key}", "Content-Type": "application/json"}
        body: dict[str, Any] = {"url": url, "max_depth": max_depth, "max_breadth": max_breadth, "limit": limit, "timeout": timeout}
        if instructions:
            body["instructions"] = instructions
        async with httpx.AsyncClient(timeout=float(timeout + 10), follow_redirects=True) as client:
            response = await client.post(endpoint, headers=headers, json=body)
            response.raise_for_status()
            data = response.json()
            return {"base_url": data.get("base_url", ""), "results": data.get("results", []), "response_time": data.get("response_time", 0)}


async def inspect_config(cache_dir: str = "", check: bool = False) -> dict[str, Any]:
    grok_key, tavily_key, firecrawl_key = resolve_keys()
    grok_base, tavily_base, firecrawl_base = resolve_bases()
    result: dict[str, Any] = {
        "config_path": str(CONFIG_PATH),
        "model": default_model(),
        "grok_base": grok_base,
        "tavily_base": tavily_base,
        "firecrawl_base": firecrawl_base,
        "keys": {
            "grok": mask_secret(grok_key),
            "tavily": mask_secret(tavily_key),
            "firecrawl": mask_secret(firecrawl_key),
            "guda": mask_secret(env_or_config("GUDA_API_KEY")),
        },
        "cache_dir": str(FileCache(cache_dir).base_dir),
    }
    if check:
        if not grok_key:
            result["check"] = {"ok": False, "error": "GROK_API_KEY is unset"}
        else:
            started = time.time()
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                    response = await client.get(f"{grok_base}/models", headers={"Authorization": f"Bearer {grok_key}"})
                    response.raise_for_status()
                    data = response.json()
                    result["check"] = {
                        "ok": True,
                        "elapsed_ms": round((time.time() - started) * 1000, 2),
                        "models": [m.get("id", m) for m in data.get("data", [])] if isinstance(data, dict) else data,
                    }
            except Exception as exc:
                result["check"] = {"ok": False, "error": str(exc)}
    return result


def switch_default_model(model: str) -> dict[str, Any]:
    config = load_config()
    config["GROK_MODEL"] = model
    save_config(config)
    return {"config_path": str(CONFIG_PATH), "model": model}


def add_cache_arg(parser) -> None:  # type: ignore[no-untyped-def]
    parser.add_argument("--cache-dir", default="", help="Cache directory. Defaults to $GROKSEARCH_CACHE_DIR or ./.groksearch-skill/cache.")


def emit_result(data: Any) -> None:
    if isinstance(data, dict) and data.get("error"):
        print(f"Error: {data['error']}")
        return

    if isinstance(data, dict) and (data.get("answer_file") or data.get("source_file")):
        answer_file = str(data.get("answer_file") or "").strip()
        source_file = str(data.get("source_file") or "").strip()
        answer_preview = str(data.get("answer_preview") or "").strip()
        source_lines = data.get("source_preview_lines") or []

        if answer_file:
            print(f"Detailed answers are in {answer_file}:")
            if answer_preview:
                print(truncate_preview(answer_preview))
        if source_file:
            if answer_file:
                print("\n----")
            print(f"Detailed sources are in {source_file}:")
            if isinstance(source_lines, list) and source_lines:
                print("\n".join(str(line) for line in source_lines))
            else:
                print("No sources found.")
        return

    print(json.dumps(data, ensure_ascii=False))


def exit_code_for_result(result: Any) -> int:
    return 0 if not (isinstance(result, dict) and result.get("error")) else 2
