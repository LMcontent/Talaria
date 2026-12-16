from talaria.providers.base import ToolSpec

from pathlib import Path
from urllib.parse import urlparse


def local_page_screenshot(url: str, output_path: str = 'page_screenshot.png', wait_ms: int = 500) -> str:
    """Save a screenshot of a localhost page into workspace/."""
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
        return 'ERROR: only localhost URLs are allowed.'
    root = Path('.').resolve()
    workspace = (root / 'workspace').resolve()
    output = (workspace / output_path).resolve()
    try:
        output.relative_to(workspace)
    except ValueError:
        return 'ERROR: output_path must stay inside workspace/.'
    if output.suffix.lower() != '.png':
        return 'ERROR: output_path must end in .png.'
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return 'ERROR: Playwright is unavailable. Install Playwright and Chromium first.'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
            page.goto(url, wait_until='networkidle', timeout=15000)
            page.wait_for_timeout(max(0, min(int(wait_ms), 5000)))
            page.screenshot(path=str(output), full_page=True)
            title = page.title()
            browser.close()
        return f'SCREENSHOT: OK\nTitle: {title}\nSaved: workspace/{output.relative_to(workspace).as_posix()}'
    except Exception as exc:
        return f'ERROR: screenshot failed: {exc}'


TOOLS = [
    ToolSpec(
        name='local_page_screenshot',
        description='Captures a PNG screenshot of a localhost page into workspace for visual UI checks.',
        input_schema={
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Only a localhost URL, for example http://127.0.0.1:8765/.'},
                'output_path': {'type': 'string', 'description': 'PNG path relative to workspace/. Default page_screenshot.png.'},
                'wait_ms': {'type': 'integer', 'description': 'Extra render wait from 0 to 5000 ms. Default 500.'}
            },
            'required': ['url']
        },
        handler=local_page_screenshot,
    )
]
