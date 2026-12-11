# Feature Reference

Complete inventory of features implemented across **LibraryHub — The Living Archive**.

## 1. Visual System & Navigation ("The Living Archive")
- **Dual Theme Palette**: Dark-first **Archive Night** (`#0F1115`, electric amber `#FFB020`, teal `#2DD4BF`, coral `#FF6B57`) and light **Index Card** (`#EFEAE0`, `#FBF8F1`, ink `#1B1A17`), saved in `localStorage` via Bootstrap `data-bs-theme`.
- **Role-Tailored Navigation**:
  - **Staff**: Collapsible left card-catalog drawer sidebar (`Insights`, `Circulation`, `Catalog`, `People`, `System`) + sticky breadcrumb/search top bar.
  - **Members**: Clean desktop navbar + responsive mobile bottom tab bar (`Home`, `Discover`, `My Shelf`, `Alerts`, `Me`) with an Alerts drawer.
- **Command Palette (`Ctrl+K`)**: Keyboard-navigable archive switcher for pages, quick actions, catalog books, and (for staff) library members.
- **Accessibility & Onboarding**: Large-text / high-contrast / dyslexia-friendly (`Atkinson Hyperlegible`) / reduced-motion Accessibility Mode toggle, skip-to-content link, `aria-live` toasts, confirmation modals, 4-step first-time member tour, Help & FAQ page, and custom `403`, `404`, and `500` pages.
- **Multi-Language Support (i18n)**: Switchable **English (`en`)** and **Hindi (`hi`)** interface backed by compiled Django locale catalogs.

## 2. Accounts, Membership Plans & Security
- **Roles**: `Admin` (full privileges including audit logs, bulk import, member plans, fine waiving, room management), `Librarian` (circulation, catalog, member management, moderation, shelf map), and `Member` (discovery, reservations, history, personal tools).
- **Membership Plans**:
  - **Basic**: Up to **3 concurrent books**, **14-day** loan duration.
  - **Premium**: Up to **7 concurrent books**, **30-day** loan duration.
  - Expiry date tracking prevents checkout when expired until renewed by an admin.
- **Two-Factor Authentication (2FA)**: Optional TOTP authenticator setup with QR code, 8 SHA-256 hashed single-use backup codes, and configurable `REQUIRE_ADMIN_2FA` enforcement.
- **QR Library ID Card**: Vintage paper-styled printable ID card displaying member details, monospace `member_code` (`LIB-YYYY-XXXX`), and generated QR code.
- **Reading Profile**: Initials avatar, earned badges (*Bookworm*, *Early Bird*, *Explorer*, plus monthly *Community Reader*), circular yearly Reading Goal ring, and a monthly **Reading History Timeline**.
- **Year in Review**: Shareable reading digest per year (`books_read`, `pages_read`, `favourite_category`, `longest_streak_days`, `top_badge`, highlighted returns) with 1080×1350 PNG card export.

## 3. Catalog & Acquisitions
- **Catalog Browser**: 12-per-page grid with Open Library cover fetching + CSS/HTML typographic spine fallback covers, availability stamps, category pills, sorting, and `"Popular this month"` / `"New arrivals"` shelves.
- **Smart Search & Voice Input**: Synonym and attribute query parsing (e.g. `"short sci-fi books about space"` filters `pages < 250` + `Science`/`Fiction` match chips), plus Web Speech API microphone search.
- **Open Library ISBN Auto-Fill**: One-click ISBN metadata lookup (title, author, publisher, cover URL) with graceful offline/error handling.
- **Bulk Import (Admin)**: Two-step `.csv` / `.xlsx` import with row-by-row validation preview and downloadable sample templates.
- **Barcode & QR Labels PDF (Staff)**: Generates printable 3×6 A4 sticker sheets with book title, ISBN, shelf location, and QR code.
- **Borrower Reviews & Moderation**: Verified borrowers can leave one 1–5 star review per book with rating distribution bars; staff can moderate and hide/delete reviews.
- **Book Requests & Donations**: Members suggest acquisitions (`BookRequest`) and submit donations (`BookDonation`), earning condition-based reward points (`Like New`: +50, `Good`: +35, `Fair`: +20) and appearing on the *Top Donors* leaderboard.

## 4. Circulation, Billing & Study Rooms
- **Issue & Return Desk**: Live member & book search cards + `html5-qrcode` camera scanner supporting member QR cards and book ISBN barcodes.
- **Fine Engine & Payments**: Tiered fines (`Rs 2/day` for days 1–7, `Rs 5/day` after, capped at `Rs 200`), staff settle, admin waive, and **Online Fine Payment Demo** with a UPI-style QR checkout and printable **PDF Receipt**.
- **Lost / Damaged Workflow**: Staff mark active loans as `Lost` or `Damaged`, assess replacement/damage fines, optionally withdraw copies, record `AuditLog` entries, and review the **Lost & Damaged** report.
- **Reservations & Wishlists**: FIFO queues when `available_copies == 0` with live queue position (`#2 in queue`), automatic 48-hour hold notifications upon return (`expire_reservations`), cancellation promotion, and back-in-stock wishlist notifications.
- **Study Room Booking**: Conflict-free weekly slot scheduling capped at 2 hours per booking, plus admin room management.

## 5. Discovery & Community Features
- **Book Passport & Pass-It-On Notes**: 5-tab Book Detail workspace displaying lifetime loan journeys (reader initials for members, full names for staff) and anonymous handwritten reader notes (`Caveat`) with profanity filtering.
- **Blind Date With a Book**: Choose genre & mood to receive a brown-paper-wrapped mystery match with 3 clue words and page range, kraft paper-tear reveal animation after issue, and post-return surprise rating.
- **Time Capsules**: Leave a note to your future self upon returning a book, sealed for 6 months until unlocked by `deliver_capsules`.
- **Reading Twin (Opt-In)**: Privacy-preserving Jaccard similarity matching across borrowed books & categories for members with ≥ 5 books, displaying chosen nicknames only.
- **Community Reading Goal**: Monthly library-wide goal bar with 25/50/75/100% milestones, confetti bursts, and `Community Reader` achievement badges.
- **Visual Shelf Map & Heatmap**: Interactive SVG aisle/shelf floor plan with 30/90-day borrow intensity heatmaps, placement suggestions, and Book Detail `"You are here"` mini-map.

## 6. Analytics, AI, Chatbot, API & PWA
- **Bento Staff Dashboard**: KPI stat cards with sparklines, **Needs Attention** triage panel, **Live Activity Feed** polling every 20s, Chart.js analytics (monthly issues, top categories, most borrowed, rising categories growth %), **Suggested Purchases**, 18-week calendar heatmap, and **Inventory Health**.
- **Exports**: CSV, Excel (`.xlsx`), and PDF exports for overdue books, member history, and inventory.
- **Ask This Book (Claude AI)** & **Floating Chatbot**: Metadata-only cached AI insights (`BookInsight`) with daily rate limits (10 questions/member/day), plus rule-based + `difflib` assistant chatbot (with optional Claude API fallback).
- **REST API & PWA**: DRF token/session endpoints with Swagger UI (`/api/docs/`) and OpenAPI schema (`/api/schema/`), plus installable PWA manifest and versioned offline service worker.
