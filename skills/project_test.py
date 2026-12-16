from talaria.providers.base import ToolSpec

import subprocess
import sys
from pathlib import Path


def project_test(path: str, run_unittest: bool = True, timeout_seconds: int = 30) -> str:
    """Compile one workspace Python file and optionally run unittest discovery."""
    root = Path('.').resolve()
    requested = Path(path)
    candidates = [(root / requested).resolve()]
    # Talaria can load skills from its installation root while user files live in ./workspace.
    if not str(requested).replace('\\', '/').startswith('workspace/'):
        candidates.append((root / 'workspace' / requested).resolve())

    target = next((item for item in candidates if item.is_file()), None)
    if target is None:
        return 'ERROR: path must name an existing .py file in the Talaria root or workspace/.'
    try:
        target.relative_to(root)
    except ValueError:
        return 'ERROR: path must stay inside the Talaria workspace.'
    if target.suffix.lower() != '.py':
        return 'ERROR: only .py files can be tested.'

    timeout = max(1, min(int(timeout_seconds), 120))
    workdir = target.parent
    report = [f'Project test: {target.relative_to(root)}']
    try:
        compile_result = subprocess.run(
            [sys.executable, '-m', 'py_compile', str(target)], cwd=workdir,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return '\n'.join(report + [f'COMPILE: TIMEOUT after {timeout}s'])
    if compile_result.returncode != 0:
        return '\n'.join(report + ['COMPILE: FAIL', (compile_result.stderr or compile_result.stdout).strip()])
    report.append('COMPILE: OK')

    if not run_unittest:
        return '\n'.join(report + ['UNITTEST: SKIPPED'])
    tests_dir = workdir / 'tests'
    if not tests_dir.is_dir():
        return '\n'.join(report + ['UNITTEST: SKIPPED (no tests/ directory)'])
    try:
        test_result = subprocess.run(
            [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=workdir,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return '\n'.join(report + [f'UNITTEST: TIMEOUT after {timeout}s'])
    if test_result.returncode == 0:
        report.append('UNITTEST: OK')
    else:
        report.extend(['UNITTEST: FAIL', (test_result.stdout + '\n' + test_result.stderr).strip()])
    return '\n'.join(report)


TOOLS = [
    ToolSpec(
        name='project_test',
        description='Compiles a local Python file and optionally runs unittest discovery from workspace tests/.',
        input_schema={
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': 'Python path relative to the user workspace; workspace/ prefix is optional.'},
                'run_unittest': {'type': 'boolean', 'description': 'Run unittest discovery if tests/ exists. Default true.'},
                'timeout_seconds': {'type': 'integer', 'description': 'Timeout per check, 1-120 seconds. Default 30.'}
            },
            'required': ['path']
        },
        handler=project_test,
    )
]
