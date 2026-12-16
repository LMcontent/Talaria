from talaria.providers.base import ToolSpec

import subprocess
from pathlib import Path


def git_workspace(action: str, message: str = '', branch: str = '', max_lines: int = 30) -> str:
    """Run a narrow, audited set of Git operations inside workspace/."""
    root = Path('.').resolve()
    workspace = (root / 'workspace').resolve()
    if not workspace.is_dir():
        return 'ERROR: workspace/ directory was not found.'
    action = action.strip().lower()
    limit = max(1, min(int(max_lines), 200))

    read_commands = {
        'status': ['git', 'status', '--short', '--branch'],
        'diff': ['git', 'diff', '--', '.'],
        'log': ['git', 'log', f'--max-count={limit}', '--oneline', '--decorate'],
        'branch': ['git', 'branch', '--show-current'],
    }
    if action in read_commands:
        command = read_commands[action]
    elif action == 'init':
        command = ['git', 'init']
    elif action == 'create_branch':
        if not branch or any(x in branch for x in ('..', '~', '^', ':', '\\', ' ')):
            return 'ERROR: provide a simple branch name without spaces or special revision characters.'
        command = ['git', 'switch', '-c', branch]
    elif action == 'commit':
        if not message.strip():
            return 'ERROR: commit requires a non-empty message.'
        # Stage workspace changes and create one explicitly requested commit.
        staged = subprocess.run(['git', 'add', '--', '.'], cwd=workspace, capture_output=True, text=True, timeout=20)
        if staged.returncode != 0:
            return 'GIT ADD: FAIL\n' + (staged.stderr or staged.stdout).strip()
        command = ['git', 'commit', '-m', message.strip()]
    else:
        return 'ERROR: action must be one of status, diff, log, branch, init, create_branch, commit.'

    try:
        result = subprocess.run(command, cwd=workspace, capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return 'ERROR: Git is not installed or is not available on PATH.'
    except subprocess.TimeoutExpired:
        return 'ERROR: Git command timed out.'
    output = (result.stdout + ('\n' + result.stderr if result.stderr else '')).strip()
    label = 'OK' if result.returncode == 0 else 'FAIL'
    return f'GIT {action.upper()}: {label}\n{output or "(no output)"}'


TOOLS = [
    ToolSpec(
        name='git_workspace',
        description='Runs narrow Git status, diff, log, branch, init, branch creation, and explicit commit operations only inside workspace/.',
        input_schema={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'description': 'status, diff, log, branch, init, create_branch, or commit.'},
                'message': {'type': 'string', 'description': 'Required only for commit.'},
                'branch': {'type': 'string', 'description': 'Required only for create_branch.'},
                'max_lines': {'type': 'integer', 'description': 'Maximum log entries, 1-200. Default 30.'}
            },
            'required': ['action']
        },
        handler=git_workspace,
    )
]
