from .handlers.admin import admin_router
from .handlers.user import router
from .handlers.premium import premium_router
from .handlers.typologies import typology_router
from .middlewares import UserMiddleware

__all__ = [
    'admin_router',
    'router',
    'premium_router',
    'typology_router',
    'UserMiddleware',
]
