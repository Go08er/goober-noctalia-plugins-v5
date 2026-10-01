"""A `require` for the mock Noctalia host.

Noctalia resolves `require("./lib/x.luau")` relative to the entry and gives
the module the same sandboxed globals. The mock host runs one concatenated
script instead, so this returns Luau source defining a local `require` that
serves every `lib/*.luau` module once, from closures created after the mock
`noctalia` and `ui` locals so the modules see them as their globals.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def module_paths() -> list[Path]:
    return sorted((ROOT / "lib").glob("*.luau"))


def module_shim() -> str:
    parts = ["local __wioModules = {}"]
    for path in module_paths():
        source = path.read_text(encoding="utf-8")
        parts.append(f"__wioModules[{json.dumps('./lib/' + path.name)}] = function()\n{source}\nend")
    parts.append(
        """local __wioLoaded = {}
local function require(path)
    if __wioLoaded[path] == nil then
        local loader = __wioModules[path]
        assert(loader ~= nil, "require: no module " .. tostring(path))
        __wioLoaded[path] = loader()
    end
    return __wioLoaded[path]
end
"""
    )
    return "\n".join(parts)
