"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import RateLimitMiddleware

settings = get_settings()
configure_logging(settings.log_level)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("app_starting", env=settings.env)
    yield
    logger.info("app_stopping")


app = FastAPI(
    title="Repo Atlas",
    version="0.1.0",
    lifespan=lifespan,
)

# Order matters: Starlette applies the LAST-added middleware outermost, so
# this stack is CORS (outer) -> RequestContext -> RateLimit (inner) ->
# routes. RequestContext wrapping RateLimit means a 429 rejection still
# gets a request ID and shows up in the logs, not just a silent drop.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],  # Optional separate frontend development origin
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_v1_prefix)

app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent / "static", html=True),
    name="demo-ui",
)
