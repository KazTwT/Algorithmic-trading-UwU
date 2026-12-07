"""Write the OpenCode provider config for a CI runner. Never prints the keys."""

import json
import os
from pathlib import Path

TOKENROUTER_MODEL = "deepseek/deepseek-v4.1-flash-1017-free"
NVIDIA_MODEL = "z-ai/glm-5.3-flash"

tokenrouter_key = os.environ.get("TOKENROUTER_API_KEY", "").strip()
nvidia_key = os.environ.get("NVIDIA_API_KEY", "").strip()
if not tokenrouter_key:
    raise SystemExit("TOKENROUTER_API_KEY is not set")
if not nvidia_key:
    raise SystemExit("NVIDIA_API_KEY is not set")

config = {
    "$schema": "https://opencode.ai/config.json",
    "provider": {
        "tokenrouter": {
            "npm": "@ai-sdk/openai-compatible",
            "name": "TokenRouter",
            "options": {
                "baseURL": "https://api.tokenrouter.com/v1",
                "apiKey": tokenrouter_key,
            },
            "models": {
                TOKENROUTER_MODEL: {
                    "name": "DeepSeek V4.1 Flash (free)",
                }
            },
        },
        "nvidia": {
            "npm": "@ai-sdk/openai-compatible",
            "name": "NVIDIA NIM",
            "options": {
                "baseURL": "https://integrate.api.nvidia.com/v1",
                "apiKey": nvidia_key,
            },
            "models": {
                NVIDIA_MODEL: {
                    "name": "GLM-5.3-Flash",
                }
            },
        },
    },
}

path = Path.home() / ".config" / "opencode" / "opencode.json"
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(config, indent=2), encoding="utf-8")
try:
    path.chmod(0o600)
except OSError:
    pass
print(
    f"wrote {path} "
    f"(tokenrouter key length {len(tokenrouter_key)}, "
    f"nvidia key length {len(nvidia_key)})"
)
