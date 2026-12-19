# Suma Capital Venture — integrated website starter

This is a local-development Flask website combining the member dashboard and admin content controls.

## Included
- Responsive company homepage with Log in and Register buttons.
- Member registration and login, hashed passwords, profile-name editing and password changes.
- Member dashboard.
- Admin dashboard for homepage copy, service/listing creation, image upload, publish/unpublish and deletion.
- Member directory with activate/suspend controls.
- CSRF tokens on POST forms and safer session-cookie defaults.

## Run locally
1. Install Python 3.10+.
2. Create and activate a virtual environment.
3. Run `pip install -r requirements.txt`.
4. Set environment variables using `.env.example` as a guide. Do not publish real secrets.
   - `SECRET_KEY` must be a long random secret.
   - `ADMIN_USERNAME` and `ADMIN_PASSWORD` must be set before admin login works.
   - For HTTPS production, set `COOKIE_SECURE=1`.
5. Start with `python app.py`.
6. Visit `http://127.0.0.1:5000/`.
7. Admin sign-in: `http://127.0.0.1:5000/admin/login`.

## Important limitations
This is a development starter, not a production-ready public service. Before public launch, arrange professional security review, HTTPS hosting, backups, database hardening, rate limiting, email verification, password recovery, monitoring, privacy notices and data-protection compliance. Use a production WSGI server rather than Flask's development server.

This starter is intentionally limited to ordinary company information and service listings. It does not accept deposits, provide investment packages, promise returns, store crypto addresses for payment, process payments, or manage funds. Do not use it to solicit or handle investments. Any regulated financial activity requires qualified adult operators, appropriate authorisations and legal/compliance review.
