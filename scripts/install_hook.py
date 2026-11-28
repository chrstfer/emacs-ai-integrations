# no shebang because depends on having afw workspace setup and if not we've rather fail faster
import json
import os
import sys
from pathlib import Path

target = Path(sys.argv[1]).expanduser()
hook_name = sys.argv[2]
hook_cmd = sys.argv[3]

data: dict[str, object] = {}
if target.is_file():
    raw_lines = [
        line for line in target.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("//")
    ]
    raw = "\n".join(raw_lines).strip()
    if raw:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise SystemExit(f"Expected JSON object in {target}")
        data = parsed

data[hook_name] = {
    "SessionStart": [{"type": "command", "command": hook_cmd, "timeout": 5}],
    "Stop": [{"type": "command", "command": hook_cmd, "timeout": 5}],
}

target.parent.mkdir(parents=True, exist_ok=True)
tmp = target.with_suffix(f".{os.getpid()}.tmp")
tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
tmp.replace(target)
print(f"Installed hook '{hook_name}' in {target}")
