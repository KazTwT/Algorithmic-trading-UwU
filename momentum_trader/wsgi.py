"""
WSGI config for momentum_trader project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os

# Pre-warm Python 3.12 importlib modules to eliminate multithreading circular import race condition
try:
    import importlib
    import importlib.readers
    import importlib.resources
    from importlib.readers import FileReader
except Exception:
    pass

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')

application = get_wsgi_application()

# Pre-warm template engines synchronously
try:
    from django.template.loader import get_template
    get_template("trading/base.html")
    get_template("trading/dashboard.html")
except Exception:
    pass
