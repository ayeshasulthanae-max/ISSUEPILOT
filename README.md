# IssuePilot — GitHub Issue Analysis and Automatic Classification Assistant

IssuePilot is a full-stack Flask dashboard that fetches real GitHub issues, classifies them with Google Gemini, and stores reusable analysis history in Supabase/PostgreSQL.

## Project structure

```text
backend/app.py       Flask REST API and integration services
frontend/            Responsive dashboard (HTML, CSS, JavaScript)
supabase/schema.sql  PostgreSQL tables, constraints, and indexes
.env.example         Server-side configuration template
```

## 1. Configure Supabase

1. Create a project at [supabase.com](https://supabase.com).
2. Open **SQL Editor**, paste the contents of `supabase/schema.sql`, and run it.
3. Copy the project URL and the **service role** key from Project Settings → API. The service role key is server-only and must never be placed in frontend code.

## 2. Configure API keys

Copy `.env.example` to `.env` and fill in:

```env
GITHUB_TOKEN=github_pat_...
GEMINI_API_KEY=...
GEMINI_MODEL=gemini-2.5-flash
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your_supabase_service_role_key
```

Create a GitHub fine-grained token with read access to repository metadata and issues. Create a Gemini API key in Google AI Studio. Keys are loaded only by the Flask process.

## 3. Run the backend

```powershell
py -m venv .venv
\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
py backend\app.py
```

The dashboard and API are then available at `http://localhost:5000`. The Flask server serves the frontend, so no separate frontend build is required.

## 4. Use the application

1. Open the dashboard.
2. Enter a public or token-accessible URL such as `https://github.com/psf/requests`.
3. Click **Connect repository**. Issue data is fetched from GitHub and upserted into Supabase.
4. Click **Analyse issue**. The issue is sent to Gemini and the structured result is saved in `issue_analysis`.
5. Use search, category, priority, and status filters; open **Analysis history** to review saved analyses.

## API endpoints

- `GET /api/health`
- `POST /api/repositories/connect` with `{ "url": "https://github.com/owner/repo" }`
- `GET /api/repositories/:id/issues`
- `POST /api/issues/:id/analyze`
- `GET /api/history`
- `GET /api/stats/:repository_id`

## Testing checklist

- `GET /api/health` returns `{ "status": "ok" }`.
- Invalid repository URLs show a validation message without a network call.
- A valid repository loads real issues and excludes pull requests.
- Analysing an issue creates or updates one `issue_analysis` row.
- Refreshing the page preserves data because repository and analysis state lives in Supabase.
- Missing keys and GitHub rate limits produce friendly error messages.

## Security notes

`.env` is ignored by Git. Do not commit it or expose `SUPABASE_KEY`, `GITHUB_TOKEN`, or `GEMINI_API_KEY` to browser JavaScript. For production, place Flask behind HTTPS and use a managed secret store.
