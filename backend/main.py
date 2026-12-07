import logging
import os
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

import config
from database import engine, Base
import models  # noqa: F401 - registers models before create_all
import schema_sync
from routers import (auth_router, exams_router, submissions_router,
                      review_router, analytics_router, admin_router, bank_router,
                      courses_router, live_router)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("cogniq")

def _init_schema():
    """
    Create missing tables, then bring existing ones up to date.

    When several worker processes start together (gunicorn/uvicorn --workers,
    or several containers) they would all run this at once and race on the
    CREATE TABLEs. On PostgreSQL a session-level advisory lock makes the others
    wait their turn; elsewhere a short retry covers the same race.
    """
    lock_conn = None
    try:
        if engine.dialect.name == "postgresql":
            lock_conn = engine.connect()
            lock_conn.execute(text("SELECT pg_advisory_lock(727274)"))
        for attempt in (1, 2, 3):
            try:
                Base.metadata.create_all(bind=engine)
                break
            except Exception as exc:          # another worker created the tables first
                if attempt == 3:
                    raise
                log.warning("Schema creation raced with another worker (%s); retrying", exc.__class__.__name__)
                time.sleep(1)
        actions = schema_sync.sync_schema(engine, Base.metadata)
        if actions:
            log.warning("Database upgraded in place: %s", "; ".join(actions))
    finally:
        if lock_conn is not None:
            try:
                lock_conn.execute(text("SELECT pg_advisory_unlock(727274)"))
            finally:
                lock_conn.close()


_init_schema()

START_TIME = time.time()

app = FastAPI(title="COGNIQ API", version=config.APP_VERSION,
              description="AI-usage-aware online examination platform - backend API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    # Auth uses Bearer headers, not cookies, so credentialed CORS is only
    # needed (and only safe) when origins are explicitly listed.
    allow_credentials=config.CORS_ORIGINS != ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    response.headers["X-Process-Time-Ms"] = f"{elapsed * 1000:.1f}"
    if elapsed > config.SLOW_REQUEST_SECONDS:
        log.warning("Slow request: %s %s took %.2fs", request.method, request.url.path, elapsed)
    return response


app.include_router(auth_router.router)
app.include_router(exams_router.router)
app.include_router(submissions_router.router)
app.include_router(review_router.router)
app.include_router(analytics_router.router)
app.include_router(admin_router.router)
app.include_router(bank_router.router)
app.include_router(courses_router.router)
app.include_router(live_router.router)


@app.get("/api/health")
def health():
    """Liveness: the process is up."""
    return {"status": "ok", "service": "COGNIQ API", "version": config.APP_VERSION}


@app.get("/api/ready")
def ready():
    """Readiness: the process can actually reach its database."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ready"}
    except Exception as exc:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=503, content={"status": "unavailable", "detail": str(exc)})


FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
