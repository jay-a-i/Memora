from fastapi import APIRouter

from .v1.endpoints import admin, auth, billing, chat, documents, health, payments

router = APIRouter()

router.include_router(auth.router, prefix="/auth", tags=["Authentication"])
router.include_router(billing.router, prefix="/billing", tags=["Billing"])
router.include_router(payments.router, prefix="/billing", tags=["Payments"])
router.include_router(chat.router, prefix="/chat", tags=["Chat"])
router.include_router(documents.router, prefix="/documents", tags=["Documents"])
router.include_router(health.router, prefix="/health", tags=["Health"])
router.include_router(admin.router, prefix="/admin", tags=["Admin"])
