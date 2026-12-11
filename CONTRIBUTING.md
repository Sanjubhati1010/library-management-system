# Contributing to LibraryHub

Thank you for helping improve **LibraryHub — The Living Archive**!

## Getting Started

1. **Fork & clone** the repository:
   ```powershell
   git clone https://github.com/Sanjubhati1010/library-management-system.git
   cd "libary management systems"
   ```
2. **Set up your virtual environment & dependencies**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   pip install ruff
   Copy-Item .env.example .env
   ```
3. **Prepare the database**:
   ```powershell
   python manage.py migrate
   python manage.py seed_demo
   ```

## Coding Standards

- **Linting & Formatting**: All Python code must pass `ruff check .` with zero warnings using `ruff.toml`.
- **Service-Layer Architecture**: Keep business rules, transactions, and non-trivial queries in each app's `services.py` (with Python 3.12 type annotations and concise Google/PEP 257 docstrings), keeping views thin.
- **Query Performance & Privacy**: Use `select_related` / `prefetch_related` to avoid N+1 queries, and preserve member privacy (no exposing full names/emails to non-staff in shared views such as Book Passport, Pass-It-On Notes, Leaderboards, or Reading Twin).
- **Theme Consistency**: Match **The Living Archive** tokens in `static/css/theme.css` (`Archive Night` dark default + `Index Card` light theme) and support `prefers-reduced-motion`.
- **Tests**: Add or update Django tests for any new view, permission boundary, or service function.

## Pull Request Checklist

1. Run Django system checks and migration verification:
   ```powershell
   python manage.py check
   python manage.py makemigrations --check --dry-run
   ```
2. Run the linter:
   ```powershell
   ruff check .
   ```
3. Run the full test suite:
   ```powershell
   python manage.py test -v 2
   ```
4. Never commit `.env`, `db.sqlite3`, `.venv/`, `media/`, or secrets.
