"""Lightweight bilingual tool selection. No embeddings or extra model calls."""
import re

GROUPS = {
    'pdf': 'pdf_', 'excel|xlsx|таблиц': 'xlsx_ csv_', 'csv': 'csv_',
    'картин|изображ|ocr|image': 'image_', 'время|времени|time': 'current_time',
    'римск|roman': 'to_roman', 'git|коммит': 'git_', 'python|питон': 'run_python',
    'интернет|сайт|браузер|https?://|web': 'web_ browser_',
    'research|исследован': 'research_', 'ошибк|error|errbook': 'errbook_',
    'памят|запомни|вспомни': 'remember recall', 'документ|document': 'read_document write_document',
    'расписан|напомни|schedule': 'task_ cron_',
}


def route(text, tools, limit):
    if not limit or len(tools) <= limit:
        return tools
    text = text.casefold()
    words = set(re.findall(r'\w+', text))
    prefixes = tuple(p for pattern, group in GROUPS.items() if re.search(pattern, text)
                     for p in group.split())
    explicit = [t for t in tools if t.name.casefold() in words]
    matched = [t for t in tools if t.name.startswith(prefixes) and t not in explicit]
    if not explicit and not matched:
        return tools
    core = [t for t in tools if t.name in ('list_files', 'read_document', 'errbook_lookup')
            and t not in explicit and t not in matched]
    return (explicit + matched + core)[:max(limit, len(explicit))]
