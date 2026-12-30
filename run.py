"""FindIt AI WSGI entry point.

Exports `app` so both `python run.py` (local development) and `gunicorn run:app`
(production) use the exact same application object.

Windows local network / Android phone access:
    python run.py                 # binds 0.0.0.0:5000 by default
    http://<LAPTOP_IPV4>:5000

Production (Render):
    FLASK_CONFIG=production gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 \\
        --timeout 120 run:app
"""

import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    # Development server only; never use this on the public internet.
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "1") == "1",
    )
