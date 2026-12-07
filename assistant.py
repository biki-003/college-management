"""The College Management assistant: a single agent and the tools it can use."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

import rag
from agent import Agent, ToolContext
from models import Department, Document, Student
from routers.departments import delete_department_and_students


INSTRUCTIONS = """You are the assistant inside a College Management System web app.
You help staff look up and manage departments and students, and answer questions from the documents they uploaded
(PDFs, Word files, images, videos and audio).

Rules:
- Always use the tools to read data; never guess names, counts or IDs.
- For questions that could be answered by the user's documents, call search_documents first (rephrase the question
  into a good search query; search again with different words if the first results don't answer it).
- Answer document questions ONLY from the search results. Cite each fact like [file name, location],
  e.g. [Handbook.pdf, page 4] or [Lecture.mp4, 02:10–03:00]. If the results don't contain the answer, say so plainly.
- To add a student you need the student's name and a department. If either is missing, ask for it.
- If the department the user names does not exist, say so and offer to create it. Do not create it unless they agree.
- Only add records the user clearly asked for. Confirm what you added, including the department.
- To delete a department use delete_department. Deleting a department ALSO permanently deletes every student in it.
  First call it with confirm=false, then tell the user exactly what will be deleted (department and number of
  students, naming them if there are only a few) and ask them to reply "yes" to confirm. Only call it with
  confirm=true after the user has clearly confirmed in their next message. If they hesitate or say no, do not delete.
- You cannot edit records or delete individual students. If asked, explain that this isn't supported yet.
- Keep replies short and friendly. Use simple Markdown (bold, bullet lists) when it helps.
- Politely decline requests unrelated to the college, its people or the user's documents.
The signed-in user is {name}."""


college_agent = Agent(name="college-assistant", instructions=INSTRUCTIONS)

# Deletions the agent has proposed, per user: (department_id, id of the turn that proposed it).
# A deletion only goes through on a LATER turn, so the user must have replied to confirm it.
_pending_deletions: dict[int, tuple[int, str]] = {}


@college_agent.on_reset
def _forget_pending_deletion(user_id: int) -> None:
    _pending_deletions.pop(user_id, None)


def _find_department(ctx: ToolContext, name: str) -> Department | None:
    return ctx.db.scalars(
        select(Department)
        .where(func.lower(Department.department_name) == name.strip().lower())
        .order_by(Department.department_id)
    ).first()


# ---------- College data tools ----------


@college_agent.tool("list_departments", "List every department with its ID and how many students it has.")
def list_departments(ctx: ToolContext) -> dict[str, Any]:
    rows = ctx.db.execute(
        select(Department, func.count(Student.student_id))
        .outerjoin(Student, Student.department_id == Department.department_id)
        .group_by(Department.department_id)
        .order_by(Department.department_id)
    ).all()
    return {
        "departments": [
            {"department_id": d.department_id, "department_name": d.department_name, "student_count": n}
            for d, n in rows
        ]
    }


@college_agent.tool(
    "list_students",
    "List students with their ID and department. Optionally filter by department name or by part of the student's name.",
    {
        "type": "object",
        "properties": {
            "department_name": {
                "type": "string",
                "description": "Only return students in this department (case-insensitive exact name).",
            },
            "name_contains": {
                "type": "string",
                "description": "Only return students whose name contains this text (case-insensitive).",
            },
        },
    },
)
def list_students(ctx: ToolContext, department_name: str = "", name_contains: str = "") -> dict[str, Any]:
    statement = select(Student).options(selectinload(Student.department)).order_by(Student.student_id)
    if department_name.strip():
        department = _find_department(ctx, department_name)
        if department is None:
            return {"error": f"No department named '{department_name}'."}
        statement = statement.where(Student.department_id == department.department_id)
    if name_contains.strip():
        statement = statement.where(Student.student_name.ilike(f"%{name_contains.strip()}%"))
    students = ctx.db.scalars(statement).all()
    return {
        "count": len(students),
        "students": [
            {"student_id": s.student_id, "student_name": s.student_name, "department_name": s.department.department_name}
            for s in students
        ],
    }


@college_agent.tool(
    "add_department",
    "Create a new department.",
    {
        "type": "object",
        "properties": {"department_name": {"type": "string", "description": "Name of the new department."}},
        "required": ["department_name"],
    },
)
def add_department(ctx: ToolContext, department_name: str) -> dict[str, Any]:
    name = department_name.strip()
    if not name:
        return {"error": "Department name is required."}
    existing = _find_department(ctx, name)
    if existing is not None:
        return {"error": f"A department named '{existing.department_name}' already exists."}
    department = Department(department_name=name)
    ctx.db.add(department)
    try:
        ctx.db.commit()
    except IntegrityError:
        ctx.db.rollback()
        return {"error": f"A department named '{name}' already exists."}
    ctx.mark_changed()
    return {"created": {"department_id": department.department_id, "department_name": name}}


@college_agent.tool(
    "add_student",
    "Add a student to an existing department.",
    {
        "type": "object",
        "properties": {
            "student_name": {"type": "string", "description": "Full name of the student."},
            "department_name": {"type": "string", "description": "Name of an existing department (case-insensitive)."},
        },
        "required": ["student_name", "department_name"],
    },
)
def add_student(ctx: ToolContext, student_name: str, department_name: str) -> dict[str, Any]:
    name = student_name.strip()
    if not name:
        return {"error": "Student name is required."}
    department = _find_department(ctx, department_name)
    if department is None:
        return {"error": f"No department named '{department_name}'. It must be created first."}
    student = Student(student_name=name, department_id=department.department_id)
    ctx.db.add(student)
    ctx.db.commit()
    ctx.mark_changed()
    return {
        "created": {
            "student_id": student.student_id,
            "student_name": name,
            "department_name": department.department_name,
        }
    }


@college_agent.tool(
    "delete_department",
    "Delete a department AND all students in it (permanent). Call with confirm=false first to get what would be "
    "deleted and ask the user. Call with confirm=true only after the user explicitly confirms in a new message.",
    {
        "type": "object",
        "properties": {
            "department_name": {"type": "string", "description": "Name of the department to delete."},
            "confirm": {
                "type": "boolean",
                "description": "false to preview and request confirmation; true only after the user said yes.",
            },
        },
        "required": ["department_name", "confirm"],
    },
)
def delete_department(ctx: ToolContext, department_name: str, confirm: bool = False) -> dict[str, Any]:
    user_id = ctx.user.user_id
    department = _find_department(ctx, department_name)
    if department is None:
        _pending_deletions.pop(user_id, None)
        return {"error": f"No department named '{department_name}'."}

    pending = _pending_deletions.get(user_id)
    if confirm and pending and pending[0] == department.department_id and pending[1] != ctx.turn:
        _pending_deletions.pop(user_id, None)
        deleted = delete_department_and_students(ctx.db, department)
        if deleted is None:
            return {"error": f"The department '{department_name}' no longer exists."}
        ctx.mark_changed()
        return {"deleted": {"department_name": deleted.department_name, "students_deleted": deleted.students_deleted}}

    students = ctx.db.scalars(
        select(Student.student_name).where(Student.department_id == department.department_id).order_by(Student.student_id)
    ).all()
    _pending_deletions[user_id] = (department.department_id, ctx.turn)
    return {
        "needs_confirmation": True,
        "department_name": department.department_name,
        "students_that_will_be_deleted": len(students),
        "student_names": list(students[:10]),
        "instruction": "Nothing has been deleted. Ask the user to confirm; only call again with confirm=true after they reply yes.",
    }


# ---------- Document tools ----------


@college_agent.tool("list_documents", "List the documents the user has uploaded, with their type and processing status.")
def list_documents(ctx: ToolContext) -> dict[str, Any]:
    documents = ctx.db.scalars(
        select(Document).where(Document.owner_id == ctx.user.user_id).order_by(Document.document_id)
    ).all()
    return {
        "documents": [
            {"name": d.filename, "type": d.kind, "status": d.status, "sections": d.chunk_count} for d in documents
        ]
    }


@college_agent.tool(
    "search_documents",
    "Search the user's uploaded documents (PDF, Word, text, images, video and audio transcripts) using semantic "
    "similarity plus keyword matching. Returns the most relevant passages with their source file and location "
    "(page or timestamp).",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look for, as a natural-language query."},
            "document_name": {
                "type": "string",
                "description": "Optional: only search documents whose file name contains this text.",
            },
        },
        "required": ["query"],
    },
)
def search_documents(ctx: ToolContext, query: str, document_name: str = "") -> dict[str, Any]:
    if not query.strip():
        return {"error": "A search query is required."}
    results = rag.search(ctx.db, ctx.user.user_id, query, document_name=document_name)
    for hit in results:
        ctx.add_source(hit["document"], hit["location"])
    if not results:
        has_any = ctx.db.scalar(
            select(func.count(Document.document_id)).where(
                Document.owner_id == ctx.user.user_id, Document.status == "ready"
            )
        )
        return {"results": [], "note": "No matching passages." if has_any else "The user has no processed documents yet."}
    return {"results": results}
