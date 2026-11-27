"""Write the OpenAPI document to a file, without starting a server.

Used by CI to publish a static Swagger UI of the spec on GitHub Pages:
    uv run python scripts/export_openapi.py site/swagger/openapi.json
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import create_app  # after the sys.path line above, so `app` is importable

out = Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(create_app().openapi(), indent=2) + "\n")
print(f"wrote {out}")
