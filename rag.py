"""Document ingestion and hybrid (semantic + keyword) retrieval."""

import base64
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from google.genai import types
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from database import SessionLocal, engine
from gemini import (
    EMBEDDING_MODEL,
    GeminiNotConfigured,
    friendly_error,
    get_client,
    status_code_of,
    vision_model,
)
from models import Document, DocumentChunk


log = logging.getLogger("rag")

UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
INLINE_LIMIT_BYTES = 15 * 1024 * 1024

EMBED_DIM = 768
EMBED_BATCH = 50
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
RRF_K = 60

EXTENSIONS: dict[str, tuple[str, str]] = {
    ".pdf": ("pdf", "application/pdf"),
    ".docx": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".txt": ("text", "text/plain"),
    ".md": ("text", "text/markdown"),
    ".csv": ("text", "text/csv"),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".mp4": ("video", "video/mp4"),
    ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".m4a": ("audio", "audio/mp4"),
}


@dataclass
class Piece:
    location: str
    text: str


# ---------- Keyword index (SQLite FTS5) ----------


def init_search_index() -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts "
                "USING fts5(text, tokenize='porter unicode61')"
            )
        )


def _fts_query(question: str) -> str | None:
    words = [w for w in re.findall(r"\w+", question.lower()) if len(w) > 1]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words)) or None


# ---------- Extraction ----------


def _gemini_extract(path: Path, mime_type: str, kind: str, prompt: str) -> str:
    client = get_client()
    uploaded = None
    try:
        if path.stat().st_size <= INLINE_LIMIT_BYTES:
            media = {"type": kind, "data": base64.b64encode(path.read_bytes()).decode(), "mime_type": mime_type}
        else:
            uploaded = client.files.upload(file=str(path), config={"mime_type": mime_type})
            while not uploaded.state or uploaded.state.name == "PROCESSING":
                time.sleep(3)
                uploaded = client.files.get(name=uploaded.name)
            if uploaded.state.name != "ACTIVE":
                raise RuntimeError("Gemini could not process this file.")
            media = {"type": kind, "uri": uploaded.uri, "mime_type": uploaded.mime_type}
        interaction = client.interactions.create(
            model=vision_model(),
            input=[media, {"type": "text", "text": prompt}],
        )
        return (interaction.output_text or "").strip()
    finally:
        if uploaded is not None:
            try:
                client.files.delete(name=uploaded.name)
            except Exception:  # noqa: BLE001 - cleanup is best effort
                pass


IMAGE_PROMPT = (
    "Describe this image in detail so it can be found by search later. "
    "First transcribe ALL visible text exactly (headings, tables, labels, handwriting). "
    "Then describe the people, objects, charts and anything notable. Plain text only."
)

PDF_PROMPT = (
    "Transcribe this PDF. Before each page write a line '=== Page N ===' (N is the page number). "
    "Keep all text, tables (as plain rows) and describe any figures briefly. Plain text only."
)

MEDIA_PROMPT = (
    "Create a detailed, searchable transcript of this {kind}. "
    "Write one entry per line in the form '[MM:SS] text'. "
    "Include everything that is said (verbatim where possible){video_part}. "
    "Use timestamps at least every 30 seconds. Plain text only."
)


def _extract_pdf(path: Path) -> list[Piece]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = [(i + 1, (page.extract_text() or "").strip()) for i, page in enumerate(reader.pages)]
    text_chars = sum(len(t) for _, t in pages)
    if pages and text_chars / len(pages) >= 80:
        return [Piece(f"page {n}", t) for n, t in pages if t]

    # Scanned or image-only PDF: let Gemini read it.
    transcript = _gemini_extract(path, "application/pdf", "document", PDF_PROMPT)
    pieces = []
    for match in re.finditer(r"=== Page (\d+) ===\s*(.*?)(?=(?:=== Page \d+ ===)|\Z)", transcript, re.S):
        if match.group(2).strip():
            pieces.append(Piece(f"page {match.group(1)}", match.group(2).strip()))
    return pieces or ([Piece("document", transcript)] if transcript else [])


def _extract_docx(path: Path) -> list[Piece]:
    import docx

    document = docx.Document(str(path))
    lines = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    return [Piece("document", "\n".join(lines))] if lines else []


def _extract_text(path: Path) -> list[Piece]:
    content = path.read_text(encoding="utf-8", errors="replace").strip()
    return [Piece("document", content)] if content else []


def _extract_image(path: Path, mime_type: str) -> list[Piece]:
    description = _gemini_extract(path, mime_type, "image", IMAGE_PROMPT)
    return [Piece("image", description)] if description else []


def _timestamp_seconds(stamp: str) -> int:
    parts = [int(p) for p in stamp.split(":")]
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def _format_seconds(seconds: int) -> str:
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _extract_media(path: Path, mime_type: str, kind: str) -> list[Piece]:
    prompt = MEDIA_PROMPT.format(
        kind=kind,
        video_part=" and describe what is shown on screen, including any visible text or slides" if kind == "video" else "",
    )
    transcript = _gemini_extract(path, mime_type, kind, prompt)

    # Group timestamped lines into chunks labelled with their time range.
    pieces: list[Piece] = []
    buffer: list[str] = []
    start = end = None
    for line in transcript.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^\[?((?:\d{1,2}:)?\d{1,2}:\d{2})\]?\s*(.*)$", line)
        if match:
            seconds = _timestamp_seconds(match.group(1))
            start = seconds if start is None else start
            end = seconds
        buffer.append(line)
        if sum(len(b) for b in buffer) >= CHUNK_CHARS:
            pieces.append(Piece(_range(start, end), "\n".join(buffer)))
            buffer, start, end = [], None, None
    if buffer:
        pieces.append(Piece(_range(start, end), "\n".join(buffer)))
    return pieces


def _range(start: int | None, end: int | None) -> str:
    if start is None:
        return "transcript"
    return _format_seconds(start) if end in (None, start) else f"{_format_seconds(start)}–{_format_seconds(end)}"


def extract(path: Path, kind: str, mime_type: str) -> list[Piece]:
    if kind == "pdf":
        return _extract_pdf(path)
    if kind == "docx":
        return _extract_docx(path)
    if kind == "text":
        return _extract_text(path)
    if kind == "image":
        return _extract_image(path, mime_type)
    if kind in ("video", "audio"):
        return _extract_media(path, mime_type, kind)
    raise ValueError(f"Unsupported file type: {kind}")


# ---------- Chunking & embedding ----------


def split(piece: Piece) -> list[Piece]:
    content = re.sub(r"[ \t]+", " ", piece.text).strip()
    if len(content) <= CHUNK_CHARS:
        return [Piece(piece.location, content)] if content else []

    chunks: list[Piece] = []
    start = 0
    while start < len(content):
        end = min(start + CHUNK_CHARS, len(content))
        if end < len(content):
            # Prefer to break at a paragraph, then a sentence, then a space.
            window = content[start:end]
            for sep in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(sep)
                if cut > CHUNK_CHARS // 2:
                    end = start + cut + len(sep)
                    break
        chunks.append(Piece(piece.location, content[start:end].strip()))
        if end >= len(content):
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return [c for c in chunks if c.text]


def _normalise(vector: list[float]) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float32)
    norm = np.linalg.norm(array)
    return array / norm if norm else array


def embed_documents(title: str, texts: list[str]) -> list[np.ndarray]:
    client = get_client()
    vectors: list[np.ndarray] = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        result = client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=[
                types.Content(parts=[types.Part.from_text(text=f"title: {title} | text: {t}")]) for t in batch
            ],
            config=types.EmbedContentConfig(output_dimensionality=EMBED_DIM),
        )
        vectors.extend(_normalise(e.values) for e in result.embeddings)
    return vectors


def embed_query(question: str) -> np.ndarray:
    client = get_client()  # keep a reference: the SDK closes its HTTP client when the object is collected
    result = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=f"task: question answering | query: {question}",
        config=types.EmbedContentConfig(output_dimensionality=EMBED_DIM),
    )
    return _normalise(result.embeddings[0].values)


# ---------- Ingestion ----------


def remove_chunks(db: Session, document_id: int) -> None:
    ids = db.scalars(select(DocumentChunk.chunk_id).where(DocumentChunk.document_id == document_id)).all()
    if ids:
        db.execute(
            text(f"DELETE FROM chunk_fts WHERE rowid IN ({','.join(str(int(i)) for i in ids)})")
        )
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))


def ingest(document_id: int) -> None:
    """Extract, chunk, embed and index a document. Runs in a background thread."""
    db = SessionLocal()
    try:
        document = db.get(Document, document_id)
        if document is None:
            return
        try:
            pieces = extract(Path(document.storage_path), document.kind, document.mime_type)
            chunks = [c for p in pieces for c in split(p)]
            if not chunks:
                raise ValueError("No readable text or content was found in this file.")
            vectors = embed_documents(document.filename, [c.text for c in chunks])

            db.expire_all()
            document = db.get(Document, document_id)
            if document is None:  # deleted while we were processing it
                return
            remove_chunks(db, document_id)
            for position, (chunk, vector) in enumerate(zip(chunks, vectors)):
                row = DocumentChunk(
                    document_id=document_id,
                    position=position,
                    location=chunk.location,
                    text=chunk.text,
                    embedding=vector.tobytes(),
                )
                db.add(row)
                db.flush()
                db.execute(
                    text("INSERT INTO chunk_fts(rowid, text) VALUES (:id, :text)"),
                    {"id": row.chunk_id, "text": chunk.text},
                )
            document.status, document.error, document.chunk_count = "ready", None, len(chunks)
            db.commit()
        except Exception as error:  # noqa: BLE001 - any failure is reported on the document
            db.rollback()
            log.exception("Failed to process document %s", document_id)
            if isinstance(error, (ValueError, RuntimeError)) and status_code_of(error) is None:
                message = str(error)
            elif isinstance(error, GeminiNotConfigured) or status_code_of(error) is not None:
                message = friendly_error(error)
            else:
                message = "This file couldn't be read. It may be damaged or in an unsupported format."
            document = db.get(Document, document_id)
            if document is not None:
                document.status, document.error, document.chunk_count = "failed", message, 0
                db.commit()
    finally:
        db.close()


# ---------- Hybrid retrieval ----------


def search(db: Session, owner_id: int, question: str, limit: int = 6, document_name: str = "") -> list[dict]:
    statement = (
        select(DocumentChunk, Document.filename)
        .join(Document)
        .where(Document.owner_id == owner_id, Document.status == "ready")
    )
    if document_name.strip():
        statement = statement.where(Document.filename.ilike(f"%{document_name.strip()}%"))
    rows = db.execute(statement).all()
    if not rows:
        return []

    by_id = {chunk.chunk_id: (chunk, filename) for chunk, filename in rows}
    ids = list(by_id)

    # Semantic search: cosine similarity (vectors are normalised, so a dot product).
    matrix = np.vstack([np.frombuffer(by_id[i][0].embedding, dtype=np.float32) for i in ids])
    similarities = matrix @ embed_query(question)
    semantic_rank = [ids[i] for i in np.argsort(-similarities)[: limit * 4]]
    similarity_of = {ids[i]: float(similarities[i]) for i in range(len(ids))}

    # Keyword search: BM25 over the FTS5 index, restricted to this user's chunks.
    keyword_rank: list[int] = []
    query = _fts_query(question)
    if query:
        allowed = set(ids)
        hits = db.execute(
            text(
                "SELECT f.rowid FROM chunk_fts f "
                "JOIN document_chunks c ON c.chunk_id = f.rowid "
                "JOIN documents d ON d.document_id = c.document_id "
                "WHERE chunk_fts MATCH :q AND d.owner_id = :owner AND d.status = 'ready' "
                "ORDER BY bm25(chunk_fts) LIMIT :n"
            ),
            {"q": query, "owner": owner_id, "n": limit * 8},
        ).scalars()
        keyword_rank = [rowid for rowid in hits if rowid in allowed][: limit * 4]

    # Reciprocal rank fusion of both rankings.
    scores: dict[int, float] = {}
    for ranking in (semantic_rank, keyword_rank):
        for rank, chunk_id in enumerate(ranking):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)

    results = []
    for chunk_id in sorted(scores, key=scores.get, reverse=True)[:limit]:
        chunk, filename = by_id[chunk_id]
        results.append(
            {
                "document": filename,
                "document_id": chunk.document_id,
                "location": chunk.location,
                "similarity": round(similarity_of[chunk_id], 3),
                "text": chunk.text,
            }
        )
    return results
