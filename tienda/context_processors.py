from django.conf import settings
from django.db import OperationalError, ProgrammingError

from .models import ConfigTienda


def redes_sociales(request):
    """Datos de la tienda para todas las plantillas: {{ config_tienda.nombre }}, colores, redes, etc."""
    try:
        config = ConfigTienda.cargar()
    except (OperationalError, ProgrammingError):
        # Pasa si todavía no se corrieron las migraciones: la página sigue funcionando.
        config = ConfigTienda(nombre=getattr(settings, "TIENDA_NOMBRE", "Mi tienda"))
    return {
        "config_tienda": config,
        "TIKTOK_URL": config.tiktok,
        "INSTAGRAM_URL": config.instagram,
        "FACEBOOK_URL": config.facebook,
    }