import uvicorn

from .app.config import settings

if __name__ == "__main__":
    cfg = settings()
    uvicorn.run("backend.app.main:app", host=cfg.backend_host, port=cfg.backend_port, access_log=False)
