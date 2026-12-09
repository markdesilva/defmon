import asyncio
import hashlib
import hmac
import json
import secrets
import sys
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from core.manager import (
    CONFIG_PATH,
    DATA_DIR,
    load_status,
    promote_current_to_baseline,
    run_checks,
)

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

security = HTTPBasic(auto_error=False)


def _load_server_cfg() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("server", {})


def verify_auth(credentials: Optional[HTTPBasicCredentials] = Depends(security)):
    srv = _load_server_cfg()
    if not srv.get("auth_enabled", False):
        return True

    expected_user = srv.get("auth_username", "admin")
    salt_hex = srv.get("auth_salt", "")
    expected_hash = srv.get("auth_password_hash", "")

    if not credentials or not salt_hex or not expected_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Defacement Monitor NOC"'},
        )

    user_ok = secrets.compare_digest(credentials.username.encode("utf-8"), expected_user.encode("utf-8"))
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        credentials.password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        260_000,
    ).hex()
    pw_ok = hmac.compare_digest(dk, expected_hash)

    if not (user_ok and pw_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": 'Basic realm="Defacement Monitor NOC"'},
        )
    return True


app = FastAPI(
    title="Website Defacement & Uptime NOC Monitor",
    dependencies=[Depends(verify_auth)],
)


class ScanRequest(BaseModel):
    site_id: Optional[str] = None
    slug: Optional[str] = None
    recapture: bool = False


class ResetRequest(BaseModel):
    site_id: Optional[str] = None
    slug: Optional[str] = None
    recapture: bool = False


@app.get("/")
def index():
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="web/index.html not found")
    return FileResponse(index_file)


@app.get("/data/{file_path:path}")
def protected_data(file_path: str):
    data_root = DATA_DIR.resolve()
    target = (data_root / file_path).resolve()
    if not str(target).startswith(str(data_root)) or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(target)


@app.get("/api/status")
def api_status():
    return load_status()


@app.post("/api/scan")
async def api_scan(req: ScanRequest):
    state = await asyncio.to_thread(
        run_checks,
        target_site=req.site_id,
        target_slug=req.slug,
        force_baseline=req.recapture,
    )
    return {"ok": True, "state": state}


@app.post("/api/baseline/reset")
async def api_reset_baseline(req: ResetRequest):
    if req.recapture:
        state = await asyncio.to_thread(
            run_checks,
            target_site=req.site_id,
            target_slug=req.slug,
            force_baseline=True,
        )
        return {"ok": True, "state": state}

    promoted = await asyncio.to_thread(
        promote_current_to_baseline,
        target_site=req.site_id,
        target_slug=req.slug,
    )
    return {"ok": True, "promoted": promoted, "state": load_status()}


if __name__ == "__main__":
    if not CONFIG_PATH.exists():
        print(f"[ERROR] Config not found: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)

    srv = _load_server_cfg()
    host = srv.get("host", "0.0.0.0")
    ssl_enabled = bool(srv.get("ssl_enabled", False))
    port = int(srv.get("port", 8443 if ssl_enabled else 8080))

    uvicorn_kwargs = {
        "app": "server:app",
        "host": host,
        "port": port,
        "app_dir": str(BASE_DIR),
    }

    if ssl_enabled:
        certfile = srv.get("ssl_certfile", "").strip()
        keyfile = srv.get("ssl_keyfile", "").strip()

        if not certfile or not keyfile:
            print("[ERROR] ssl_enabled is true, but ssl_certfile or ssl_keyfile is empty in targets.json", file=sys.stderr)
            sys.exit(1)
        if not Path(certfile).is_file():
            print(f"[ERROR] SSL certfile not readable or missing: {certfile}", file=sys.stderr)
            sys.exit(1)
        if not Path(keyfile).is_file():
            print(f"[ERROR] SSL keyfile not readable or missing: {keyfile}", file=sys.stderr)
            sys.exit(1)

        uvicorn_kwargs["ssl_certfile"] = certfile
        uvicorn_kwargs["ssl_keyfile"] = keyfile
        print(f"[SERVER] Starting Uvicorn HTTPS on https://{host}:{port}")
    else:
        print(f"[SERVER] Starting Uvicorn HTTP on http://{host}:{port}")

    if srv.get("auth_enabled"):
        print(f"[SERVER] Dashboard password protection ENABLED (user: {srv.get('auth_username', 'admin')})")
    else:
        print("[SERVER] Dashboard password protection DISABLED")

    uvicorn.run(**uvicorn_kwargs)
