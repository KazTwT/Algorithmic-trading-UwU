"""Write the OpenCode provider config for a CI runner. Never prints the key."""
import json
import os
from pathlib import Path

key = os.environ.get("SANDBASE_API_KEY", "").strip()
if not key:
    raise SystemExit("SANDBASE_API_KEY is not set")

config = {
    "$schema": "https://opencode.ai/config.json",
    "provider": {
        "sandbase": {
            "npm": "@ai-sdk/openai-compatible",
            "name": "SandBase",
            "options": {
                "baseURL": "https://api.sandbase.ai/v1",
                "apiKey": key,
            },
            "models": {
                "deepseek/deepseek-v4.1-flash:free": {
                    "name": "DeepSeek V4.1 Flash (free)",
                }
            },
        }
    },
}

path = Path.home() / ".config" / "opencode" / "opencode.json"
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(config, indent=2), encoding="utf-8")
try:
    path.chmod(0o600)
except OSError:
    pass
print(f"wrote {path} (provider sandbase, key length {len(key)})")
