"""Vision-model drawing interpretation and safe conversion to takeoffs."""
import base64
import json

import httpx

try:
    import fitz  # PyMuPDF
except ImportError:  # Keep the ordinary estimator usable until dependencies are installed.
    fitz = None

from app.core.config import VISION_API_KEY, VISION_API_URL, VISION_MODEL, VISION_PROVIDER
from app.schemas.drawing import DrawingAnalysisResponse, DrawingRoom, DrawingRoomTakeoff
from app.schemas.estimate import EstimateInput
from app.services.calculator import calculate_estimate

MAX_PDF_PAGES = 8
MAX_RENDERED_PAGE_PIXELS = 20_000_000

PROMPT = """You are reading an architectural or structural slab drawing PDF or image. Extract enclosed slab/room areas.
Read printed dimension labels, dimension chains, and labelled structural grids carefully. When a room's walls align with grid lines, use the printed dimension between those exact grid lines. You may calculate a room side by summing adjacent printed segments ONLY when the dimension chain clearly follows that room's wall and its endpoints match that room's corners. Use two explicitly supported side dimensions for every room. Convert mm or cm to metres. Never estimate from pixels, drawing scale, perspective, or apparent proportions. Do not assign overall building dimensions to individual rooms or guess missing dimensions. Room labels are optional: if a measurable room has no printed name, assign a neutral location name such as 'Room 1 (upper left)'; never omit a room only because it is unnamed. Ignore columns, notes, reinforcement marks, furniture, and elevations. If a room cannot be tied unambiguously to two printed dimensions, omit it and explain why in drawing_notes. Include the grid labels or dimension labels and any addition used in evidence. Return valid JSON only, with this exact shape: {\"drawing_notes\":[\"...\"],\"rooms\":[{\"name\":\"...\",\"length_m\":5.0,\"width_m\":4.0,\"confidence\":0.0,\"evidence\":\"dimension labels and chain sums used\"}]}. If no rooms can be measured safely, return an empty rooms list and explain why.\n"""


class DrawingReadError(Exception):
    pass


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


def _render_pdf_pages(pdf_bytes: bytes) -> list[str]:
    """Render drawing sheets in memory; no uploaded drawing is written to disk."""
    if fitz is None:
        raise DrawingReadError("PDF support is not installed. Run: pip install -r requirements.txt")
    try:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
        if document.page_count == 0:
            raise ValueError("empty PDF")
        pages = []
        for index in range(min(document.page_count, MAX_PDF_PAGES)):
            page = document.load_page(index)
            if page.rect.width * page.rect.height * 4 > MAX_RENDERED_PAGE_PIXELS:
                raise DrawingReadError("A drawing page is too large to process safely. Export it at a smaller page size.")
            # 144 DPI retains ordinary dimension text while constraining model input size.
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csRGB, alpha=False)
            pages.append(base64.b64encode(pixmap.tobytes("png")).decode("ascii"))
        document.close()
        return pages
    except (RuntimeError, ValueError) as exc:
        raise DrawingReadError("The uploaded file is not a readable PDF drawing.") from exc


def _prepare_visual_pages(file_bytes: bytes, content_type: str) -> list[tuple[str, str]]:
    if content_type == "application/pdf":
        return [("image/png", page) for page in _render_pdf_pages(file_bytes)]

    signatures = {
        "image/png": file_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": file_bytes.startswith(b"\xff\xd8\xff"),
        "image/webp": file_bytes.startswith(b"RIFF") and file_bytes[8:12] == b"WEBP",
    }
    if content_type not in signatures or not signatures[content_type]:
        raise DrawingReadError("Image bytes do not match a supported PNG, JPEG, or WEBP format.")
    return [(content_type, base64.b64encode(file_bytes).decode("ascii"))]


async def _read_with_vision_model(pages: list[tuple[str, str]], filename: str) -> tuple[str, str]:
    if not VISION_MODEL:
        raise DrawingReadError("Set VISION_MODEL to a multimodal model in .env before analysing drawings.")
    prompt = PROMPT + f"File: {filename}. Read all supplied pages as one drawing set."
    if VISION_PROVIDER == "ollama":
        url = f"{VISION_API_URL.rstrip('/')}/api/chat"
        payload = {
            "model": VISION_MODEL,
            "stream": False,
            "format": "json",
            "messages": [{"role": "user", "content": prompt, "images": [page for _, page in pages]}],
            "options": {"temperature": 0},
        }
    elif VISION_PROVIDER == "openai_compatible":
        url = VISION_API_URL
        payload = {
            "model": VISION_MODEL,
            "temperature": 0,
            "messages": [{
                "role": "user",
                "content": [{"type": "text", "text": prompt}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{page}"}}
                    for mime_type, page in pages
                ],
            }],
        }
    else:
        raise DrawingReadError("VISION_PROVIDER must be 'ollama' or 'openai_compatible'.")

    headers = {"Authorization": f"Bearer {VISION_API_KEY}"} if VISION_API_KEY else {}
    models_to_try = [VISION_MODEL]
    fallback_model = "gemini-3.5-flash-lite"
    if VISION_PROVIDER == "openai_compatible" and VISION_MODEL != fallback_model:
        models_to_try.append(fallback_model)

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            for index, model_name in enumerate(models_to_try):
                payload["model"] = model_name
                try:
                    response = await client.post(url, json=payload, headers=headers)
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in {429, 500, 502, 503, 504} and index < len(models_to_try) - 1:
                        continue
                    try:
                        error_body = exc.response.json()
                    except ValueError:
                        error_body = {}
                    detail = error_body.get("error", {}).get("message") if isinstance(error_body, dict) else None
                    detail = str(detail or exc.response.text or "No details provided")[:300]
                    raise DrawingReadError(
                        f"Vision provider returned HTTP {exc.response.status_code}: {detail}"
                    ) from exc
                except httpx.RequestError as exc:
                    if index < len(models_to_try) - 1:
                        continue
                    raise DrawingReadError(
                        f"Could not connect to the vision provider ({type(exc).__name__})."
                    ) from exc

                try:
                    body = response.json()
                    content = (
                        body["message"]["content"]
                        if VISION_PROVIDER == "ollama"
                        else body["choices"][0]["message"]["content"]
                    )
                except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
                    raise DrawingReadError("Vision provider returned an unsupported response format.") from exc
                if isinstance(content, list):
                    content = "\n".join(
                        part["text"] for part in content
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    )
                if not isinstance(content, str) or not content.strip():
                    raise DrawingReadError("Vision provider returned an empty response.")
                return content, model_name
    except httpx.RequestError as exc:
        raise DrawingReadError(f"Could not connect to the vision provider ({type(exc).__name__}).") from exc

    raise DrawingReadError("No vision model returned a response.")


async def analyse_drawing(
    file_bytes: bytes,
    filename: str,
    content_type: str = "application/pdf",
) -> DrawingAnalysisResponse:
    pages = _prepare_visual_pages(file_bytes, content_type)
    content, model_used = await _read_with_vision_model(pages, filename)
    try:
        raw = json.loads(_strip_code_fence(content))
        rooms = [DrawingRoom.model_validate(item) for item in raw.get("rooms", [])]
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        raise DrawingReadError("The vision model did not return usable room measurements. Try a clearer exported drawing.") from exc

    takeoffs = []
    for room in rooms:
        estimate = calculate_estimate(EstimateInput(length_m=room.length_m, width_m=room.width_m, room_name=room.name, save=False))
        takeoffs.append(DrawingRoomTakeoff(room=room, estimate=estimate))
    return DrawingAnalysisResponse(
        model=model_used,
        drawing_notes=[str(note) for note in raw.get("drawing_notes", [])][:20],
        rooms=takeoffs,
        total_panels_to_order=sum(item.estimate.panels_to_order for item in takeoffs),
        total_wall_panels_to_order=sum(item.estimate.wall_panels_to_order for item in takeoffs),
        total_t_beams=sum(item.estimate.beam_count for item in takeoffs),
        total_beam_linear_meters=round(sum(item.estimate.total_beam_linear_meters for item in takeoffs), 2),
    )
