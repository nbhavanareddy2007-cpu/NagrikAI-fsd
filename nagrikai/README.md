# NagrikAI — Python FastAPI + Vanilla HTML/CSS/JS + Tailwind CSS

NagrikAI helps Indian citizens understand official government notices, utility bills, tax intimations, and certificates in **English, Kannada, Malayalam, Telugu, and Tamil**, verify official state/central portals, listen to voice explanations via Web Speech API, and schedule IST (`Asia/Kolkata`) deadline reminders.

This `nagrikai/` directory contains the complete migrated codebase (`nagrikai/frontend` + `nagrikai/backend`), isolated from the legacy root Node/React project.

---

## Final Migration Checklist (All 14 Requirements)

1. **Isolated Development Database (`nagrikai_dev`)**: Configured via `MONGODB_DB_NAME=nagrikai_dev` in `.env.example`, `config.py`, and `render.yaml` so production databases are never modified during development.
2. **Email Verification & Recovery**: `email_verifications` stores expiring, hashed one-time codes for account verification and password recovery; codes expire after 15 minutes and are limited to five attempts.
3. **Modular Non-Mandatory OCR**: `backend/app/services/ocr_service.py` uses **PyMuPDF (`fitz`)** in-memory for PDFs and routes scanned PDFs/images through `OCR_PROVIDER` (`auto` -> `gemini_vision` / `google_cloud_vision` / optional lazy-imported `tesseract`). Tesseract is strictly optional.
4. **Modular AI Providers (`gemini` Primary, `openai` Optional)**: `backend/app/services/llm_provider.py` keeps Gemini as primary and OpenAI as an optional alternative, raising explicit configuration errors rather than assuming keys or models.
5. **Citizen Account Security**: Email verification is required before login, password recovery uses a one-time email code, and authentication codes are time-limited and attempt-limited.
6. **Notification Preferences**: Reminder email and in-app alerts are enabled by default; browser push is opt-in. In-app alerts can be read or dismissed in the notification center.
7. **Browser Push & Retry Safety**: VAPID-configured Web Push subscriptions are stored per user/device; expired subscriptions are removed and failed channel deliveries retry without repeating channels already delivered.
8. **Zero Raw Document Retention (Privacy Guarantee)**: Uploaded PDF/image bytes are processed strictly in-memory (`del file_bytes` after extraction) and raw OCR text is never persisted to `document_analyses`.
9. **Browser Web Speech API Voice Assistant**: `frontend/js/components/voiceAssistant.js` implements automatic playback on every classification result, **Play**, **Pause**, **Resume**, **Stop Voice**, **Replay**, **Volume**, and voice/text Q&A. If an Indic browser voice (`kn-IN`, `ml-IN`, `te-IN`, `ta-IN`) is missing on the device, it safely shows a notice and displays the full spoken explanation script without crashing.
10. **Future Server-Side TTS Architecture Hook**: Includes `POST /api/tts/speak` (`routes/tts.py`), `TTS_PROVIDER` config (`browser_web_speech` default), and `api.speakText()` hook in `voiceAssistant.js` ready for future server audio synthesis.
11. **Verified Government Dataset Allowlist**: `government_source_service.py` validates every returned portal and scheme URL against the loaded `official_sources.json` (22 portals) and `government_schemes.json` (7 schemes) allowlists—never inventing URLs, deadlines, or eligibility criteria.
12. **Configurable Frontend API Base URL**: `frontend/js/config.js` resolves `window.NAGRIKAI_CONFIG.API_BASE_URL`, `<meta name="nagrikai-api-base">`, `?api=` query param (localhost only), or defaults to `http://localhost:8000` locally.
13. **Complete Documentation & Config**: Includes `.env.example`, `requirements.txt`, `.gitignore`, `render.yaml`, `vercel.json`, API documentation, and deployment instructions.
14. **Non-Destructive Isolation**: All legacy files outside `nagrikai/` remain untouched.

---

## Project Structure

```text
nagrikai/
├── .gitignore
├── README.md
├── backend/
│   ├── .env.example
│   ├── render.yaml
│   ├── requirements.txt
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── config.py
│       ├── database.py
│       ├── data/
│       │   ├── government_schemes.json
│       │   └── official_sources.json
│       ├── models/
│       │   ├── __init__.py
│       │   └── domain.py
│       ├── routes/
│       │   ├── __init__.py
│       │   ├── auth.py
│       │   ├── documents.py
│       │   ├── official_sources.py
│       │   ├── reminders.py
│       │   ├── system.py
│       │   ├── tts.py
│       │   └── users.py
│       ├── schemas/
│       │   ├── __init__.py
│       │   ├── auth.py
│       │   ├── document.py
│       │   └── reminder.py
│       ├── services/
│       │   ├── __init__.py
│       │   ├── ai_service.py
│       │   ├── email_service.py
│       │   ├── government_source_service.py
│       │   ├── llm_provider.py
│       │   ├── ocr_service.py
│       │   ├── push_service.py
│       │   ├── reminder_service.py
│       │   ├── security.py
│       │   └── translation_service.py
│       └── utils/
│           ├── __init__.py
│           ├── date_parser.py
│           └── text_metrics.py
└── frontend/
    ├── index.html
    ├── service-worker.js
    ├── vercel.json
    ├── css/
    │   └── styles.css
    └── js/
        ├── api.js
        ├── browserPush.js
        ├── config.js
        ├── i18n.js
        ├── main.js
        ├── state.js
        ├── utils/
        │   └── dom.js
        └── components/
            ├── analysisResult.js
            ├── auth.js
            ├── dashboard.js
            ├── landing.js
            └── voiceAssistant.js
```

---

## Local Development Setup (VS Code)

### 1. Backend (Python 3.11+ & FastAPI)

Open a terminal inside `nagrikai/backend`:

```bash
cd nagrikai/backend
python -m venv .venv
```

Activate the virtual environment:
- **Windows (PowerShell):** `.venv\Scripts\Activate.ps1`
- **macOS / Linux:** `source .venv/bin/activate`

Install dependencies and configure `.env`:

```bash
pip install -r requirements.txt
cp .env.example .env
```

Edit `nagrikai/backend/.env` and provide at minimum:
- `MONGODB_URI` (your MongoDB Atlas connection string)
- `MONGODB_DB_NAME=nagrikai_dev`
- `JWT_SECRET` (random 32+ character secret)
- `GEMINI_API_KEY` (when `LLM_PROVIDER=gemini`) or `OPENAI_API_KEY` (when `LLM_PROVIDER=openai`)
- `SMTP_HOST`, `SMTP_USER`, `SMTP_PASS` (required for email verification and password recovery)

Browser push is optional. To enable it, generate a VAPID key pair with Web Push tooling and configure `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT` in the backend environment. Keep the private key secret; do not commit it. The Profile page clearly reports when push is unavailable. Browsers require HTTPS for push, except on localhost.

Start the FastAPI backend:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Interactive Swagger docs are available at `http://localhost:8000/docs`.

> **Note:** If `MONGODB_URI` is left blank or points to the placeholder template, the backend automatically uses an isolated local JSON persistence store under `nagrikai/backend/nagrikai_dev_store/` so local tests do not touch production databases. With `APP_ENV=production` the backend refuses to start without a working `MONGODB_URI` and a `JWT_SECRET`, so a production deploy can never silently fall back to that local file.

### 2. Frontend (HTML + Tailwind CSS + Vanilla ES Modules)

Serve `nagrikai/frontend` via any static HTTP server (so ES modules load cleanly without `file://` CORS issues):

```bash
cd nagrikai/frontend
python -m http.server 5500
```

Or use the **Live Server** extension in VS Code on `nagrikai/frontend/index.html` (port `5500`).

Open `http://localhost:5500` in your browser. On `localhost`/`127.0.0.1`, `frontend/js/config.js` automatically targets `http://localhost:8000`.

---

## REST API Documentation

All endpoints return JSON (`{"error": "...", "detail": ...}` on errors). Protected routes require `Authorization: Bearer <jwt_token>`.

| Method | Endpoint | Auth | Description |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/health` | No | Health check (`{"status": "ok", "service": "nagrikai-fastapi"}`) |
| `GET` | `/api/system/status` | No | Active DB mode, SMTP/push configuration status, public VAPID key, and modular provider flags |
| `POST` | `/api/auth/register` | No | Register an unverified user and email a verification code |
| `POST` | `/api/auth/verify-email` | No | Verify an email code and return a JWT |
| `POST` | `/api/auth/resend-verification` | No | Resend an email verification code (rate-limited) |
| `POST` | `/api/auth/login` | No | Login with email/password; returns JWT + user profile |
| `POST` | `/api/auth/request-password-reset` | No | Request a one-time password reset code |
| `POST` | `/api/auth/reset-password` | No | Reset password using the emailed code |
| `GET` | `/api/users/me` | Yes | Fetch authenticated user profile |
| `PUT` | `/api/users/me` | Yes | Update `full_name` and `preferred_state` |
| `PUT` | `/api/users/me/language` | Yes | Update `preferred_language` (`English`, `Kannada`, `Malayalam`, `Telugu`, `Tamil`) |
| `PUT` | `/api/users/me/notification-preferences` | Yes | Update in-app, email, and browser-push reminder channels |
| `POST` | `/api/users/me/push-subscriptions` | Yes | Save the current browser's Web Push subscription |
| `DELETE` | `/api/users/me/push-subscriptions` | Yes | Remove the current browser's Web Push subscription |
| `PUT` | `/api/users/me/password` | Yes | Change password after verifying `current_password` |
| `POST` | `/api/documents/analyze` | Yes | `multipart/form-data` (`file`, `selected_state`, `language`, `confirm_detected_state`); runs in-memory PyMuPDF/OCR + classification and deadline analysis; reminders require explicit user creation |
| `GET` | `/api/analyses` | Yes | List user's saved structured analysis records (no raw files/OCR text) |
| `GET` | `/api/analyses/{analysis_id}` | Yes | Fetch analysis (optional `?language=` auto-translates) |
| `POST` | `/api/analyses/{analysis_id}/translate` | Yes | Translate an existing analysis into target language |
| `POST` | `/api/analyses/{analysis_id}/ask` | Yes | Contextual Q&A grounded strictly in saved structured analysis |
| `DELETE` | `/api/analyses/{analysis_id}` | Yes | Delete an analysis from History |
| `GET` | `/api/reminders` | Yes | List user reminders + notification channel delivery logs |
| `GET` | `/api/notifications` | Yes | List in-app reminder alerts and unread count |
| `PATCH` | `/api/notifications/{notification_id}/read` | Yes | Mark one notification as read |
| `PATCH` | `/api/notifications/read-all` | Yes | Mark all notifications as read |
| `POST` | `/api/reminders` | Yes | Create IST reminder (`same_day`, `one_day_before`, `three_days_before`, `seven_days_before`, `custom`) |
| `PUT` | `/api/reminders/{reminder_id}` | Yes | Update reminder fields and reschedule notification time |
| `PATCH` | `/api/reminders/{reminder_id}/complete` | Yes | Toggle reminder status between `upcoming` and `completed` |
| `DELETE` | `/api/reminders/{reminder_id}` | Yes | Delete reminder |
| `GET` | `/api/official-sources` | No | Filter verified government portals by `?state=` and `?q=` |
| `GET` | `/api/official-sources/match` | No | Match verified portals for document attributes |
| `GET` | `/api/government-schemes` | No | List verified government schemes by `?state=` |
| `POST` | `/api/tts/speak` | Yes | Extensible server-side TTS hook (returns `501` while `TTS_PROVIDER=browser_web_speech`) |

Reminder channel outcomes are recorded independently. Failed email or push channels are retried by the scheduler; completed channels are not resent, and expired push subscriptions are removed.

---

## Deployment Instructions (Vercel + Render / Railway)

### Backend on Render (using `nagrikai/backend/render.yaml`) or Railway
1. Connect your GitHub repository to Render/Railway with **Root Directory** set to `nagrikai/backend` (or adjust `render.yaml` `rootDir`).
2. **Build Command**: `pip install -r requirements.txt`
3. **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Configure environment variables:
   - `MONGODB_URI`, `MONGODB_DB_NAME=nagrikai_dev` (or production DB name once ready)
   - `JWT_SECRET`
   - `LLM_PROVIDER=gemini` & `GEMINI_API_KEY` (and optionally `OPENAI_API_KEY`)
   - `OCR_PROVIDER=auto`
   - `CORS_ORIGINS=https://your-nagrikai-app.vercel.app`
   - `SMTP_*` credentials are required for new account verification and password recovery; they also enable live deadline reminder emails.
   - To enable browser push, set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT`; keep the private key in the hosting provider's secret environment configuration.

### Frontend on Vercel (`nagrikai/frontend`)
1. Point `<meta name="nagrikai-api-base" content="https://your-backend.onrender.com" />` in `nagrikai/frontend/index.html` to your deployed FastAPI URL.
2. Deploy `nagrikai/frontend` on Vercel (Framework Preset: **Other**, Build Command: none, Output Directory: `.`).
3. `nagrikai/frontend/vercel.json` handles SPA routing and security headers.

---

## Testing & Verification Status

### Verified in Workspace
- **Python unit tests**: 27 tests pass for deadline parsing/validation, authentication codes, notification preferences, browser-push endpoint safety, expired subscriptions, retry/idempotency behavior, and notification listing.
- **Python compilation**: `compileall` succeeds for backend app and tests.
- **Frontend checks**: Changed ES modules pass Node syntax checks; classification speech content, auth form rendering, translation-key coverage, and concurrent workspace-refresh coalescing were exercised.

### Not Yet Runtime-Tested (Requires Local/Cloud Environment with Dependencies & Keys)
1. FastAPI startup against a configured production-like environment.
2. MongoDB Atlas connection (`nagrikai_dev`) and database index creation.
3. Real document OCR and live Gemini/OpenAI analysis, translation, and Q&A.
4. SMTP delivery for account verification, password recovery, and reminder alerts.
5. End-to-end browser push delivery using deployment VAPID keys and browser permission.
6. End-to-end browser testing, including Web Speech API behavior and autoplay permissions across English and Indic voices.
