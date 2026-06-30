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

from _common import add_cache_arg, emit_result, exit_code_for_result, inspect_config, switch_default_model
from fetch import command_fetch
from map import command_map
from search import command_search, command_sources


async def command_config(args: argparse.Namespace) -> dict[str, Any]:
    return await inspect_config(getattr(args, "cache_dir", ""), check=getattr(args, "check", False))


async def command_switch_model(args: argparse.Namespace) -> dict[str, Any]:
    model = getattr(args, "model", "")
    if not model:
        return {"error": "model is required"}
    return switch_default_model(model)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Backward-compatible dispatcher. Prefer scripts/search.py, scripts/fetch.py, and scripts/map.py."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    search = subparsers.add_parser("search", help="Perform a Grok web search and cache sources.")
    search.add_argument("query", nargs="+", help="Clear self-contained search query.")
    search.add_argument("--platform", default="", help="Target platform focus, e.g. GitHub, Reddit, Twitter.")
    search.add_argument("--model", default="", help="Optional model ID for this request.")
    search.add_argument("--extra-sources", type=int, default=0, help="Additional source results from Firecrawl or Tavily.")
    add_cache_arg(search)
    search.set_defaults(func=command_search)

    sources = subparsers.add_parser("sources", help="Retrieve cached sources by session_id.")
    sources.add_argument("session_id", help="Session ID returned by search.")
    add_cache_arg(sources)
    sources.set_defaults(func=command_sources)

    fetch = subparsers.add_parser("fetch", help="Fetch a URL and return Markdown content.")
    fetch.add_argument("url", help="HTTP/HTTPS URL to extract.")
    add_cache_arg(fetch)
    fetch.set_defaults(func=command_fetch)

    web_map = subparsers.add_parser("map", help="Map a website structure through Tavily Map.")
    web_map.add_argument("url", help="Root URL to map.")
    web_map.add_argument("--instructions", default="", help="Natural-language crawl filter.")
    web_map.add_argument("--limit", type=int, default=50, help="Total links to process, 1-500.")
    web_map.add_argument("--max-breadth", type=int, default=20, help="Maximum links to follow per page, 1-500.")
    web_map.add_argument("--max-depth", type=int, default=1, help="Maximum traversal depth, 1-5.")
    web_map.add_argument("--timeout", type=int, default=150, help="Maximum seconds, 10-150.")
    add_cache_arg(web_map)
    web_map.set_defaults(func=command_map)

    config = subparsers.add_parser("config", help="Inspect configuration and optionally test Grok connectivity.")
    config.add_argument("--check", action="store_true", help="Call /models to test Grok connectivity.")
    add_cache_arg(config)
    config.set_defaults(func=command_config)

    switch = subparsers.add_parser("switch-model", help="Persist a default Grok model in the skill config.")
    switch.add_argument("model", help="Model ID, e.g. grok-4-fast.")
    switch.set_defaults(func=command_switch_model)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result: Any = asyncio.run(args.func(args))
        emit_result(result)
        return exit_code_for_result(result)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        emit_result({"error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
