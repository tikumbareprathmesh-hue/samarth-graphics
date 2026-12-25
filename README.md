# Samarth Graphics

Bilingual (Marathi & English) online creative studio web platform specializing in **Digital Banner Designing**, **Custom Graphic Design**, and **Video Creation & Editing** (including **Bailgada Competition Videos**), built with Python Flask, Jinja2, SQLite3, and SQLAlchemy ORM.

> Samarth Graphics delivers finished digital design files and edited videos online. We do not provide physical printing or ship physical products.

---

## Technology Stack

- **Backend:** Python 3.14, Flask 3.0, Flask-SQLAlchemy 3.1, Flask-Migrate 4.0 (Alembic), Flask-WTF 1.2
- **Database:** SQLite3 (WAL mode, enforced foreign keys)
- **Frontend:** Semantic HTML5, CSS3 (self-hosted `Inter` & `Noto Sans Devanagari`), Vanilla JavaScript, Jinja2
- **Testing:** Pytest

---

## Project Folder Structure

```text
Samarth/
├── app/
│   ├── __init__.py          # create_app() factory
│   ├── cli.py               # CLI commands (init-db, db-status, seed-rbac, backup-db, create-superadmin)
│   ├── config.py            # Environment config classes & startup validation
│   ├── extensions.py        # SQLAlchemy, Migrate, CSRFProtect & SQLite pragmas
│   ├── logging_config.py    # UTC rotating file logging & secret redaction
│   ├── security.py          # Security HTTP response headers & CSP
│   ├── errors.py            # Centralized 400/403/404/413/429/500 error handlers
│   ├── models/              # Normalized SQLAlchemy models (RBAC, catalog, portfolio, likes, enquiries, CMS, audit)
│   ├── routes/              # Modular blueprints (main, services, portfolio, enquiries, media, seo, admin, api)
│   ├── services/            # Validation, RBAC seeding, SQLite backup, media processing & i18n helpers
│   ├── templates/           # Jinja2 public, admin, and error templates
│   └── static/              # CSS, JS, images & font assets
├── instance/                # Local SQLite database, backups & application logs (gitignored)
├── uploads/                 # Media storage directory outside static webroot (gitignored)
├── migrations/              # Alembic database migration scripts
├── tests/                   # Automated pytest test suite
├── .env.example             # Environment variable template
├── .gitignore               # Git exclusions
├── requirements.txt         # Pinned Python dependencies
├── run.py                   # Application entry point
└── README.md                # Project setup & developer documentation
```

---

## Windows PowerShell Setup

### 1. Create and Activate Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install Dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and set a strong `SECRET_KEY`:

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

### 4. Database Initialization, Migrations & RBAC Setup

```powershell
$env:FLASK_APP = "run.py"
flask init-db
flask db upgrade
flask seed-rbac
flask db-status
```

Create an integrity-verified online SQLite backup anytime:

```powershell
flask backup-db
```

### 5. Run the Application & Tests

```powershell
python run.py
```

Run the test suite:

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## Online Creative Studio & Content Management

- **Public Website (`/en/` & `/mr/`):** Showcases **Digital Banner Design** and **Video Creation & Editing** services, browsable work galleries (**Banner Designs**, **Graphic Designs**, **Video Creations**, **Bailgada Videos**), HTML5 & external video playback, visitor likes (`/api/posts/<id>/like`), and direct WhatsApp, phone, and enquiry contact options.
- **Admin Dashboard (`/admin/`):** Role-based studio panel featuring Dashboard, Banner Designs, Photos, Video Creations, Categories & Services, Enquiries, Website Content & SEO, and Business/Brand Settings, with EXIF-stripped image sanitization and streaming MP4/WebM/MOV uploads.
