from talaria.providers.base import ToolSpec

import os
import re
from pathlib import Path


def workspace_search(query: str, extensions: str = "", max_results: int = 100, case_sensitive: bool = False) -> str:
    """Search text or a regular expression in local workspace files."""
    limit = max(1, min(int(max_results), 500))
    try:
        pattern = re.compile(query, 0 if case_sensitive else re.IGNORECASE)
    except re.error as exc:
        return f"ERROR: invalid regular expression: {exc}"

    allowed = {item.strip().lower().lstrip(".") for item in extensions.split(",") if item.strip()}
    ignored_dirs = {".git", "__pycache__", ".venv", "node_modules", ".checkpoints", ".sandbox"}
    matches = []

    for root, dirs, files in os.walk("."):
        dirs[:] = [name for name in dirs if name not in ignored_dirs]
        for filename in files:
            path = Path(root) / filename
            if allowed and path.suffix.lower().lstrip(".") not in allowed:
                continue
            try:
                if path.stat().st_size > 5_000_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line_number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    excerpt = line.strip()
                    if len(excerpt) > 240:
                        excerpt = excerpt[:237] + "..."
                    matches.append(f"{path.as_posix()}:{line_number}: {excerpt}")
                    if len(matches) >= limit:
                        return "\n".join(matches) + f"\n\nStopped at max_results={limit}."

    return "\n".join(matches) if matches else "No matches found."


TOOLS = [
    ToolSpec(
        name="workspace_search",
        description="Search text or a regular expression in local workspace files; returns paths, line numbers, and excerpts.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Text or Python regular expression to find."},
                "extensions": {"type": "string", "description": "Optional comma-separated extensions, for example py,md,txt. Empty searches text files of any extension."},
                "max_results": {"type": "integer", "description": "Maximum returned matches from 1 to 500. Default 100."},
                "case_sensitive": {"type": "boolean", "description": "Use true for case-sensitive matching; false by default."}
            },
            "required": ["query"]
        },
        handler=workspace_search,
    ),
]
