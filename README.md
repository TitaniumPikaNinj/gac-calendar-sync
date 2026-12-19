# GAC Calendar Sync (Self-Hosted Web App)

Containerized FastAPI web application for parsing church schedule Excel (`.xlsx`) workbooks, previewing/resolving Google Calendar overlap conflicts (`Plan` -> `Dry Run` -> `Apply`), and syncing events into dedicated Google Calendars using OAuth2 Authorization Code Flow.

## Architecture & Routing Rules

- **Backend:** FastAPI (`app/main.py`) with headless parsing, month filtering, and half-open overlap logic decoupled into `app/engine.py`.
- **Strict Calendar Mapping:** Every service category (`English`, `Vietnamese`, `Joint`, `CẦU NGUYỆN`) **must** map to its own Google Calendar ID via environment variables. Fallback to `primary` is explicitly disabled.
- **Workflow:** Upload `.xlsx` -> **Plan & Check Overlaps** -> **Dry Run Apply** (`WOULD_OVERWRITE` / `WOULD_INSERT` / `SKIPPED`) -> **Apply Changes** (`OVERWRITTEN` / `INSERTED` / `SKIPPED`).
- **Timezone:** Calendar event windows are evaluated and written in `America/Los_Angeles`.

## Prerequisites

1. **Google Cloud OAuth Client (Web application):**
   - Enable the **Google Calendar API**.
   - Create an OAuth 2.0 **Web application** client.
   - Add `http://localhost:8000/auth/callback` (or your self-hosted callback URL) under **Authorized redirect URIs**.
   - If the OAuth consent screen is in **Testing** mode, add the operator’s Google account under **Test users**.
2. **Four Target Google Calendars:** Create/share the calendars for English, Vietnamese, Joint, and Prayer (`CẦU NGUYỆN`) and copy their Calendar IDs.
3. **Docker & Docker Compose** (for hosting) and **Python 3.12+** (optional, for running `pytest` locally).

## Environment Setup

Copy your env template to `.env` (never commit `.env`):

```env
# Session signing secret (generate a fresh one per deployment)
SESSION_SECRET=replace-with-64-hex-chars

# Google OAuth2 Web Client
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
GOOGLE_REDIRECT_URI=http://localhost:8000/auth/callback

# Required unique Google Calendar IDs (no "primary" fallback)
CALENDAR_ID_ENGLISH=your-english-calendar-id@group.calendar.google.com
CALENDAR_ID_VIETNAMESE=your-vietnamese-calendar-id@group.calendar.google.com
CALENDAR_ID_JOINT=your-joint-calendar-id@group.calendar.google.com
CALENDAR_ID_PRAYER=your-prayer-calendar-id@group.calendar.google.com

# Optional timezone override
TZ=America/Los_Angeles