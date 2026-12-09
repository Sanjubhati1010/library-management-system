# LibraryHub — Library Management System

A full-featured Django Library Management System with role-based access control, Open Library ISBN auto-fill, QR membership cards, transactional book circulation, reservation queues, in-app notifications, wishlists, analytics dashboards, CSV exports, audit logs, and gamified reading goals/badges.

---

## Features

### Authentication & Role-Based Access (`accounts`)
- Custom `User` model (`AUTH_USER_MODEL = "accounts.User"`) with `admin`, `librarian`, and `member` roles.
- Self-service member registration, login, POST logout, and role-based home redirection.
- Role-enforced decorators and CBV mixins (`@staff_required`, `@admin_required`, `StaffRequiredMixin`, `AdminRequiredMixin`, `MemberRequiredMixin`).
- Responsive Bootstrap 5 navbar tailored per role, flash messages, and persistent dark mode toggle (`localStorage` + `data-bs-theme`).

### Catalog & ISBN Auto-Fill (`catalog`)
- Paginated book grid (12 per page) with cover images, availability badges, and search/filters (title, author, ISBN, category, available only).
- Book detail view with shelf location, copy availability, and borrower-only **1–5 star reviews & ratings**.
- Staff-only Book & Category CRUD; prevents deleting books that have active issues and validates `available_copies <= total_copies`.
- **ISBN Auto-Fill**: "Fetch details" button queries Open Library API via Django backend JSON endpoint to populate title, author, publisher, and cover URL with graceful error handling.

### Member Management & QR Library Card (`accounts`)
- Staff member directory with search (name, email, `member_code`), active/inactive filtering, and pagination.
- Automatic sequential yearly `member_code` generation (`LIB-YYYY-0001`).
- Member profile page with borrowing history, earned **achievement badges** (*Bookworm*, *Early Bird*, *Explorer*), and **yearly reading goal** progress bar.
- Printable **QR Library Card** (`qrcode` + `Pillow`) styled like a physical ID badge with `@media print` CSS.
- Member self-service phone update and password change.

### Circulation, Fines, Reservations & Notifications (`circulation`)
- Transactional (`transaction.atomic()`) issue, return, and renewal services in `circulation/services.py`.
- Enforces max 3 active issues per member, active membership, stock availability, and no duplicate active holds.
- Tiered overdue fine calculation (`Rs 2/day` for days 1–7, `Rs 5/day` after, capped at `Rs 200`), fine payment tracking, and admin-only fine waiving.
- FIFO **Reservation Queue** on out-of-stock books with live queue position (`"You are #2 in the queue"`), automatic pickup notifications on return, 48-hour hold expiry via `python manage.py expire_reservations`, and **Wishlist** availability alerts.
- Navbar notification bell with unread counter and dropdown list.

### Analytics, Audit Logs & Reports (`analytics`)
- Admin & Librarian dashboard with stat cards (total books, total members, currently issued, overdue count, unpaid fines), **Chart.js** charts (issues per month line chart, top 5 categories doughnut chart, most borrowed horizontal bar chart), 18-week **issue activity calendar heatmap**, and **overdue alerts** with one-click reminder notifications.
- Searchable **AuditLog** (`admin` only) tracking every `issue`, `return`, `renew`, `book_delete`, and `fine_waive`.
- **CSV Reports**: Overdue Books, Member History, and Full Inventory (including never-borrowed books).

---

## Tech Stack

- **Backend:** Python, Django (`6.x`), SQLite
- **Frontend:** Django Templates, Bootstrap 5 (CDN), Bootstrap Icons (CDN), Chart.js (CDN), Google Fonts (`Fraunces`, `DM Sans`, `JetBrains Mono`)
- **Utilities & Integrations:** `python-dotenv` (`.env` configuration), `qrcode` & `Pillow` (QR membership card PNG generation), `requests` (Open Library API ISBN lookup)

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
├── accounts/                  # Custom User model, ReadingGoal, auth, permissions, member CRUD & QR card
│   ├── migrations/
│   ├── admin.py
│   ├── forms.py
│   ├── models.py
│   ├── permissions.py         # Role decorators & CBV mixins
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── analytics/                 # AuditLog, dashboard metrics, Chart.js JSON APIs, CSV reports
│   ├── migrations/
│   ├── admin.py
│   ├── models.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── catalog/                   # Category, Book, BookReview, ISBN lookup API, seed_data command
│   ├── management/commands/
│   │   └── seed_data.py
│   ├── migrations/
│   ├── admin.py
│   ├── forms.py
│   ├── models.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── circulation/               # Issue, Reservation, Notification, Wishlist, services & expiry command
│   ├── management/commands/
│   │   └── expire_reservations.py
│   ├── migrations/
│   ├── admin.py
│   ├── context_processors.py
│   ├── forms.py
│   ├── models.py
│   ├── services.py
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── config/                    # Project settings, root URLs, WSGI/ASGI
│   ├── settings.py
│   └── urls.py
├── static/css/theme.css       # Custom theme, dark mode variables, heatmap styles
├── templates/                 # Base layout, 403/404, and app templates
├── .env.example               # Template for local environment variables
├── .gitignore                 # Excludes .venv, db.sqlite3, .env, media, caches
├── manage.py
├── requirements.txt
└── README.md
```
