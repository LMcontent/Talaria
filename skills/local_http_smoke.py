from talaria.providers.base import ToolSpec

import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def local_http_smoke(path: str, routes: str = '/', timeout_seconds: int = 15) -> str:
    """Start a workspace Python HTTP app, request routes, then stop it."""
    root = Path('.').resolve()
    workspace = (root / 'workspace').resolve()
    requested = Path(path)
    target = (workspace / requested).resolve()
    try:
        target.relative_to(workspace)
    except ValueError:
        return 'ERROR: path must stay inside workspace/.'
    if not target.is_file() or target.suffix != '.py':
        return 'ERROR: path must name an existing Python file inside workspace/.'

    timeout = max(3, min(int(timeout_seconds), 60))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    source = target.read_text(encoding='utf-8')
    source = source.replace("DB, PORT = \"talaria_workbench.sqlite3\", 8765", f"DB, PORT = \"talaria_workbench.sqlite3\", {port}")

    temp_path = None
    process = None
    report = [f'Smoke test: {target.relative_to(workspace)}', f'Port: {port}']
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.py', prefix='talaria_smoke_', dir=workspace, delete=False) as temp:
            temp.write(source)
            temp_path = Path(temp.name)
        process = subprocess.Popen([sys.executable, str(temp_path)], cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=1).read()
                break
            except Exception:
                time.sleep(0.2)
        else:
            return '\n'.join(report + ['SERVER: FAIL (did not start in time)'])
        report.append('SERVER: OK')
        checked = [item.strip() for item in routes.split(',') if item.strip()] or ['/']
        for route in checked:
            route = route if route.startswith('/') else '/' + route
            try:
                response = urllib.request.urlopen(f'http://127.0.0.1:{port}{route}', timeout=3)
                report.append(f'GET {route}: {response.status} OK')
            except Exception as exc:
                report.append(f'GET {route}: FAIL ({exc})')
        return '\n'.join(report)
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=3)
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


TOOLS = [
    ToolSpec(
        name='local_http_smoke',
        description='Starts a local workspace Python HTTP app on a free port, checks GET routes, and stops it.',
        input_schema={
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': 'Python HTTP app relative to workspace/.'},
                'routes': {'type': 'string', 'description': 'Comma-separated GET routes to check. Default /.'},
                'timeout_seconds': {'type': 'integer', 'description': 'Startup timeout in seconds, 3-60. Default 15.'}
            },
            'required': ['path']
        },
        handler=local_http_smoke,
    )
]
