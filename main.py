import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

import rag
from auth import get_current_user
from database import Base, SessionLocal, engine
from models import Department, Document, DocumentChunk, Student, User, UserSession
from routers import auth, chat, departments, documents, students


FRONTEND_DIR = Path(__file__).parent / "frontend"

Base.metadata.create_all(bind=engine)
rag.init_search_index()


def _resume_interrupted_documents() -> None:
    with SessionLocal() as db:
        pending = db.scalars(select(Document.document_id).where(Document.status == "processing")).all()
    for document_id in pending:
        rag.ingest(document_id)


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=_resume_interrupted_documents, daemon=True).start()
    yield


app = FastAPI(title="College Management System API", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(departments.router, dependencies=[Depends(get_current_user)])
app.include_router(students.router, dependencies=[Depends(get_current_user)])
app.include_router(chat.router)
app.include_router(documents.router)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
def frontend() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/status")
def get_status() -> dict[str, str]:
    return {"status": "College Management System API is running"}
