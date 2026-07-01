# AI Research Digest

Local Python script that reads Gmail messages from your **3.1: AI / Research** label, summarizes them with the OpenAI API, and writes one daily Markdown digest to `data/digests/`.

No web app, no vector DB, no agent framework — just Gmail → OpenAI → Markdown.

## What it does

1. Authenticates to Gmail (read-only OAuth).
2. Finds messages under your configured label from the last 24 hours (configurable).
3. Skips messages already stored in local SQLite.
4. Summarizes each new email into structured JSON.
5. Builds one personalized daily Markdown digest.
6. Saves `data/digests/YYYY-MM-DD-ai-research-digest.md`.

## Project structure

```
ai_research_digest/
├── main.py                 # CLI entry point
├── src/
│   ├── gmail_client.py     # OAuth + fetch + body extraction
│   ├── openai_digest.py    # Per-email summary + daily digest
│   ├── storage.py          # SQLite deduplication
│   └── markdown_writer.py  # Save digest file
├── data/
│   ├── digests/            # Output Markdown files
│   └── seen_messages.sqlite
├── credentials.json        # Google OAuth client (you provide)
├── token.json              # Saved OAuth token (auto-created)
└── .env                    # Secrets and config (you provide)
```

## Setup

### 1. Clone or open the project

```powershell
cd C:\Users\dkydi\Documents\Python_files\ai_research_digest
```

### 2. Create a virtual environment and install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Google Cloud credentials (`credentials.json`)

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create or select a project.
3. Enable the **Gmail API**.
4. Configure the **OAuth consent screen** (External is fine for personal use; add your Google account as a test user).
5. Create **OAuth 2.0 Client ID** credentials:
   - Application type: **Desktop app**
6. Download the JSON file and save it as:

   ```
   ai_research_digest/credentials.json
   ```

   (Same folder as `main.py`.)

The script uses read-only scope: `https://www.googleapis.com/auth/gmail.readonly`.

On first run, your browser opens for OAuth approval. The resulting token is saved to `token.json`.

### 4. Environment variables (`.env`)

Copy the example file and edit it:

```powershell
Copy-Item .env.example .env
```

Set at minimum:

```env
OPENAI_API_KEY=sk-...
```

Other defaults (you can leave as-is):

| Variable | Default | Purpose |
|----------|---------|---------|
| `EXTRACTOR_MODEL` | `gpt-5.4-nano` | Per-email JSON summary |
| `DIGEST_MODEL` | `gpt-5.4-mini` | Final Markdown digest |
| `GMAIL_LABEL_NAME` | `3.1: AI / Research` | Gmail label to scan |
| `GMAIL_QUERY` | `newer_than:1d` | Gmail search filter |
| `MAX_EMAILS_PER_RUN` | `20` | Cap messages per run |
| `MAX_EMAIL_BODY_CHARS` | `12000` | Truncate long bodies |
| `GMAIL_HTTP_TIMEOUT_SECONDS` | `120` | Gmail API socket timeout (raise on VPN) |
| `GMAIL_HTTP_RETRIES` | `5` | Retries with backoff for flaky networks |
| `HTTP_PROXY` | *(empty)* | Local HTTP proxy URL (optional) |
| `HTTPS_PROXY` | *(empty)* | Local HTTPS proxy URL (optional) |

## Usage

### Dry run (no OpenAI, no digest file)

Fetches Gmail and prints sender/subject only:

```powershell
python main.py --dry-run --max-emails 5 --query newer_than:7d
```

Useful to verify OAuth, label name, and query before spending API credits.

### Full digest run

```powershell
python main.py
```

Optional flags:

```powershell
python main.py --max-emails 10 --query "newer_than:2d"
python main.py --ignore-seen    # re-process messages in SQLite
```

Output path is printed at the end, e.g.:

```
data/digests/2026-07-01-ai-research-digest.md
```

### Run tests

```powershell
python -m pytest
```

## Schedule with Windows Task Scheduler

1. Open **Task Scheduler** → **Create Basic Task**.
2. Trigger: **Daily** (pick your time).
3. Action: **Start a program**.
4. Program/script:

   ```
   C:\Users\dkydi\Documents\Python_files\ai_research_digest\.venv\Scripts\python.exe
   ```

5. Add arguments:

   ```
   main.py
   ```

6. Start in:

   ```
   C:\Users\dkydi\Documents\Python_files\ai_research_digest
   ```

Ensure `.env`, `credentials.json`, and `token.json` exist in that folder. The first interactive OAuth must be done manually; scheduled runs use the saved `token.json`.

## Troubleshooting

### Label not found

The script lists all available Gmail label names. Fix `GMAIL_LABEL_NAME` in `.env` to match exactly (including spaces and punctuation).

### Invalid OpenAI API key

Error mentions missing or `replace_me` key. Copy `.env.example` to `.env` and set a valid `OPENAI_API_KEY` from [OpenAI](https://platform.openai.com/api-keys).

### Gmail OAuth browser issue

- Ensure `credentials.json` is a **Desktop** OAuth client.
- Add your Google account as a **test user** on the OAuth consent screen.
- Allow the local redirect in your browser when prompted.

### `token.json` stale or revoked

Delete `token.json` and run again. The browser OAuth flow will recreate it:

```powershell
Remove-Item token.json
python main.py --dry-run
```

### VPN / Gmail API timeouts

Some VPNs slow or block direct traffic to `googleapis.com`. The script uses a **120s HTTP timeout** and **5 retries** with backoff by default.

**Local proxy (Clash, V2Ray, etc.):** If your VPN exposes a local HTTP proxy, add to `.env`:

```env
HTTP_PROXY=http://127.0.0.1:1080
HTTPS_PROXY=http://127.0.0.1:1080
```

`main.py` loads these **before** any network imports and applies them to both uppercase and lowercase `HTTP(S)_PROXY` env vars. The Gmail client also routes httplib2 traffic through the same proxy. Leave blank to disable.

Check your VPN app for the correct host/port (Clash often uses `1080` or `7890`).

**Timeout tuning** in `.env`:

```env
GMAIL_HTTP_TIMEOUT_SECONDS=180
GMAIL_HTTP_RETRIES=8
```

If problems persist:

- Enable **split tunneling** so Google API traffic bypasses the VPN, or
- Temporarily disconnect the VPN for the digest run, or
- Try a different VPN server/region.

### Model not available

If OpenAI returns a model error, set `EXTRACTOR_MODEL` and `DIGEST_MODEL` in `.env` to models your account supports (e.g. `gpt-4o-mini`).

### `credentials.json` missing

Place your downloaded Google OAuth Desktop client JSON at:

```
C:\Users\dkydi\Documents\Python_files\ai_research_digest\credentials.json
```

## Security notes

- Never commit `.env`, `credentials.json`, or `token.json`.
- Gmail access is **read-only**.
- Email bodies are truncated before sending to OpenAI; attachments are not processed.
