from fastapi import APIRouter, File, HTTPException, UploadFile

from app.schemas.drawing import DrawingAnalysisResponse
from app.services.drawing_reader import DrawingReadError, analyse_drawing

router = APIRouter(prefix="/drawing", tags=["drawing analysis"])
MAX_DRAWING_BYTES = 15 * 1024 * 1024
PDF_CONTENT_TYPE = "application/pdf"
IMAGE_CONTENT_TYPES = {"image/png", "image/jpeg", "image/webp"}
SUPPORTED_CONTENT_TYPES = IMAGE_CONTENT_TYPES | {PDF_CONTENT_TYPE}


@router.post("/analyse", response_model=DrawingAnalysisResponse)
async def analyse(upload: UploadFile = File(..., description="Architectural or structural drawing image")):
    if upload.content_type not in SUPPORTED_CONTENT_TYPES:
        raise HTTPException(415, "Upload a PDF or PNG, JPEG, or WEBP drawing (maximum 15 MB).")
    contents = await upload.read(MAX_DRAWING_BYTES + 1)
    if not contents or len(contents) > MAX_DRAWING_BYTES:
        raise HTTPException(413, "Drawing must be between 1 byte and 15 MB.")
    signatures = {
        PDF_CONTENT_TYPE: contents[:1024].find(b"%PDF-") >= 0,
        "image/png": contents.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": contents.startswith(b"\xff\xd8\xff"),
        "image/webp": contents.startswith(b"RIFF") and contents[8:12] == b"WEBP",
    }
    if not signatures[upload.content_type]:
        raise HTTPException(415, "File contents do not match a supported PDF or image format.")
    try:
        return await analyse_drawing(contents, upload.filename or "drawing", upload.content_type)
    except DrawingReadError as exc:
        raise HTTPException(502, str(exc)) from exc
