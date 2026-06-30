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
from pathlib import Path
from typing import Any

from _common import (
    FileCache,
    GrokClient,
    add_cache_arg,
    emit_result,
    exit_code_for_result,
    resolve_keys,
    source_preview_lines,
    source_preview_lines_from_markdown_file,
)

PROMPT_PATH = Path(__file__).resolve().parents[1] / "config" / "SEARCH_SYSTEM_PROMPT.md"
FALLBACK_SEARCH_SYSTEM_PROMPT = """# Core Instruction

Think carefully, search broadly, verify claims with traceable sources, and answer directly in polished Markdown.
"""


def load_search_system_prompt() -> str:
    try:
        if PROMPT_PATH.exists():
            text = PROMPT_PATH.read_text(encoding="utf-8").strip()
            if text:
                return text
    except Exception:
        pass
    return FALLBACK_SEARCH_SYSTEM_PROMPT


async def command_search(args: argparse.Namespace) -> dict[str, Any]:
    query = " ".join(getattr(args, "query", []) or []).strip()
    if not query:
        return {"error": "query is required"}
    grok_key, tavily_key, firecrawl_key = resolve_keys()
    if not grok_key:
        return {"error": "GROK_API_KEY is unset. Set GUDA_API_KEY or GROK_API_KEY."}
    cache = FileCache(getattr(args, "cache_dir", ""))
    client = GrokClient(grok_key, tavily_key, firecrawl_key)
    try:
        result = await client.web_search(
            query,
            system_prompt=load_search_system_prompt(),
            platform=getattr(args, "platform", ""),
            model=getattr(args, "model", ""),
            extra_sources=getattr(args, "extra_sources", 0),
        )
    finally:
        await client.close()
    files = cache.store_search_markdown(query, result["content"], result["sources"], result["session_id"])
    return {
        "session_id": result["session_id"],
        "sources_count": result["sources_count"],
        "answer_file": files["answer_file"],
        "source_file": files["source_file"],
        "answer_preview": result["content"],
        "source_preview_lines": source_preview_lines(result["sources"]),
    }


async def command_sources(args: argparse.Namespace) -> dict[str, Any]:
    session_id = getattr(args, "session_id", "") or getattr(args, "sources", "")
    cache = FileCache(getattr(args, "cache_dir", ""))
    source_file = cache.find_source_file(session_id)
    if source_file:
        return {
            "session_id": session_id,
            "source_file": source_file,
            "source_preview_lines": source_preview_lines_from_markdown_file(source_file),
        }

    sources = cache.get_sources(session_id)
    if not sources:
        return {"error": f"No cached sources found for session_id: {session_id}"}
    source_file = cache.store_sources_markdown(session_id, sources)
    return {
        "session_id": session_id,
        "sources_count": len(sources),
        "source_file": source_file,
        "source_preview_lines": source_preview_lines(sources),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Perform a Grok web search and cache sources.")
    parser.add_argument("query", nargs="*", help="Clear self-contained search query.")
    parser.add_argument("--platform", default="", help="Target platform focus, e.g. GitHub, Reddit, Twitter.")
    parser.add_argument("--model", default="", help="Optional model ID for this request.")
    parser.add_argument("--extra-sources", type=int, default=0, help="Additional source results from Firecrawl or Tavily.")
    parser.add_argument("--sources", metavar="SESSION_ID", help="Retrieve cached sources instead of running a search.")
    add_cache_arg(parser)
    return parser


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.sources and args.query:
        parser.error("query cannot be combined with --sources")
    if not args.sources and not args.query:
        parser.error("query is required unless --sources is used")


def select_command(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    if args.sources:
        return command_sources(args)
    return command_search(args)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_args(parser, args)
    try:
        result = asyncio.run(select_command(args))
        emit_result(result)
        return exit_code_for_result(result)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        emit_result({"error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
