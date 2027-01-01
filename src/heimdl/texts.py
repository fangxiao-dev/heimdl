"""页面上看得到的字，中英两套，都在 texts.json；页面通过 /api/texts 拿当前语言那一套。

只给 agent 看的话（MCP 说明、命令行、写入后的提醒）不在这里。
"""
from __future__ import annotations

import json
from pathlib import Path

CATALOG = json.loads((Path(__file__).resolve().parent / "texts.json").read_text(encoding="utf-8"))
LANGS = tuple(sorted(CATALOG))
DEFAULT_LANG = "en"     # 服务端和适配器没指定语言时用它；调用时才读


def t(key: str, _lang: str | None = None, **values) -> str:
    entry = CATALOG[_lang or DEFAULT_LANG][key]
    if isinstance(entry, dict):         # 单复数
        entry = entry["one" if values.get("n") == 1 else "other"]
    return entry.format(**values)
