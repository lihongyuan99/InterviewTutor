"""Render the tasks router's OpenAPI contract, without starting the backend."""

import json
import sys
from pathlib import Path

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.api.tasks import router  # noqa: E402

app = FastAPI(title="InterviewTutor Tasks API", version="1.0.0")
app.include_router(router)
print(json.dumps(app.openapi(), ensure_ascii=False))
