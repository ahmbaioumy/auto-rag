"""Entry point for the isolated PDF document index build worker."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    from autorag.engine.config import ConfigService
    from autorag.engine.pdf_library import build_pdf_index

    try:
        request = json.loads(sys.stdin.readline())
        raw_settings = request.get("settings_path")
        service = ConfigService(user_config_path=Path(raw_settings) if raw_settings else None)
        result = build_pdf_index(
            [Path(item) for item in request["files"]],
            index_path=Path(request["index_path"]),
            config=service.load(),
            svc=service,
            folder=str(request["folder"]),
        )
        response = {"ok": True, **result}
        code = 0
    except Exception as exc:
        response = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        code = 1
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
