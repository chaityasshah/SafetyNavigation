"""FastAPI assembly for a single local Uvicorn worker."""

from asyncio import BoundedSemaphore
from contextlib import asynccontextmanager
from os import environ

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool

from safetynavigation.api.config import Settings
from safetynavigation.api.errors import install_handlers
from safetynavigation.api.limits import CompareBodyLimit
from safetynavigation.api.pilots import load_runtime
from safetynavigation.api.routes import router


def create_app(
    settings: Settings | None = None, *, loader=load_runtime, docs_enabled: bool = True
) -> FastAPI:
    # The production planner defaults to the approved expanded snapshot.
    # Explicit settings and the opt-out remain available for legacy/offline callers.
    options = settings or Settings(include_expanded=environ.get("SAFETYNAV_EXPANDED", "1") == "1")

    @asynccontextmanager
    async def lifespan(application):
        application.state.runtime = await run_in_threadpool(loader, options)
        application.state.comparison_slots = BoundedSemaphore(options.max_concurrent_comparisons)
        application.state.comparison_admitted = 0
        application.state.comparison_capacity = (
            options.max_concurrent_comparisons + options.max_pending_comparisons
            if options.max_pending_comparisons is not None
            else 2 * options.max_concurrent_comparisons
            if options.max_concurrent_comparisons > 1
            else 1
        )
        try:
            yield
        finally:
            application.state.runtime = None

    application = FastAPI(
        title="SafetyNavigation",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        description="Local evidence-aware pedestrian route comparisons.",
    )
    install_handlers(application)
    application.include_router(router)
    application.add_middleware(CompareBodyLimit, max_bytes=options.max_body_bytes)
    application.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=3)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(options.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    return application


app = create_app()
