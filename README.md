# Precast Suspended Slab Material Estimator

A FastAPI application for preparing precast suspended-slab material takeoffs. It combines a deterministic engineering calculator with optional AI-assisted reading of dimensioned architectural or structural drawings.

The dashboard supports:

- Manual room takeoffs with adjustable beam spacing, slab-panel run, bearing depth, wall-panel length, and fiber dosage
- PDF, PNG, JPEG, and WEBP drawing uploads
- Room measurements extracted from printed dimensions and grid labels
- Separate totals for 1 m slab panels, 3 m wall panels, inverted T-beams, screed area, and fiber bags
- Ollama and OpenAI-compatible multimodal vision providers
- SQLite persistence for saved room and estimate records

## Takeoff Method

For each room, the calculator:

1. Uses the shorter room side as the beam span.
2. Divides the longer side into beams and slab bays.
3. Counts 1 m infill panels with a minimum 4-panel buffer or a 10% bay buffer, whichever is larger.
4. Counts wall panels around the room perimeter with a minimum 1-panel buffer or a 10% perimeter-panel buffer, whichever is larger.
5. Adds bearing depth to the gross screed area and calculates fiber bags from that area.

The calculator is deterministic. Vision output may identify candidate dimensions, but the dashboard and API never convert unconfirmed pixel measurements or drawing scale into room sizes.

> **Review required:** AI-extracted dimensions are only an aid. Confirm room boundaries, span direction, openings, shared walls, beam supports, and every printed dimension against the issued drawing before ordering material.

## Requirements

- Python 3.10 or newer
- SQLite is the default database
- Ollama or an OpenAI-compatible vision endpoint for drawing analysis
- PyMuPDF for PDF rendering

## Local Setup

Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create a `.env` in the project root. `VISION_MODEL` and `VISION_PROVIDER` are required only for drawing analysis.

Start the application:

```bash
.venv/bin/python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. API documentation is available at <http://127.0.0.1:8000/docs>.

## Vision Provider Configuration

### Ollama

Install and start [Ollama](https://ollama.com/), pull a multimodal model, and configure:

```dotenv
VISION_PROVIDER=ollama
VISION_API_URL=http://127.0.0.1:11434
VISION_MODEL=<your-multimodal-model>
```

For example:

```bash
ollama pull llava
ollama list
```

The Ollama API URL defaults to `http://127.0.0.1:11434` when `VISION_API_URL` is omitted.

### OpenAI-compatible endpoint, including Gemini

Create a Google AI Studio API key and configure the OpenAI-compatible Gemini endpoint:

```dotenv
VISION_PROVIDER=openai_compatible
VISION_API_URL=https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
VISION_API_KEY=<your-api-key>
VISION_MODEL=<available-gemini-vision-model>
```

Model names, quotas, and availability change over time. The reader retries compatible Gemini server or transport failures with `gemini-3.5-flash-lite` when a fallback model differs from the configured primary model.

For another compatible provider, set `VISION_API_URL`, `VISION_API_KEY`, and `VISION_MODEL` to that provider's chat-completions endpoint and model. Authentication is sent as a Bearer token only when `VISION_API_KEY` is set.

Never commit `.env` or API keys. The repository ignores local `.env` files and SQLite databases.

### Data and privacy

Drawing uploads are not written to disk by the drawing reader. PDF pages are rendered in memory and at most eight pages are sent to the configured model. A 15 MB upload limit and supported signatures are checked before processing.

Hosted models and provider data-retention policies may apply to uploaded drawings. Do not send confidential plans through a hosted service unless that use is approved.

## Drawing Upload

From the dashboard, open **Read a drawing**, select a PDF or image, and review the extracted rooms and `drawing_notes` response.

- PDFs: up to eight pages and 15 MB
- Images: PNG, JPEG, and WEBP
- PDF and image bytes are validated against supported file signatures
- The model is instructed to use explicit dimensions or clear grid/dimension chains only
- Rooms without two unambiguous supported side dimensions are omitted and explained
- Provider retries and model fallback are reported in the API response

## API

| Method | Route                     | Purpose                                      |
| ------ | ------------------------- | -------------------------------------------- |
| `GET`  | `/health`                 | Health check                                 |
| `POST` | `/api/v1/estimate`        | Calculate and optionally save a room takeoff |
| `POST` | `/api/v1/drawing/analyse` | Analyse a PDF or image drawing               |
| `POST` | `/api/v1/chat`            | Send a chat request                          |

Interactive request and response schemas are available at `/docs`.

The drawing response includes:

- `model`: model that produced the result
- `drawing_notes`: extraction caveats and omitted-room explanations
- `rooms`: measured room dimensions, evidence, confidence, and takeoff
- Project totals for slab panels, wall panels, T-beams, beam meters, and screed/fiber estimates
- `review_required`: always enabled for drawing-derived quantities

## Configuration

| Variable              | Default                          | Purpose                                                           |
| --------------------- | -------------------------------- | ----------------------------------------------------------------- |
| `DATABASE_URL`        | `sqlite:///precast_estimator.db` | SQLAlchemy-compatible database URL                                |
| `VISION_PROVIDER`     | `ollama`                         | `ollama` or `openai_compatible`                                   |
| `VISION_API_URL`      | `http://127.0.0.1:11434`         | Vision provider API URL                                           |
| `VISION_API_KEY`      | unset                            | Bearer token for an OpenAI-compatible provider                    |
| `VISION_MODEL`        | unset                            | Multimodal model name                                             |
| `OLLAMA_URL`          | `http://127.0.0.1:11434`         | Legacy Ollama URL fallback                                        |
| `OLLAMA_VISION_MODEL` | unset                            | Legacy vision-model fallback                                      |
| `ALLOWED_HOSTS`       | `localhost,127.0.0.1,testserver` | Trusted Host middleware allowlist                                 |
| `ALLOWED_ORIGINS`     | empty                            | Comma-separated CORS origins; leave empty for same-origin hosting |

`DATABASE_URL` may use a PostgreSQL or other SQLAlchemy-supported database in deployed environments.

## Testing

With the virtual environment active:

```bash
python -m pip install pytest
python -m pytest -q
```

The current unit suite verifies room span orientation, beam and bay counts, 10% panel buffers, wall-panel counts, and screed/fiber results.

Useful syntax checks:

```bash
python -m py_compile app/services/drawing_reader.py app/services/calculator.py
node --check app/static/app.js
```

## Project Layout

```text
app/
  api/routes/       Versioned HTTP endpoints
  core/             Environment and deployment settings
  db/               SQLAlchemy database setup
  models/           Project, room, estimate, and chat entities
  schemas/          Pydantic API models
  services/         Calculator, chat, and drawing-analysis services
  static/           Browser dashboard
  main.py           FastAPI application setup
tests/              Calculator unit tests
agent_trial/        Optional command-line Gemini image smoke test
```

## Deployment

Set `ALLOWED_HOSTS` to the deployed hostname, configure `ALLOWED_ORIGINS` only when the API and dashboard are served from different origins, and use a managed database instead of a repository SQLite file for multi-instance deployments.

Do not expose `.env`, API keys, uploaded drawings, or the SQLite database through static-file hosting.
