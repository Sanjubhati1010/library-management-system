# Changelog

All notable changes to **LibraryHub — The Living Archive** are documented in this file.

## [1.1.0] — 2026-12-11
### Added
- **GitHub Actions CI & Code Quality**: Added `.github/workflows/tests.yml` (Ruff lint check, `manage.py check`, `makemigrations --check --dry-run`, `manage.py test`), `ruff.toml`, `LICENSE` (MIT), `CONTRIBUTING.md`, `CHANGELOG.md`, and complete `docs/` (`er-diagram.md`, `architecture.md`, `features.md`, `user-guide.md`, `docs/screenshots/`).
- **Bulk Import & Printable Labels**: Two-step admin `.csv`/`.xlsx` catalog import with row-by-row validation preview and downloadable sample templates (`catalog/bulk_and_labels.py`), plus staff A4 3×6 QR/ISBN shelf label PDF export.
- **Membership Plans**: Added `Basic` (3 books, 14 days) and `Premium` (7 books, 30 days) plans with expiry enforcement in `circulation/services.py` and admin plan management.
- **Online Fine Payment Demo & PDF Receipt**: Added UPI-style Demo Mode fine payment checkout (`pay_fine_demo_view`) and downloadable PDF billing receipt (`fine_receipt_pdf_view`).
- **Live Activity Feed & Year in Review**: Upgraded Staff Dashboard activity feed with readable event sentences and 20s polling; added shareable Member **Year in Review** summary cards (`books_read`, `favourite_category`, `longest_streak_days`, `top_badge`) with 1080×1350 PNG export.
- **Demo Mode (`seed_demo`)**: Added `python manage.py seed_demo` to reset and populate complete realistic demo data across every feature.
- **Service Annotations & Lint Fixes**: Added Python 3.12 type annotations and docstrings across all service layers and fixed duplicate view/form definitions flagged by Ruff.

## [1.0.0] — Living Archive Release
### Added
- **The Living Archive Visual System**: Replaced prior theme with dark-first **Archive Night** / light **Index Card** themes, collapsible staff drawer sidebar, member **My Shelf** home + mobile bottom tab bar, `Ctrl+K` Command Palette, 5-tab Book Detail workspace, and `<400ms` GPU-friendly motion system (`static/js/motion.js`).
- **Unique Features**: Book Passport (staff full names / member initials privacy), Pass-It-On Notes, Blind Date With a Book, 6-month Time Capsules (`deliver_capsules`), opt-in Reading Twin, monthly Community Reading Goal, SVG Shelf Map Heatmap, and metadata-only Claude **"Ask this book"** (`generate_book_insights`).
- **Production Hardening & Performance**: `.env` security flags, login lockout after failed attempts, upload validation, UGC HTML sanitization, endpoint rate limits, local-memory/Redis caching with invalidation, compressed WhiteNoise static storage, gzip, `backup_db`, and versioned PWA service worker.
- **API, Chatbot, i18n, 2FA, Study Rooms & Donations**: DRF REST API + Swagger UI (`/api/docs/`), rule-based + fuzzy `difflib` chatbot, English/Hindi translations, TOTP 2FA with backup codes, conflict-free 2-hour Study Room booking, Book Requests, Donations, Docker deployment, Excel/PDF exports, due reminders, and weekly admin summary emails.
