from talaria.providers.base import ToolSpec

import base64
import json
import os
from pathlib import Path


def encrypted_backup(password: str, output_path: str = 'talaria_backup.json.enc') -> str:
    """Encrypt the local Workbench JSON backup with a password."""
    if not password:
        return 'ERROR: password must not be empty.'
    try:
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError:
        return 'ERROR: cryptography is not installed in the Talaria runtime.'

    root = Path('.').resolve()
    workspace = (root / 'workspace').resolve()
    output = (workspace / output_path).resolve()
    try:
        output.relative_to(workspace)
    except ValueError:
        return 'ERROR: output_path must stay inside workspace/.'
    if output.suffix != '.enc':
        return 'ERROR: output_path must end in .enc.'

    # The skill reads the existing JSON backup endpoint's data only if available locally.
    db_path = workspace / 'talaria_workbench.sqlite3'
    if not db_path.is_file():
        return 'ERROR: talaria_workbench.sqlite3 was not found in workspace.'
    import sqlite3
    from datetime import datetime, timezone
    c=sqlite3.connect(db_path); c.row_factory=sqlite3.Row
    data={'app':'Talaria Workbench','version':1,'exported_at':datetime.now(timezone.utc).isoformat(timespec='seconds'),
          'projects':[dict(x) for x in c.execute('SELECT * FROM projects ORDER BY id')],
          'entries':[dict(x) for x in c.execute('SELECT * FROM entries ORDER BY id')]}
    c.close()
    payload=json.dumps(data,ensure_ascii=False,indent=2).encode()
    salt=os.urandom(16)
    kdf=PBKDF2HMAC(algorithm=hashes.SHA256(),length=32,salt=salt,iterations=600000)
    key=base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8')))
    token=Fernet(key).encrypt(payload)
    output.write_bytes(b'TALARIA-ENC-1\n'+base64.b64encode(salt)+b'\n'+token)
    return f'Encrypted backup saved: workspace/{output.relative_to(workspace).as_posix()}'


TOOLS=[ToolSpec(name='encrypted_backup',description='Creates a password-encrypted Workbench JSON backup using Fernet and PBKDF2.',input_schema={'type':'object','properties':{'password':{'type':'string','description':'Password for encryption.'},'output_path':{'type':'string','description':'Encrypted output path inside workspace, ending in .enc.'}},'required':['password']},handler=encrypted_backup)]
