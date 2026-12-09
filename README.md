# LibraryHub — Library Management System

A full-featured Django Library Management System (**The Reading Room**) with role-based access control, optional TOTP two-factor authentication, Open Library ISBN auto-fill, natural-language smart & voice search, QR membership cards, transactional book circulation, study room booking, book donations with reward points, reservation queues, in-app & email notifications, demand prediction & analytics dashboards, CSV/Excel/PDF exports, multilingual English/Hindi UI, PWA offline support, accessibility mode, a library assistant chatbot, a documented DRF REST API, and Docker deployment.

---

## Features

### Authentication, Roles & Two-Factor Security (`accounts`)
- Custom `User` model (`AUTH_USER_MODEL = "accounts.User"`) with `admin`, `librarian`, and `member` roles.
- Self-service member registration, login, POST logout, phone editing, password change, and role-based home redirection.
- **Two-Factor Authentication (2FA)**: optional per-user TOTP setup with QR code (`pyotp` + `qrcode`), manual secret, 8 single-use hashed backup codes, and configurable admin enforcement (`REQUIRE_ADMIN_2FA`).
- Role-enforced decorators and CBV mixins (`@staff_required`, `@admin_required`, `StaffRequiredMixin`, `AdminRequiredMixin`, `MemberRequiredMixin`).
- Responsive Bootstrap 5 navbar tailored per role, **English / Hindi** language switcher (`i18n`), **Midnight Library** dark mode toggle (`data-bs-theme`), and **Accessibility Mode** (high contrast, larger text, Atkinson Hyperlegible / dyslexia-friendly font, reduced motion).

### Catalog, Discovery, Reviews, Requests & Donations (`catalog`)
- Paginated book grid (12 per page) with curated **"Popular this month"** & **"New arrivals"** shelves, **Open Library** covers with designed CSS fallback covers, availability stamps, and sorting.
- **Smart Search & Voice Search**: natural-language synonym/modifier matching (`"short sci-fi books about space"`) with explanation chips and browser Web Speech API microphone input.
- Book detail view with shelf location, copy availability progress bar, borrower-only **1–5 star reviews & rating breakdown**, **"Readers also borrowed"** co-occurrence recommendations, and staff review moderation.
- **Book Requests**: members request new titles (`BookRequest`) and receive notifications on staff approval/rejection.
- **Book Donations & Top Donors**: members donate books (`Like New` 50 pts / `Good` 35 pts / `Fair` 20 pts); admin approval adds the book or increments existing catalog copies, updates `reward_points` on member profiles, and populates the **Top Donors** leaderboard.
- **ISBN Auto-Fill**: "Fetch details" button queries Open Library API via Django backend JSON endpoint with graceful error handling.

### Member Management & QR Library Card (`accounts`)
- Staff member directory with search (name, email, `member_code`), active/inactive filtering, and pagination.
- Automatic sequential yearly `member_code` generation (`LIB-YYYY-0001`).
- Member profile page with **Reading History Timeline** grouped by month, earned **achievement badges** (*Bookworm*, *Early Bird*, *Explorer*), **yearly reading goal** progress ring, and donation **reward points**.
- Printable vintage **QR Library Card** (`qrcode` + `Pillow`) with `@media print` CSS.

### Circulation, Reservations & Study Rooms (`circulation`)
- Transactional (`transaction.atomic()`) issue, return, renewal, and **Lost / Damaged** workflows (`circulation/services.py`), with live member/book search and **camera QR/ISBN barcode scanner** (`html5-qrcode`).
- Enforces max 3 active issues per member, active membership, stock availability, and no duplicate active holds.
- Tiered overdue fine calculation (`Rs 2/day` for days 1–7, `Rs 5/day` after, capped at `Rs 200`), fine payment tracking, and admin-only fine waiving.
- FIFO **Reservation Queue** on out-of-stock books with live queue position (`"You are #2 in the queue"`), pickup notifications on return, 48-hour expiry (`python manage.py expire_reservations`), **Wishlist** alerts, and due-date email/weekly reminders (`send_due_reminders`, `send_weekly_summary`).
- **Study Room Booking**: admin-managed rooms and member weekly availability grid with atomic double-booking prevention and a 2-hour maximum per slot.

### Analytics, Demand Prediction, Chatbot, REST API & PWA (`analytics`, `chatbot`, `api`)
- Admin & Librarian dashboard with 5 stat cards + sparklines, **Needs Attention** alerts, **Chart.js** graphs (issues per month, top categories, most borrowed, **Rising Categories** 30-day growth comparison), **Suggested Purchases** list, **Leaderboards** (*Punctual Readers*, *Top Readers*, *Top Donors*), **Inventory Health**, and 18-week **issue heatmap**.
- Searchable **AuditLog** (`admin` only) plus **CSV, Excel (`.xlsx`), and PDF** exports (`openpyxl` + `reportlab`).
- Floating **Library Assistant Chatbot** (`chatbot`) with rule-based intent matching, `difflib` fuzzy book lookup, quick replies, and optional `ANTHROPIC_API_KEY` fallback.
- Read-only **DRF REST API** with Token/Session auth and interactive Swagger docs at `/api/docs/`.
- Installable **PWA** (`manifest.json`, service worker caching, and offline fallback page).

---

## Tech Stack

- **Backend:** Python 3.12, Django (`6.x`), Django REST Framework, `drf-spectacular`, SQLite, Gunicorn, WhiteNoise
- **Frontend:** Django Templates, Bootstrap 5 (CDN), Bootstrap Icons (CDN), Chart.js (CDN), `html5-qrcode` (CDN), Google Fonts (`Fraunces`, `DM Sans`, `JetBrains Mono`, `Atkinson Hyperlegible`), PWA Service Worker
- **Security & Utilities:** `pyotp` (TOTP 2FA), `python-dotenv` (`.env` configuration), `qrcode` & `Pillow` (QR library card & 2FA QR codes), `openpyxl` (Excel `.xlsx` export), `reportlab` (PDF export), `requests` (Open Library API & optional Claude chatbot fallback)

---

## Screenshots

**"The Reading Room" Design System** — warm cream **Paper** light theme (`#F7F1E5`, forest green `#1F4D3A`, brass `#B8860B`, terracotta `#C2562F`) and **Midnight Library** dark theme (`#14110E`) using `Fraunces`, `DM Sans`, and `JetBrains Mono`.

> Add captured PNGs to `docs/screenshots/` and link them here:
>
> | View | Description |
> | --- | --- |
> | **Sign In / Register** | Centered editorial auth card with custom open-book SVG mark, brass divider, and theme toggle. |
> | **Admin & Librarian Dashboard** | Time-of-day greeting, 5 stat cards with SVG sparklines, **Needs Attention** queue, Chart.js graphs, and 18-week issue heatmap. |
> | **Catalog & Shelves** | `"Find your next read"` search hero, scrollable category pill chips, `"Popular this month"` & `"New arrivals"` wooden-ledge shelves, and spine-shadow book cards with CSS generated covers. |
> | **Book Detail & Reviews** | 3D-angled cover stage, `"Find it"` shelf card, availability progress bar, star rating breakdown, borrower-only reviews, and related author/category shelves. |
> | **Two-Step Issue Desk** | Live member search (Step 1), live book search (Step 2), and sticky Checkout Summary card before confirming. |
> | **Vintage QR Library Card** | Cream ruled archival ID card with monospace member code, QR badge, and print stylesheet. |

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
   Copy `.env.example` to `.env` and set a strong `SECRET_KEY` (as well as `DEBUG` and `ALLOWED_HOSTS`):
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

9. **Optional: expire overdue 48-hour reservation holds & run tests**
   ```powershell
   python manage.py expire_reservations
   python manage.py test -v 2
   ```

---

## REST API & OpenAPI Docs

LibraryHub provides a read-only REST API powered by **Django REST Framework** and interactive Swagger documentation via **drf-spectacular**.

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

The repository includes a production-ready `Dockerfile` (Python 3.12 slim + Gunicorn + WhiteNoise static serving), `entrypoint.sh` (runs `migrate`, `collectstatic`, and optional `seed_data`), `docker-compose.yml`, and `.dockerignore`.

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
   Visit `http://localhost:8000/` (and `http://localhost:8000/api/docs/`).

---

## Default Login Credentials

After initial setup and `python manage.py seed_data`:

| Role | Username | Password | Notes |
| --- | --- | --- | --- |
| **Admin** | `admin` | `admin123` | Created during initial setup (`role=admin`, superuser) |
| **Librarian** | `librarian` | `librarian123` | Created by `seed_data` |
| **Member** | `member01` (`member01`–`member20`) | `member123` | Created by `seed_data` (`member01` includes badges & reading goal) |

> **Security Note**: Change all default credentials before deploying outside a local development environment.

---

## Project Structure

```text
.
├── accounts/                  # Custom User model, 2FA TOTP/backup codes, ReadingGoal, auth, permissions & QR card
│   ├── migrations/
│   ├── admin.py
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
├── analytics/                 # AuditLog, dashboard metrics, demand prediction, Chart.js JSON APIs, CSV/Excel/PDF reports
│   ├── migrations/
│   ├── admin.py
│   ├── exports.py
│   ├── management/commands/
│   │   └── send_weekly_summary.py
│   ├── models.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── catalog/                   # Category, Book, BookReview, BookRequest, BookDonation, smart search & recommendations
│   ├── management/commands/
│   │   └── seed_data.py
│   ├── migrations/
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
├── circulation/               # Issue, Reservation, Notification, Wishlist, Room/RoomBooking, commands
│   ├── management/commands/
│   │   ├── expire_reservations.py
│   │   └── send_due_reminders.py
│   ├── migrations/
│   ├── admin.py
│   ├── context_processors.py
│   ├── forms.py
│   ├── models.py
│   ├── room_services.py       # Study room weekly grid & conflict-free booking
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── config/                    # Project settings, root URLs, i18n, PWA manifest/sw routes, WSGI/ASGI
│   ├── settings.py
│   └── urls.py
├── locale/                    # English & Hindi translations (django.po / compiled django.mo)
├── static/                    # Reading Room CSS theme, manifest.json, PWA icons
├── templates/                 # Base layout, 403/404, PWA offline/sw, emails, chatbot & app templates
├── .dockerignore
├── .env.example               # Template for local environment variables
├── .gitignore                 # Excludes .venv, db.sqlite3, .env, media, caches
├── Dockerfile                 # Python slim + Gunicorn + WhiteNoise
├── docker-compose.yml
├── entrypoint.sh              # Runs migrate, collectstatic, optional seed_data
├── manage.py
├── requirements.txt
└── README.md
```
