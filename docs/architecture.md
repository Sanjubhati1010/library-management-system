# Architecture Overview

LibraryHub follows a **modular Django MVT + Service-Layer architecture** styled with the **Living Archive** design system. Business logic, database transactions, caching, and external integrations live inside dedicated `services.py` modules so views and API endpoints remain thin and predictable.

## High-Level Component Flow

```mermaid
flowchart LR
    Browser["Browser / Mobile PWA"] -->|"HTTPS / Session"| Django["Django WSGI (Gunicorn + WhiteNoise)"]
    ApiClient["API Client"] -->|"Token / Session Auth"| DRF["DRF API + drf-spectacular (/api/docs/)"]
    Django --> SecurityMW["Security Middleware (GZip, 2FA, Upload Check, Locale)"]
    SecurityMW --> Views["Thin Views & Permissions"]
    DRF --> Views
    Views --> Services["Domain Services (services.py / ai_services.py / room_services.py)"]
    Services --> Cache["Django Cache (LocMem / Redis)"]
    Services --> ORM["Django ORM (Atomic Transactions & Indexes)"]
    ORM --> DB["SQLite Database"]
    Services --> External["External APIs (Open Library ISBN, Optional Anthropic Claude)"]
    CLI["Management Commands"] --> Services
```

## Application Modules

| App | Responsibility | Key Modules |
| --- | --- | --- |
| `config` | Environment config (`.env`), security headers, caching invalidation, upload & rate-limit helpers, root routing, PWA manifest/SW | `settings.py`, `security.py`, `cache_utils.py`, `middleware.py`, `urls.py` |
| `accounts` | Custom `User` model (`admin`, `librarian`, `member`), Basic/Premium membership plans, TOTP 2FA + backup codes, QR library cards, `ReadingGoal`, `Reading Twin`, Command Palette JSON search, Year in Review PNG card | `models.py`, `permissions.py`, `middleware.py`, `year_review.py`, `views.py` |
| `catalog` | `Category`, `Book`, `BookReview`, `BookRequest`, `BookDonation`, `BookNote`, `BookInsight`, `BookQuestionLog`; natural-language smart search, co-occurrence recommendations, Book Passport, Bulk CSV/XLSX import, Barcode/QR PDF labels, Open Library lookup | `models.py`, `services.py`, `ai_services.py`, `bulk_and_labels.py`, `views.py` |
| `circulation` | Transactional `Issue`, `Reservation`, `Notification`, `Wishlist`, `Room`, `RoomBooking`, `BlindDatePick`, `TimeCapsule`; tiered fines, Demo UPI fine payment + PDF receipts | `models.py`, `services.py`, `room_services.py`, `views.py` |
| `analytics` | Staff bento metrics, Chart.js endpoints, 18-week heatmap, Live Activity Feed, `AuditLog`, `CommunityGoal`, Inventory Health, SVG Shelf Map, CSV/Excel/PDF exports | `models.py`, `services.py`, `exports.py`, `views.py` |
| `chatbot` | Rule-based + `difflib` fuzzy library assistant with strict caller-scoped data access and optional Claude API fallback | `services.py`, `views.py` |
| `api` | Read-only Django REST Framework API (`/api/books/`, `/api/my-issues/`, `/api/my-reservations/`, `/api/my-fines/`) + Swagger/OpenAPI schema | `serializers.py`, `permissions.py`, `views.py`, `urls.py` |

## Cross-Cutting Design Decisions

### 1. Transactional Circulation & Membership Plans
- `issue_book`, `return_book`, `renew_issue`, `waive_fine`, `report_lost_or_damaged`, `reserve_book`, and `cancel_reservation` execute inside `transaction.atomic()` with row-level locks (`select_for_update()`).
- Membership plans (`Basic`: 3 active loans / 14 days; `Premium`: 7 active loans / 30 days) and expiration checks (`is_membership_expired`) are enforced centrally in `circulation/services.py`.

### 2. Query Optimization & Caching
- List and dashboard paths use `select_related` / `prefetch_related` and conditional SQL annotations to avoid N+1 queries.
- Dashboard summaries, chart series, category filters, and shelf maps cache cleanly via `get_or_set_library_cache(...)` and invalidate automatically on circulation/catalog mutations via `invalidate_library_caches()`.
- Static assets are compressed and fingerprinted via WhiteNoise `CompressedManifestStaticFilesStorage` alongside `GZipMiddleware`.

### 3. Security & Privacy Boundaries
- Role checks use custom decorators/mixins (`@admin_required`, `@staff_required`, `AdminRequiredMixin`, `StaffRequiredMixin`).
- Production mode (`DEBUG=False`) activates HTTPS redirect, secure session/CSRF cookies, HSTS, `X-Frame-Options`, and `X-Content-Type-Options: nosniff`.
- Uploads are checked at middleware level (`UploadValidationMiddleware`) for real JPEG/PNG/WebP signatures (or `.csv`/`.xlsx` strictly on `/catalog/import/`).
- User-generated content is stripped/sanitized before storage, login endpoints enforce lockout after 5 failures, and public/member views (Book Passport, Pass-It-On Notes, Leaderboards, Reading Twin) mask other members' full names and emails.

### 4. Scheduled Operations (Management Commands)
- `expire_reservations`: Expires uncollected 48-hour pickup holds and notifies the next person in queue.
- `deliver_capsules`: Unlocks mature 6-month Time Capsules and creates member notifications/emails.
- `send_due_reminders`: Notifies and emails borrowers 2 days before due date and on due date.
- `send_weekly_summary`: Emails circulation and unpaid fine summaries to administrators.
- `backup_db`: Creates SQLite backups while rotating to retain the latest 7 snapshots.
- `generate_book_insights`: Pre-populates cached AI book insights (`BookInsight`) when `ANTHROPIC_API_KEY` is set.
- `seed_data` / `seed_demo`: Idempotently seeds realistic catalogs or full showcase demo data.
