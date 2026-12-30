"""Gunicorn production configuration for FindIt AI (Render / Linux WSGI).

The application object is exported by run.py (`app = create_app()`), so the
start command is `gunicorn --config gunicorn.conf.py run:app`.

One worker with four threads is deliberate: MobileNetV2 + Sentence Transformers
are loaded once per process at startup (preload_app=True) rather than per request,
keeping memory usage predictable on modest hosting plans.
"""

import os

bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"
workers = int(os.environ.get("GUNICORN_WORKERS", "1"))
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))
graceful_timeout = 30
keepalive = 5
preload_app = True
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
capture_output = True
