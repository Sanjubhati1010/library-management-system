# LibraryHub — The Living Archive Library Management System

A full-featured Django Library Management System styled as **The Living Archive** — a dark-first, tactile card-catalog archive with a collapsible staff sidebar and bento dashboard, a horizontal **"My Shelf"** member home and mobile bottom tab bar, a keyboard-navigable `Ctrl+K` Command Palette, a 5-tab Book Detail workspace, GPU-friendly motion (<400ms), role-based access control, optional TOTP two-factor authentication, Open Library ISBN auto-fill, natural-language smart & voice search, QR membership cards, transactional circulation, Book Passport, Pass-It-On Notes, Blind Date With a Book, Time Capsules, Reading Twin, Community Reading Goal, SVG Shelf Map Heatmap, AI "Ask this book" companion, a floating Library Assistant Chatbot, DRF REST API + Swagger docs, English/Hindi i18n, PWA support, and Docker deployment.

---

## Features

### Interface, Navigation & Motion System ("The Living Archive")
- **Dual Theme Palette**: **Archive Night** dark default (`#0F1115`, electric amber `#FFB020`, teal `#2DD4BF`, coral `#FF6B57`) and **Index Card** light theme (`#EFEAE0`, `#FBF8F1`, ink `#1B1A17`), using `Space Grotesk`, `Inter`, `IBM Plex Mono`, `Caveat` (for Pass-It-On Notes), and `Atkinson Hyperlegible` (Accessibility Mode).
- **Staff Left Sidebar & Bento Dashboard**: Collapsible card-catalog drawer sidebar (`Insights`, `Circulation`, `Catalog`, `People`, `System`), sticky topbar with breadcrumbs and global search, asymmetric 12-column Bento dashboard grid, and a **Live Activity Feed** card (`/analytics/api/activity-feed/`).
- **Member "My Shelf" Home & Mobile Bottom Tabs**: Horizontal scroll shelves (`Currently Reading` with stamped due-date slips, `Reserved`, `Wishlist`, `Mystery Pick`, `Reading Twin`, `Community Goal`, `Capsules`) plus a responsive mobile bottom tab bar (`Home`, `Discover`, `My Shelf`, `Alerts`, `Me`) with an Alerts drawer.
- **Command Palette (`Ctrl+K`)**: Role-scoped quick navigation, book search, member lookup (staff only), and quick actions via `/accounts/command-search/` with full keyboard navigation.
- **Tactile GPU Motion (<400ms)**: View Transitions API page turns (with CSS fallback), circulation **Stamp Slip** thumps (`ISSUED`, `RETURNED`, `RESERVED`, `PAID`), 3D book hover & hinged cover-open click animation, Blind Date kraft paper-tear unwrap, staggered shelf reveals, KPI count-ups, once-only Chart.js animations, index-card skeletons, and milestone confetti bursts — completely disabled under `prefers-reduced-motion` and the Accessibility Mode toggle.

### Core Modules (`accounts`, `catalog`, `circulation`, `analytics`)
- **Authentication, Roles & 2FA (`accounts`)**: Custom `User` model (`admin`, `librarian`, `member`), registration, role decorators/mixins, optional TOTP 2FA setup QR (`pyotp` + `qrcode`), 8 single-use backup codes, optional `REQUIRE_ADMIN_2FA`, English/Hindi `i18n`, Accessibility Mode, Reading History timeline, achievement badges (*Bookworm*, *Early Bird*, *Explorer*), yearly reading goal ring, and printable QR Library ID Card.
- **Catalog, Reviews, Requests & Donations (`catalog`)**: 12-per-page book grid, Open Library covers with CSS typographic fallback covers, Open Library ISBN auto-fill, category CRUD, borrower-only 1–5 star reviews + staff moderation, member `BookRequest` workflow, and `BookDonation` rewards (*Top Donors* leaderboard).
- **Circulation, Queues & Study Rooms (`circulation`)**: Atomic (`transaction.atomic()`) issue/return/renewal, tiered fines (`Rs 2/day` first 7 days, `Rs 5/day` after, capped at `Rs 200`), fine payment & admin waiving, **Lost / Damaged** workflow, live search + `html5-qrcode` camera scanner, FIFO reservation queues (`expire_reservations` command after 48h), wishlist alerts, due reminders (`send_due_reminders`), and conflict-free **Study Room** booking (max 2h/slot).
- **Analytics, Demand Prediction & Exports (`analytics`)**: KPI sparklines, Needs Attention queue, Chart.js visualizations (monthly issues, top categories, most borrowed, 30-day **Rising Categories**), Suggested Purchases, 18-week issue heatmap, Inventory Health report, admin-only searchable `AuditLog`, weekly email summary (`send_weekly_summary`), and **CSV, Excel (`.xlsx`), and PDF** exports.

### Smart & Unique Features (`U1–U4`, Chatbot & AI)
- **Smart Search, Voice Search & Recommendations**: Synonym/modifier query parsing (`"short sci-fi books about space"`) with match-reason chips, Web Speech API voice input, and `"Readers also borrowed"` co-occurrence recommendations.
- **Book Passport & Pass-It-On Notes**: 5-tab Book Detail workspace (`Overview`, `Passport`, `Reviews`, `Notes`, `Ask this book`) featuring volume lifetime travel logs (initials-only privacy for members, full names for staff) and anonymous handwritten reader notes with profanity check & staff moderation.
- **Blind Date With a Book ("Mystery Pick") & Time Capsules**: Genre/mood mystery match in brown kraft paper with 3 clue words, paper-tear reveal after checkout, surprise rating, and 6-month sealed future-self Time Capsules (`deliver_capsules` command).
- **Reading Twin (Opt-In) & Community Reading Goal**: Jaccard taste overlap shown strictly by user-chosen nickname, plus a library-wide monthly reading target with 25/50/75/100% milestone celebrations and `Community Reader` badges.
- **Visual Shelf Map & Heatmap**: SVG library floor plan by `Aisle N - Shelf X` with 30/90-day borrow heatmap, hover details, optimization suggestions, and Book Detail `"You are here -> Book"` mini-map.
- **Ask This Book (Claude AI Companion)**: Optional metadata-only `BookInsight` summary, target audience, 3 pre-reading discussion questions, daily per-member Q&A rate limiting (`BookQuestionLog`), and batch `generate_book_insights` command (auto-hidden when `ANTHROPIC_API_KEY` is unset).
- **Floating Assistant Chatbot (`chatbot`)**: Rule-based availability/loan/fine/author intent matcher using `difflib` fuzzy matching with optional `ANTHROPIC_API_KEY` fallback.
- **REST API & PWA (`api`, `pwa`)**: Read-only DRF endpoints with Token/Session auth + Swagger UI (`/api/docs/`) and OpenAPI schema (`/api/schema/`), installable `manifest.json`, service worker caching, and offline fallback (`/offline/`).

---

## Tech Stack

- **Backend:** Python 3.12, Django (`6.x`), Django REST Framework, `drf-spectacular`, SQLite, Gunicorn, WhiteNoise
- **Frontend:** Django Templates, Bootstrap 5 (CDN), Bootstrap Icons (CDN), Chart.js (CDN), `html5-qrcode` (CDN), View Transitions API + CSS/Canvas motion (`static/js/motion.js`), Google Fonts (`Space Grotesk`, `Inter`, `IBM Plex Mono`, `Caveat`, `Atkinson Hyperlegible`), PWA Service Worker
- **Security & Utilities:** `pyotp` (TOTP 2FA), `python-dotenv` (`.env` configuration), `qrcode` & `Pillow` (QR library card & 2FA QR), `openpyxl` (Excel `.xlsx`), `reportlab` (PDF), `requests` (Open Library & optional Anthropic Messages API)

---

## Screenshots

**"The Living Archive" Design System** — **Archive Night** dark default (`#0F1115`, `#171A21`, `#FFB020`, `#2DD4BF`, `#FF6B57`) and **Index Card** light mode (`#EFEAE0`, `#FBF8F1`, `#1B1A17`).

> Add captured PNGs to `docs/screenshots/` and link them here:
>
> | View | Description |
> | --- | --- |
> | **Sign In / Register** | Index-card auth panel with drawer catalog mark and `DUE 23 DEC` stamped slip specimen. |
> | **Staff Sidebar & Bento Dashboard** | Collapsible drawer-label left sidebar, breadcrumb + search topbar, bento grid charts, Live Activity Feed, and 18-week heatmap. |
> | **Member "My Shelf" Home & Bottom Bar** | Horizontal scroll shelves (*Currently Reading* with due slips, *Reserved*, *Wishlist*, *Mystery Pick*, *Reading Twin*, *Community Goal*, *Capsules*) plus mobile bottom tab bar. |
> | **5-Tab Book Detail & Shelf Mini-Map** | *Overview* (with `"You are here"` SVG mini-map), *Passport*, *Reviews*, *Notes* (`Caveat`), and *Ask this book* AI tab. |
> | **Command Palette (`Ctrl+K`) & Blind Date** | Keyboard-navigable archive switcher and kraft-paper Blind Date tear reveal. |

---

## Setup Steps

1. **Clone the repository**
   ```powershell
   git clone <your-repo-url>
   cd "libary management systems"
   ```

2. **Create and activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configure environment variables**
   Copy `.env.example` to `.env` and fill in `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, and any optional keys (`ANTHROPIC_API_KEY`, SMTP settings):
   ```powershell
   Copy-Item .env.example .env
   ```

5. **Run database migrations**
   ```powershell
   python manage.py migrate
   ```

6. **Seed sample data** *(8 categories, 104 books, 20 members, sample issues, and 150+ borrower reviews)*
   ```powershell
   python manage.py seed_data
   ```

7. **Create a superuser**
   ```powershell
   python manage.py createsuperuser
   ```

8. **Run the development server**
   ```powershell
   python manage.py runserver
   ```
   Visit `http://127.0.0.1:8000/`.

9. **Optional management commands & full test suite**
   ```powershell
   python manage.py expire_reservations
   python manage.py deliver_capsules
   python manage.py send_due_reminders
   python manage.py send_weekly_summary
   python manage.py generate_book_insights
   python manage.py test -v 2
   ```

---

## REST API & OpenAPI Docs

- **Swagger UI:** `http://127.0.0.1:8000/api/docs/`
- **OpenAPI Schema:** `http://127.0.0.1:8000/api/schema/`

### Authentication
Use your logged-in Django session or obtain a DRF Token via `POST /api/token/`:

```powershell
curl -X POST http://127.0.0.1:8000/api/token/ `
  -H "Content-Type: application/json" `
  -d '{"username":"member01","password":"member123"}'
```

Pass the token on subsequent requests:

```powershell
curl http://127.0.0.1:8000/api/books/?q=clean `
  -H "Authorization: Token <YOUR_TOKEN>"
```

### Endpoints

| Method | Endpoint | Access | Description |
| --- | --- | --- | --- |
| `POST` | `/api/token/` | Public | Exchange username/password for an API token |
| `GET` | `/api/books/` | Authenticated (Read-only) | Paginated catalog list with `?q=`, `?category=`, `?available_only=1` |
| `GET` | `/api/books/<id>/` | Authenticated (Read-only) | Single book detail with ratings and shelf location |
| `GET` | `/api/my-issues/` | Authenticated (Own data) | Paginated active/past loans (`?active_only=1`) |
| `GET` | `/api/my-reservations/` | Authenticated (Own data) | Paginated reservations with live queue position |
| `GET` | `/api/my-fines/` | Authenticated (Own data) | Paginated fine records plus `summary` totals |

---

## Docker Deployment (`docker compose up`)

The repository includes `Dockerfile` (Python 3.12 slim + Gunicorn + WhiteNoise static serving), `entrypoint.sh` (runs `migrate`, `collectstatic`, and optional `seed_data`), `docker-compose.yml`, and `.dockerignore`.

1. **Ensure `.env` exists**
   ```powershell
   Copy-Item .env.example .env
   ```
   Update `SECRET_KEY`, `DEBUG=False`, and `ALLOWED_HOSTS=localhost,127.0.0.1` as needed.

2. **Build and start the container**
   ```powershell
   docker compose up --build
   ```

3. **Optional: seed sample data on startup**
   ```powershell
   $env:RUN_SEED_DATA="true"; docker compose up --build
   ```
   Visit `http://localhost:8000/` and `http://localhost:8000/api/docs/`.

---

## Default Login Credentials

After initial setup and `python manage.py seed_data` (override via `SEED_LIBRARIAN_PASSWORD` / `SEED_MEMBER_PASSWORD` in `.env` if desired):

| Role | Username | Password | Notes |
| --- | --- | --- | --- |
| **Admin** | `admin` *(or your superuser)* | *(set during `createsuperuser`)* | Full admin desk, Audit Logs & Django Admin |
| **Librarian** | `librarian` | `librarian123` | Created by `seed_data` |
| **Member** | `member01` (`member01`–`member20`) | `member123` | Created by `seed_data` (`member01` includes badges & reading goal) |

> **Security Note**: Change all default credentials before deploying outside a local development environment.

---

## Project Structure

```text
.
├── accounts/                  # Custom User model, 2FA, ReadingGoal, Reading Twin, auth, QR card & Command Palette API
│   ├── migrations/            # 0001_initial .. 0004_user_reading_twin_*
│   ├── admin.py
│   ├── context_processors.py  # Breadcrumbs, active sidebar drawer group, one-time stamp slips
│   ├── forms.py
│   ├── middleware.py          # Optional REQUIRE_ADMIN_2FA enforcement
│   ├── models.py
│   ├── permissions.py         # Role decorators & CBV mixins
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── api/                       # DRF REST endpoints, serializers, read-only permissions, Swagger schema
│   ├── permissions.py
│   ├── serializers.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── analytics/                 # AuditLog, CommunityGoal, Bento metrics, Live Activity Feed, Shelf Map SVG, exports
│   ├── migrations/            # 0001_initial .. 0004_communitygoal
│   ├── management/commands/
│   │   └── send_weekly_summary.py
│   ├── admin.py
│   ├── exports.py
│   ├── models.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── catalog/                   # Category, Book, Reviews, Requests, Donations, BookNote, BookInsight (Claude AI), smart search
│   ├── management/commands/
│   │   ├── generate_book_insights.py
│   │   └── seed_data.py
│   ├── migrations/            # 0001_initial .. 0007_bookinsight_bookquestionlog
│   ├── ai_services.py
│   ├── admin.py
│   ├── forms.py
│   ├── models.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── chatbot/                   # Floating library assistant (rule-based + difflib + optional Claude fallback)
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── circulation/               # Issue, Reservation, Notification, Wishlist, Study Rooms, Blind Date, Time Capsules
│   ├── management/commands/
│   │   ├── deliver_capsules.py
│   │   ├── expire_reservations.py
│   │   └── send_due_reminders.py
│   ├── migrations/            # 0001_initial .. 0005_blinddatepick_timecapsule
│   ├── admin.py
│   ├── context_processors.py
│   ├── forms.py
│   ├── models.py
│   ├── room_services.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── config/                    # Project settings (.env loaded), root URLs, i18n, PWA manifest/sw routes, WSGI/ASGI
│   ├── settings.py
│   └── urls.py
├── locale/                    # English & Hindi translations (django.po / compiled django.mo)
├── static/
│   ├── css/theme.css          # "The Living Archive" tokens, components & GPU motion rules
│   ├── js/motion.js           # Staggered reveals, KPI count-up, cover open swing, page turns, confetti
│   ├── icons/                 # PWA app icons
│   └── manifest.json
├── templates/
│   ├── includes/              # _staff_sidebar, _member_nav, _header_controls, _command_palette, _empty_state
│   ├── accounts/              # Auth, My Shelf member home, Bento admin/librarian desks, directory, QR card
│   ├── analytics/             # Staff bento widgets, Chart.js scripts, Shelf Map, Reports, Audit Logs
│   ├── catalog/               # Catalog grid, 5-tab Book Detail, generated covers, Requests, Donations
│   ├── chatbot/               # Floating assistant widget
│   ├── circulation/           # Issue/Return scanner, Blind Date, Time Capsules, Study Rooms, Holds, Wishlist
│   ├── emails/                # Due reminder & weekly summary email templates
│   └── pwa/                   # Service worker & offline fallback page
├── .dockerignore
├── .env.example               # Template placeholders for all settings variables (no real secrets)
├── .gitignore                 # Excludes .venv, venv, __pycache__, *.pyc, db.sqlite3, media, .env, staticfiles, *.log
├── Dockerfile                 # Python 3.12 slim + Gunicorn + WhiteNoise
├── docker-compose.yml
├── entrypoint.sh              # Runs migrate, collectstatic, optional seed_data
├── manage.py
└── requirements.txt
