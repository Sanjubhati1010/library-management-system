# User Guide

Step-by-step workflows for **Administrators**, **Librarians**, and **Members**.

---

## Administrator Guide

Administrators have full access across catalog curation, circulation, member administration, security, and system reporting.

1. **System & Security Setup**
   - Manage **Two-Factor Authentication** under **User Menu → Two-Factor Security** to scan your authenticator QR code and download single-use backup codes.
   - Review the immutable **Audit Logs** (`System → Audit Logs`) to trace book issues, returns, renewals, deletions, waived fines, lost/damaged incidents, and approved donations.
   - Run `python manage.py backup_db` on a daily cron/schedule to retain rotating SQLite backups (last 7 copies).

2. **Bulk Importing Books & Printing Labels**
   - Open **Catalog → Bulk Import** (`/catalog/import/`).
   - Download the **Sample CSV** or **Sample Excel (`.xlsx`)** template (`title, author, isbn, category, copies, shelf_location`).
   - Upload your file to inspect the row-by-row validation preview, fix any flagged errors if needed, and click **Confirm & Import Books**.
   - Open **Catalog → Barcode Labels** (`/catalog/labels/`) to select titles and generate an A4 3×6 PDF sticker sheet.

3. **Managing Membership Plans & Fines**
   - Visit **People → Members**, open any member profile, and use the **Membership Plan** panel to assign **Basic** (`3 books, 14 days`) or **Premium** (`7 books, 30 days`) and update the expiration date.
   - On **Circulation → Issue History**, waive eligible fines using **Waive Fine** (requires confirmation; recorded in `AuditLog`).

4. **Demand Prediction, Shelf Map & Exports**
   - Review **Insights → Dashboard** for **Rising Categories**, **Suggested Purchases**, and **Needs Attention**.
   - Inspect **Insights → Visual Shelf Map** (`30d` / `90d` toggle) to identify overused aisles vs. dormant shelves.
   - Check **Insights → Inventory Health** for unborrowed or low-stock titles, and export **CSV**, **Excel (`.xlsx`)**, or **PDF** reports from **Insights → Reports**.
   - Configure the monthly **Community Reading Goal** directly from the dashboard card, and manage **Study Rooms** from **Circulation → Study Rooms**.

---

## Librarian Guide

Librarians operate the daily circulation desk, catalog maintenance, and reader engagement workflows.

1. **Issuing & Returning Books**
   - Use **Circulation → Issue Book** to search by member name/code and book title/ISBN — or click **Scan** to use your camera on a member QR ID card or book ISBN barcode.
   - Review the live summary card (cover thumbnail, member plan quota, and calculated due date) and submit to stamp the due slip.
   - Use **Circulation → Return Book** to check in copies, preview/record overdue fines, and optionally capture a reader's anonymous Pass-It-On note.
   - For lost or damaged volumes, click **Mark Lost / Damaged** on an active loan to close it, apply replacement/damage fines, and update stock.

2. **Handling Holds, Reminders & Requests**
   - Visit **Circulation → Overdue Issues** and click **Send reminder** to push in-app overdue alerts to borrowers.
   - Moderate member **Book Requests** and **Book Donations** from **Catalog → Book Requests** and **Catalog → Book Donations**, awarding donation points upon approval.
   - Moderate reader reviews and Pass-It-On notes from **Catalog → Reviews** and book detail **Notes** tabs.

3. **Member Support**
   - Register or update members under **People → Members**, toggle `is_active_member`, or print a member's QR Library Card from their profile.
   - On a book's **Passport** tab, librarians can inspect full borrower names alongside days kept and return punctuality.

---

## Member Guide

Members use LibraryHub through the **"My Shelf"** home workspace, desktop top bar, and mobile bottom tab bar.

1. **Discovering & Borrowing Books**
   - Open **Browse Books** to filter by category chips, availability, or natural-language **Smart Search** (e.g., `"short sci-fi books about space"`), or tap the microphone button for **Voice Search**.
   - Open any title to inspect the 5-tab workspace: **Overview** (stock bar, `"You are here"` shelf mini-map, *"Readers also borrowed"*), **Passport**, **Reviews**, **Notes**, and **Ask this book** *(when enabled)*.
   - Tap **Reserve Book** on zero-copy titles to enter the FIFO queue and see your position (`#1 in queue`), or tap **Wishlist** to receive an alert when a copy returns.

2. **Fines, Payments & Year in Review**
   - Track active due slips, accrued fines, reservation positions, and study room slots on **My Shelf**.
   - Click **Pay Fine (Demo)** next to any unpaid fine on **My Shelf** or **My History** to preview the simulated UPI QR checkout, confirm demo payment, and download your **PDF Receipt**.
   - Visit **Explore → Year in Review** (or your User Menu) to view your reading stats (`books_read`, `favourite_category`, `longest_streak_days`, `top_badge`) and download a **1080×1350 PNG** summary card.

3. **Mystery Pick, Capsules, Reading Twin & Study Rooms**
   - **Mystery Pick**: Pick a genre and mood to receive a wrapped book hint card; unwrap it after checkout and rate the surprise after returning.
   - **Time Capsules**: Seal a message to yourself when returning a book and reopen it 6 months later.
   - **Reading Twin**: Opt in from **Explore → Reading Twin** with a nickname to discover anonymous literary matches once you have borrowed 5+ books.
   - **Study Rooms**: Book quiet study bays from **Explore → Study Rooms** (up to 2 hours per slot, zero double bookings).

---

## Useful CLI Management Commands

| Command | Purpose |
| --- | --- |
| `python manage.py seed_demo` | Reset and populate realistic demo data across all features (104 books, Basic/Premium members, unpaid demo fine, rooms, blind dates, capsules, live activity) |
| `python manage.py seed_data` | Seed clean core catalog (8 categories, 104 books, 20 members, issues, 150+ reviews) |
| `python manage.py expire_reservations` | Expire overdue 48h pickup holds and notify next waiting member |
| `python manage.py deliver_capsules` | Deliver mature 6-month Time Capsules via notifications/email |
| `python manage.py send_due_reminders` | Send due reminders 2 days prior and on due date |
| `python manage.py send_weekly_summary` | Email weekly circulation and unpaid fine metrics to admins |
| `python manage.py backup_db` | Backup SQLite DB while keeping the last 7 snapshots |
| `python manage.py generate_book_insights` | Pre-warm cached `BookInsight` AI cards (requires `ANTHROPIC_API_KEY`) |
