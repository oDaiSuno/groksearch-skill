#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "httpx>=0.28.0",
#   "tenacity>=8.0.0",
# ]
# ///
from __future__ import annotations

import argparse
import asyncio
from typing import Any

from _common import FileCache, GrokClient, add_cache_arg, emit_result, exit_code_for_result, resolve_keys


async def command_fetch(args: argparse.Namespace) -> dict[str, Any]:
    _, tavily_key, firecrawl_key = resolve_keys()
    if not tavily_key and not firecrawl_key:
        return {"error": "TAVILY_API_KEY and FIRECRAWL_API_KEY are both unset. Set GUDA_API_KEY, TAVILY_API_KEY, or FIRECRAWL_API_KEY."}
    cache = FileCache(getattr(args, "cache_dir", ""))
    client = GrokClient("", tavily_key, firecrawl_key)
    try:
        content = await client.web_fetch(args.url)
    finally:
        await client.close()
    files = cache.store_fetch_markdown(args.url, content)
    return {
        "answer_file": files["answer_file"],
        "source_file": files["source_file"],
        "answer_preview": content,
        "source_preview_lines": [f"1. {args.url}"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch a URL and return Markdown content.")
    parser.add_argument("url", help="HTTP/HTTPS URL to extract.")
    add_cache_arg(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(command_fetch(args))
        emit_result(result)
        return exit_code_for_result(result)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        emit_result({"error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
