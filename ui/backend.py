"""How the UI reaches the API. The UI holds no business logic: every number and decision comes from here.

* DISTRICTSIGNAL_API_URL set  -> talks to that running backend (live mode); sends DISTRICTSIGNAL_ADMIN_API_KEY
                                  for CRM endpoints.
* not set                     -> public demo: runs the same FastAPI app in-process with DEMO_MODE=true, i.e.
                                  a read-only API over the recorded snapshot with every credential forced off.
"""

import os
from typing import Any

import httpx


class BackendError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Backend:
    def __init__(self) -> None:
        url = os.environ.get("DISTRICTSIGNAL_API_URL", "").strip()
        if url:
            key = os.environ.get("DISTRICTSIGNAL_ADMIN_API_KEY", "")
            self._http: Any = httpx.Client(base_url=url, timeout=60, headers={"X-API-Key": key} if key else {})
            self.target = url
        else:
            os.environ["DEMO_MODE"] = "true"  # must be set before the app reads its settings
            from fastapi.testclient import TestClient

            from app.main import create_app
            self._http = TestClient(create_app())
            self._http.__enter__()  # runs startup: loads the demo snapshot
            self.target = "in-process demo"
        self.health: dict = self.get("/health")

    @property
    def demo(self) -> bool:
        return bool(self.health.get("demo_mode"))

    def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        r = self._http.request(method, path, **kwargs)
        if r.status_code >= 400:
            try:
                body = r.json()
                msg = body.get("error", {}).get("message") or body.get("detail") or r.text
            except ValueError:
                msg = r.text
            raise BackendError(r.status_code, str(msg))
        return r.json()

    def get(self, path: str, **params: Any) -> Any:
        return self._send("GET", path, params=params or None)

    def post(self, path: str, body: dict | None = None) -> Any:
        return self._send("POST", path, json=body)
