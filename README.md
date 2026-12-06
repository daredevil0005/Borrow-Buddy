# BorrowBuddy

BorrowBuddy is a student item lending platform for supported colleges around Talegaon, Maharashtra. The Django project lives in `backend/`; templates and static assets are served by Django. Application records and the existing custom student registration flow use MongoDB through synchronous PyMongo. Django ORM authentication and relational application data are not used.

## Run locally on Windows

1. Install Python 3.11 or newer and make sure MongoDB Atlas is reachable.
2. Open PowerShell in the backend directory:

   ```powershell
   cd D:\Projects\Borrow-Buddy\backend
   ```

3. Create and activate a virtual environment if needed, then install dependencies:

   ```powershell
   py -3.11 -m venv venv
   .\venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

   If the project virtual environment already exists, activate it and skip its creation.

4. Copy `.env.example` to `.env` and fill in local values. `SECRET_KEY` and `MONGODB_URI` must be supplied privately; do not paste them into source code, documentation or chat. `MONGODB_DATABASE` should be `borrowbuddy_db` for the configured project database. Keep `DEBUG=True` and local hosts for development. The `.env` file is ignored by Git.

5. Run the Django configuration check and start the development server:

   ```powershell
   python manage.py check
   python manage.py runserver
   ```

6. Visit [http://127.0.0.1:8000/](http://127.0.0.1:8000/).

Do not run `migrate`: application data is in MongoDB, and this project does not configure a relational database. Static styles and scripts are local; Bootstrap 5 is currently loaded from jsDelivr, so the browser needs internet access for Bootstrap styling and components.

## Environment variables

Required by settings and the MongoDB module:

- `SECRET_KEY` — private Django signing key.
- `MONGODB_URI` — private Atlas connection URI.
- `MONGODB_DATABASE` — database name (`borrowbuddy_db`).

Optional configuration:

- `DEBUG` — `True` for local development; set `False` in deployment.
- `ALLOWED_HOSTS` — comma-separated hostnames; defaults to `localhost,127.0.0.1`.
- `CSRF_TRUSTED_ORIGINS` — comma-separated full HTTPS origins when needed.
- `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS`, `SECURE_HSTS_PRELOAD` — HTTPS deployment settings.

Existing `MONGODB_USERNAME` and `MONGODB_PASSWORD` entries are not read by the current connection module; the `MONGODB_URI` is used directly. Never print or commit the contents of `.env`.

## Current pages

| Page | URL | State |
| --- | --- | --- |
| Home | `/` | Informational page and navigation |
| Register | `/register/` | Existing MongoDB-backed registration and dynamic active-college dropdown |
| Log in | `/login/` | UI and named view; custom authentication is pending |
| Student dashboard | `/dashboard/` | Empty state and metric placeholders |
| Browse items | `/items/` | Cards and browser-side filters for records supplied to the view |
| Item details | `/items/<item_id>/` | Detail template; MongoDB lookup is pending |
| Add item | `/items/add/` | Form shell; save operation is pending |
| Edit item | `/items/<item_id>/edit/` | Form shell; lookup, ownership check and update are pending |
| My listed items | `/items/mine/` | Empty state; owner-scoped query is pending |
| Borrow request | `/items/<item_id>/borrow/` | Date/message form; creation is pending |
| Borrow requests | `/borrow-requests/` | Owner request management UI; approve/reject are pending |
| Borrowing history | `/borrowing/history/` | Empty state; history query is pending |

Forms that are not integrated show a message and do not claim to save anything. Do not treat the dashboard, browse, or management empty lists as proof that MongoDB contains no records; their queries have not been connected.

## Python integration points

The student implementing core logic can connect the following views without changing the templates' URL names:

- `accounts.views.login_view`: validate a normalized email and Werkzeug password hash against `users`; set the custom session identity only after success. Use `request.session["user_id"]`; templates and views must not use `request.user` as the app identity. Validate `next` redirects against the current host.
- `accounts.views.dashboard`: pass `dashboard_stats` with `total_listed_items`, `active_borrow_requests`, `items_currently_borrowed` and `pending_requests`, plus `recent_activity` as records with `description` and `created_at`.
- `items.views.browse_items`: query `items_collection`, enforce public/available rules, and pass `items`. For each item expose a string `id` (convert MongoDB `_id` using `str(...)`), `name`, `category`, `condition`, `availability` (or the existing `status`), optional `lending_price`, `college_name` and an `image` URL/path if safely stored. Browser filters only search the returned page; live MongoDB filtering belongs in this view.
- `items.views.item_detail`: validate and resolve the route ID, then pass one authorized/public item document as `item` using the same display fields and an `id` string.
- `items.views.add_item` and `edit_item`: validate all fields server-side. Derive the owner from the authenticated session and verify edit ownership in MongoDB; never accept owner identity or status as trusted client values. Keep uploads behind an image allowlist, byte-size and decoded-image validation (Pillow), and a server-generated storage name. The HTML `accept` attribute is only a browser hint.
- `items.views.my_items`: query by the authenticated session user's ID and pass `items` with string `id` fields.
- `borrowing.views.request_item`: resolve the item, derive borrower identity from the session, validate date order/availability, and insert into `borrow_requests`.
- `borrowing.views.manage_requests`: query requests for items owned by the session user. On approve/reject, validate the request ID, current status and owner server-side before updating `borrow_requests` and any item availability as needed. The template's hidden ID and action are untrusted input.
- `borrowing.views.history`: query the signed-in student's records and pass `borrowings` with `item_name`, `owner_name`, `start_date`, `expected_return_date` and `status`.

Keep CSRF tokens on every POST form and preserve `CsrfViewMiddleware`. The project uses signed-cookie sessions; cookie contents are signed but visible to the browser, so store only minimal non-sensitive session identifiers. The existing registration writes a Werkzeug password hash and MongoDB user record. The MongoDB collections remain `users`, `colleges`, `items`, and `borrow_requests`.

## Project locations

- Django settings, URL configuration and MongoDB client: `backend/config/`
- Existing account registration and auth page shells: `backend/accounts/`
- Item page shells: `backend/items/`
- Borrow request page shells: `backend/borrowing/`
- Shared templates: `backend/templates/`
- CSS and JavaScript: `backend/static/`
- Dependency list: `backend/requirements.txt`
