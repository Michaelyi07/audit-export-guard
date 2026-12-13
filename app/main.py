"""FastAPI application factory for the audit export module.

Audit modules hold no outbound-channel code: this module only writes audit
records and returns files over token-gated downloads.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.modules.audit.router import router as audit_router


def create_app() -> FastAPI:
    application = FastAPI(title="Member Space Platform - audit record export")
    application.include_router(audit_router)
    return application


app = create_app()
