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

from _common import FileCache, GrokClient, add_cache_arg, emit_result, exit_code_for_result, result_sources_from_urls, resolve_keys, source_preview_lines


async def command_map(args: argparse.Namespace) -> dict[str, Any]:
    _, tavily_key, _ = resolve_keys()
    if not tavily_key:
        return {"error": "TAVILY_API_KEY is unset. Set GUDA_API_KEY or TAVILY_API_KEY."}
    cache = FileCache(getattr(args, "cache_dir", ""))
    client = GrokClient("", tavily_key, "")
    try:
        result = await client.web_map(
            args.url,
            instructions=args.instructions,
            limit=args.limit,
            max_breadth=args.max_breadth,
            max_depth=args.max_depth,
            timeout=args.timeout,
        )
    finally:
        await client.close()
    files = cache.store_map_markdown(args.url, result)
    urls = [item for item in result.get("results", []) if isinstance(item, str) and item.strip()]
    answer_preview = "\n".join(f"{idx}. {url}" for idx, url in enumerate(urls, 1)) or "No URLs found."
    return {
        "answer_file": files["answer_file"],
        "source_file": files["source_file"],
        "answer_preview": answer_preview,
        "source_preview_lines": source_preview_lines(result_sources_from_urls(urls)),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Map a website structure through Tavily Map.")
    parser.add_argument("url", help="Root URL to map.")
    parser.add_argument("--instructions", default="", help="Natural-language crawl filter.")
    parser.add_argument("--limit", type=int, default=50, help="Total links to process, 1-500.")
    parser.add_argument("--max-breadth", type=int, default=20, help="Maximum links to follow per page, 1-500.")
    parser.add_argument("--max-depth", type=int, default=1, help="Maximum traversal depth, 1-5.")
    parser.add_argument("--timeout", type=int, default=150, help="Maximum seconds, 10-150.")
    add_cache_arg(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(command_map(args))
        emit_result(result)
        return exit_code_for_result(result)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        emit_result({"error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
