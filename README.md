# GymLevels

An independent, Android-first, RPG-inspired fitness tracker PWA.

## Phase 1 includes

- Flask application with separate user accounts
- Registration, sign-in and sign-out
- Password hashing with Werkzeug
- CSRF protection on forms
- SQLite database with unique username/email constraints
- Render blueprint with a persistent disk mount
- Dark RPG-style responsive interface
- PWA manifest and static-shell service worker
- Health endpoint at `/health`

Workout logging, XP awards, achievements, statistics and offline workout synchronization are intentionally reserved for later phases.

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Open `http://127.0.0.1:5000`.

Before deploying, set a strong random `SECRET_KEY`. The development fallback in `main.py` is not suitable for production.

## Deploy to Render

1. Create a new GitHub repository and upload this project.
2. In Render, create a new Blueprint instance from that repository, or create a Python web service manually.
3. The included `render.yaml` configures Gunicorn, a persistent disk at `/var/data`, and `DATABASE_PATH`.
4. Ensure `SECRET_KEY` is a private random value. Render's blueprint uses `generateValue: true`.
5. Deploy and test `/health`, registration, sign-in, sign-out and a second independent account.

The persistent disk is important: the default Render filesystem can be ephemeral. A disk-backed SQLite database is suitable for an early, low-traffic prototype. For larger public usage or multiple concurrent app instances, migrate to managed PostgreSQL.

## PWA notes

The service worker caches only static assets. It deliberately does not cache login pages, dashboard HTML, API responses or personal workout data. This phase does not yet support offline workout logging.

For installability, deploy behind HTTPS and test using Chrome on Android.

## Security notes

- Passwords are stored as salted password hashes, never plaintext.
- Forms use CSRF tokens.
- Session cookies are HTTP-only and SameSite=Lax.
- `COOKIE_SECURE=true` is configured in the Render blueprint.
- Do not commit `.env`, database files, credentials or API keys.
- Add rate limiting, email verification, account recovery and stronger account lifecycle controls before a broad public launch.
