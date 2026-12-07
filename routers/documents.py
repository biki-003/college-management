import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

import rag
from auth import get_current_user
from database import get_db
from models import Document, User


router = APIRouter(prefix="/api/documents", tags=["documents"])


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: int
    filename: str
    kind: str
    size_bytes: int
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime


def _own_document(db: Session, user: User, document_id: int) -> Document:
    document = db.get(Document, document_id)
    if document is None or document.owner_id != user.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


@router.get("/", response_model=list[DocumentOut])
def list_documents(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[Document]:
    return list(
        db.scalars(
            select(Document).where(Document.owner_id == user.user_id).order_by(Document.document_id.desc())
        ).all()
    )


@router.post("/", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    filename = Path(file.filename or "upload").name
    extension = Path(filename).suffix.lower()
    if extension not in rag.EXTENSIONS:
        allowed = ", ".join(sorted(e.lstrip(".") for e in rag.EXTENSIONS))
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"This file type isn't supported. Supported types: {allowed}.",
        )
    kind, mime_type = rag.EXTENSIONS[extension]

    folder = rag.UPLOAD_DIR / str(user.user_id)
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f"{uuid.uuid4().hex}{extension}"
    size = 0
    try:
        with destination.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > rag.MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"This file is too large. The limit is {rag.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
                    )
                out.write(chunk)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    if size == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This file is empty.")

    document = Document(
        owner_id=user.user_id,
        filename=filename,
        kind=kind,
        mime_type=mime_type,
        size_bytes=size,
        storage_path=str(destination),
        status="processing",
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    background.add_task(rag.ingest, document.document_id)
    return document


@router.post("/{document_id}/retry", response_model=DocumentOut)
def retry_document(
    document_id: int,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    document = _own_document(db, user, document_id)
    if document.status == "processing":
        return document
    document.status, document.error = "processing", None
    db.commit()
    db.refresh(document)
    background.add_task(rag.ingest, document.document_id)
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    document = _own_document(db, user, document_id)
    rag.remove_chunks(db, document_id)
    path = Path(document.storage_path)
    db.delete(document)
    db.commit()
    path.unlink(missing_ok=True)
