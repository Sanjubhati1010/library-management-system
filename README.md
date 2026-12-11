<p align="center">
  <img src="docs/banner.svg" alt="LibraryHub — The Living Archive Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/Sanjubhati1010/library-management-system/actions/workflows/tests.yml">
    <img src="https://github.com/Sanjubhati1010/library-management-system/actions/workflows/tests.yml/badge.svg" alt="Django CI" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Django-6.x-092E20?logo=django&logoColor=white" alt="Django" />
  <img src="https://img.shields.io/badge/DRF-OpenAPI_3.0-A30000" alt="DRF OpenAPI" />
  <img src="https://img.shields.io/badge/Lint-Ruff-D7FF64?logo=ruff&logoColor=black" alt="Ruff" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-FFB020" alt="MIT License" />
  </a>
</p>

# LibraryHub — The Living Archive

A full-featured Django Library Management System styled as **The Living Archive** — combining transactional circulation, bulk `.csv`/`.xlsx` catalog imports, printable QR/ISBN shelf label PDFs, tiered Basic/Premium membership plans, simulated UPI fine payments with PDF receipts, shareable Year in Review PNG cards, opt-in Reading Twins, Book Passports, Blind Date With a Book, interactive SVG Shelf Maps, DRF REST API + Swagger docs, Docker deployment, and installable PWA support.

> **Documentation Suite:** [Entity-Relationship Diagram](docs/er-diagram.md) &middot; [Architecture Overview](docs/architecture.md) &middot; [Full Feature Reference](docs/features.md) &middot; [Admin, Librarian & Member Guide](docs/user-guide.md) &middot; [Changelog](CHANGELOG.md)

---

## Features

### Interface, Navigation & Motion ("The Living Archive")
- **Dual Theme Palette**: Dark-first **Archive Night** (`#0F1115`, electric amber `#FFB020`, teal `#2DD4BF`, coral `#FF6B57`) and light **Index Card** (`#EFEAE0`, `#FBF8F1`, ink `#1B1A17`), saved in `localStorage`.
- **Role-Based Shells**: Collapsible left drawer sidebar + Bento analytics dashboard for Staff; desktop top bar + mobile bottom tab bar (`Home`, `Discover`, `My Shelf`, `Alerts`, `Me`) with an Alerts drawer for Members.
- **Command Palette (`Ctrl+K`) & Accessibility**: Keyboard-navigable archive search across pages, actions, books, and members; plus high-contrast / large-text / `Atkinson Hyperlegible` / reduced-motion Accessibility Mode, 4-step member onboarding tour, Help & FAQ, and custom `403`/`404`/`500` pages.
- **GPU-Friendly Motion (<400ms) & Multi-Language i18n**: View Transitions page turns, stamped due slips, 3D cover tilt, Blind Date paper-tear unwrap, milestone confetti, and switchable **English / Hindi** locales.

### Accounts, Membership Plans & Security
- **Custom Role System**: `Admin`, `Librarian`, and `Member` access guarded by dedicated decorators/mixins.
- **Basic & Premium Membership Plans**: `Basic` (3 active loans / 14 days) and `Premium` (7 active loans / 30 days) with expiration checks enforced on issue and admin plan management.
- **Two-Factor Auth & QR Library Cards**: Optional TOTP 2FA QR setup (`pyotp` + `qrcode`), 8 SHA-256 hashed backup codes, optional `REQUIRE_ADMIN_2FA`, login attempt lockout, and vintage printable QR Library ID Cards.

### Catalog, Bulk Import & Shelf Labels
- **Rich Catalog & Cover System**: 12-per-page paginated cards, Open Library cover art + CSS typographic spine fallback covers, and Open Library ISBN metadata auto-fill.
- **Admin Bulk Import**: Two-step `.csv` / `.xlsx` import with row-by-row validation preview and downloadable sample CSV/Excel templates.
- **Printable Barcode / QR Labels PDF**: Staff select books to export A4 3×6 QR + ISBN shelf sticker sheets.
- **Borrower Reviews, Requests & Donations**: Verified borrower 1–5 star ratings + staff moderation, member `BookRequest` queue, and `BookDonation` reward points + *Top Donors* leaderboard.

### Circulation, Billing & Study Rooms
- **Transactional Issue / Return / Renewal**: `transaction.atomic()` + `select_for_update()`, `html5-qrcode` camera scanner, tiered late fines (`Rs 2/day` days 1–7, `Rs 5/day` after, capped at `Rs 200`), and **Lost / Damaged** workflows.
- **Online Fine Payment Demo & PDF Receipt**: Clearly labelled Demo Mode UPI QR checkout, instant mock fine settlement + notification, and printable PDF payment receipts.
- **FIFO Reservations, Wishlists & Study Rooms**: 48-hour hold windows (`expire_reservations`), wishlist restock alerts, conflict-free 2-hour Study Room booking, due-date reminders (`send_due_reminders`), and weekly admin email digests (`send_weekly_summary`).

### Analytics, Smart Discovery & Unique Features
- **Bento Insights & Exports**: KPI sparklines, Needs Attention queue, **Live Activity Feed** (20s polling), Chart.js series (monthly issues, top categories, most borrowed, **Rising Categories**), 18-week issue heatmap, Inventory Health, admin `AuditLog`, and **CSV / Excel (`.xlsx`) / PDF** exports.
- **Smart & Voice Search + Recommendations**: Natural-language query parsing (`"short sci-fi books about space"`), Web Speech API voice search, and co-occurrence `"Readers also borrowed"` shelves.
- **Book Passport & Year in Review**: Lifetime book travel timeline (initials-only privacy for members, full names for staff), anonymous `Caveat` Pass-It-On Notes, and shareable **Year in Review** metrics downloadable as a 1080×1350 PNG card.
- **Blind Date, Time Capsules, Reading Twin, Community Goal, Shelf Map & AI**: Mystery kraft-paper picks, 6-month Time Capsules (`deliver_capsules`), opt-in nickname-only Reading Twin matching, monthly Community Goal milestones, SVG aisle/shelf heatmap, floating difflib Chatbot, and optional metadata-only Claude **"Ask this book"** (`ANTHROPIC_API_KEY`).

---

## Screenshots

Store captured application screenshots in [`docs/screenshots/`](docs/screenshots/) and link them below:

| View | Suggested Capture | Preview Notes |
| --- | --- | --- |
| **Auth & Due Slip** | `docs/screenshots/login-archive.png` | Index-card login panel with catalog drawer emblem and due-slip specimen. |
| **Staff Bento Dashboard** | `docs/screenshots/staff-dashboard.png` | Collapsible drawer sidebar, Live Activity Feed, Chart.js graphs, and 18-week heatmap. |
| **Member "My Shelf" Home** | `docs/screenshots/member-shelf.png` | Horizontal scroll shelves (*Currently Reading*, *Reserved*, *Blind Date*, *Community Goal*) + mobile bottom bar. |
| **Book Detail & Shelf Map** | `docs/screenshots/book-detail.png` | 5-tab detail workspace (*Overview*, *Passport*, *Reviews*, *Notes*, *Ask this book*) and `"You are here"` SVG mini-map. |
| **Year in Review & Fine Demo** | `docs/screenshots/year-review-pay.png` | Downloadable 1080×1350 Year in Review PNG card and UPI Demo fine checkout. |

---

## Quick Start

### 1. Clone & Set Up Environment
```powershell
git clone https://github.com/Sanjubhati1010/library-management-system.git
cd "libary management systems"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```
Update `.env` with your `SECRET_KEY`, `DEBUG=True`, `ALLOWED_HOSTS=localhost,127.0.0.1`, and optional keys (`ANTHROPIC_API_KEY`, SMTP credentials, `REDIS_URL`).

### 2. Migrate & Seed Data
Choose **Demo Mode** (complete showcase dataset across every feature) or clean base seed data:
```powershell
python manage.py migrate
python manage.py seed_demo      # Full demo data: 104 books, Basic/Premium plans, demo fines, rooms, capsules, feed
# OR: python manage.py seed_data
python manage.py createsuperuser
```

### 3. Run Server, Linter & Tests
```powershell
python manage.py runserver
```
Open `http://127.0.0.1:8000/`.

Run verification commands anytime:
```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
ruff check .
python manage.py test -v 2
```

### Scheduled & Operational Management Commands
```powershell
python manage.py expire_reservations
python manage.py deliver_capsules
python manage.py send_due_reminders
python manage.py send_weekly_summary
python manage.py backup_db
python manage.py generate_book_insights
```

---

## Docker Deployment (`docker compose up`)

`Dockerfile` (Python 3.12 slim + Gunicorn + WhiteNoise), `entrypoint.sh` (`migrate`, `collectstatic`, optional seeding), `docker-compose.yml`, and `.dockerignore` are included.

```powershell
Copy-Item .env.example .env
docker compose up --build
```

To seed initial sample data inside the container:
```powershell
$env:RUN_SEED_DATA="true"; docker compose up --build
```
Access the app at `http://localhost:8000/` and interactive API docs at `http://localhost:8000/api/docs/`.

---

## Deploy to Render (Free Tier)

This repository includes [render.yaml](render.yaml) and [build.sh](build.sh) for zero-cost deployment on Render using **PostgreSQL**, **WhiteNoise**, and **Gunicorn**.

### Option A: Blueprint Deploy (Recommended)
1. Push your repository to GitHub.
2. In the **Render Dashboard**, click **New + → Blueprint**, connect your GitHub repository, and approve the `render.yaml` resources (`libraryhub` web service + `libraryhub-db` free PostgreSQL database).
3. Render automatically runs `bash build.sh` (`pip install`, `collectstatic --noinput`, `migrate --noinput`, and optional one-time `seed_demo --if-empty`) and starts `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2`.
4. Render probes `GET /health/` to verify HTTP `200` and PostgreSQL readiness.

### Option B: Manual Web Service + PostgreSQL Setup
- **Runtime:** Python 3.12 (`PYTHON_VERSION=3.12.7`)
- **Build Command:** `bash build.sh` *(or `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput`)*
- **Start Command:** `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2`
- **Health Check Path:** `/health/`

### Required & Optional Environment Variables

| Variable | Example / Source | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | *(Render auto-generated 50+ chars)* | Django cryptographic signing key |
| `DEBUG` | `False` | Enables HTTPS redirect, secure cookies, HSTS, and WhiteNoise caching |
| `DATABASE_URL` | *Render Postgres `Internal Database URL`* | Connects Django to PostgreSQL via `dj-database-url` (falls back to SQLite locally when unset) |
| `ALLOWED_HOSTS` | `your-app.onrender.com` | Allowed hostnames (`RENDER_EXTERNAL_HOSTNAME` is also auto-allowed if set) |
| `CSRF_TRUSTED_ORIGINS` | `https://your-app.onrender.com` | Trusted HTTPS origins for form CSRF protection |
| `RUN_SEED_DEMO` | `true` *(first deploy)* or `false` | Runs `python manage.py seed_demo --if-empty` safely **once** after deploy when catalog is empty |
| `SEED_ADMIN_PASSWORD` / `SEED_LIBRARIAN_PASSWORD` / `SEED_MEMBER_PASSWORD` | *(Strong passwords)* | Custom passwords assigned during `seed_demo` |
| `ANTHROPIC_API_KEY` | `sk-ant-...` *(optional)* | Enables *"Ask this book"* and Claude chatbot fallback |
| `EMAIL_BACKEND` / `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | SMTP config *(optional)* | Enables email reminders and weekly summaries |

> **Free-Tier Media Files Note:** Render's free web service uses an **ephemeral filesystem** — any local files saved under `MEDIA_ROOT` (`/media/`) are wiped on redeploys or instance restarts. For production book covers on the free tier, always store external HTTPS cover URLs in `Book.cover_url` (automatically populated by Open Library ISBN auto-fill and `seed_demo`), or rely on LibraryHub's built-in CSS typographic spine fallback covers. Static files (CSS, JS, PWA assets) are compressed and served directly via **WhiteNoise**.

---

## REST API & OpenAPI Docs

- **Swagger UI:** `http://127.0.0.1:8000/api/docs/`
- **OpenAPI Schema:** `http://127.0.0.1:8000/api/schema/`

Obtain an API token via `POST /api/token/`:
```powershell
curl -X POST http://127.0.0.1:8000/api/token/ `
  -H "Content-Type: application/json" `
  -d '{"username":"member01","password":"member123"}'
```

Call authenticated read-only endpoints:
```powershell
curl http://127.0.0.1:8000/api/books/?q=clean `
  -H "Authorization: Token <YOUR_TOKEN>"
```

| Method | Endpoint | Scope | Description |
| --- | --- | --- | --- |
| `POST` | `/api/token/` | Public | Obtain DRF authentication token |
| `GET` | `/api/books/` | Authenticated | Paginated book catalog (`?q=`, `?category=`, `?available_only=1`) |
| `GET` | `/api/books/<id>/` | Authenticated | Book metadata, shelf location & average rating |
| `GET` | `/api/my-issues/` | Own Data | Paginated active/past loans (`?active_only=1`) |
| `GET` | `/api/my-reservations/` | Own Data | Paginated holds with live queue positions |
| `GET` | `/api/my-fines/` | Own Data | Paginated fine ledger + summary totals |

---

## Demo Accounts

Seeded by `python manage.py seed_demo` (or `seed_data`, configurable via `SEED_ADMIN_PASSWORD`, `SEED_LIBRARIAN_PASSWORD`, and `SEED_MEMBER_PASSWORD` in `.env`):

| Role | Username | Password | Pre-configured Demo State |
| --- | --- | --- | --- |
| **Admin** | `admin` | `admin123` | Superuser / Admin (`seed_demo`; or created via `createsuperuser`) |
| **Librarian** | `librarian` | `librarian123` | Staff circulation desk, catalog curation & shelf map |
| **Member (Premium)** | `member01` | `member123` | Premium plan (`7 books / 30d`), badges, reading goal, demo unpaid fine, Year in Review, Reading Twin |
| **Member (Basic / More)** | `member02`–`member20` | `member123` | Mix of Basic & Premium plans (`member20` seeded with an expired plan for expiry testing) |

> **Security Note:** Change default demo credentials and `SECRET_KEY` before exposing any deployment publicly.

---

## Project Structure

```text
.
├── .github/workflows/tests.yml    # GitHub Actions CI: Ruff lint, check, migrations check & tests
├── docs/                          # Documentation suite (ER diagram, architecture, features, user guide, banner)
├── build.sh                       # Render build script: pip install, collectstatic, migrate, optional seed_demo
├── render.yaml                    # Render Blueprint spec (free web service + PostgreSQL + /health/)
├── accounts/                      # Custom User, Basic/Premium plans, 2FA, ReadingGoal, Reading Twin, Year in Review, QR ID
├── analytics/                     # AuditLog, CommunityGoal, Bento dashboard, Live Activity Feed, Shelf Map, exports
├── api/                           # DRF REST API + drf-spectacular OpenAPI / Swagger UI
├── catalog/                       # Books, Categories, Reviews, Requests, Donations, Notes, Bulk Import, Labels PDF, seed_demo
├── chatbot/                       # Rule-based + difflib floating library assistant + optional Claude fallback
├── circulation/                   # Atomic Issue/Return/Renew, Demo UPI Pay + Receipt PDF, Holds, Rooms, Blind Date, Capsules
├── config/                        # Settings (.env), security/upload middleware, rate limiting, cache invalidation, PWA routes
├── locale/                        # Compiled English & Hindi i18n message catalogs
├── static/                        # Living Archive CSS tokens (theme.css), GPU motion (motion.js), PWA manifest & icons
├── templates/                     # Semantic Living Archive templates across all apps + emails + offline PWA
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE                        # MIT License
├── Dockerfile
├── docker-compose.yml
├── entrypoint.sh
├── manage.py
├── requirements.txt
└── ruff.toml                      # Linter & import sorting rules
```

---

## Roadmap

- [x] Core Auth, Roles, Catalog, Circulation, Reservations, Analytics & Badges
- [x] Living Archive UI Redesign, Staff Drawer Sidebar, Member My Shelf & `Ctrl+K` Command Palette
- [x] Unique Features (Book Passport, Pass-It-On Notes, Blind Date, Time Capsules, Reading Twin, Shelf Map, Ask This Book)
- [x] Bulk CSV/Excel Import, Printable QR/ISBN Label PDFs, Membership Plans, UPI Fine Pay Demo & Year in Review PNG
- [x] GitHub Actions CI, Ruff Linting, Service Type Hints & Full Documentation Suite
- [ ] Optional PostgreSQL / Celery async worker profile for multi-campus deployments
- [ ] Automated screenshot capture pipeline populating `docs/screenshots/`

---

## Contributing

Contributions, bug reports, and pull requests are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR and ensure `ruff check .`, `python manage.py check`, and `python manage.py test -v 2` pass cleanly.

## License

Licensed under the **MIT License** — see [LICENSE](LICENSE) for full terms.
