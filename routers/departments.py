from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from models import Department, Student
from schemas import DepartmentCreate, DepartmentOut


router = APIRouter(prefix="/api/departments", tags=["departments"])


class DepartmentDeleted(BaseModel):
    department_id: int
    department_name: str
    students_deleted: int


def delete_department_and_students(db: Session, department: Department) -> DepartmentDeleted | None:
    """Delete a department and every student in it, in one transaction. Returns None if it was already gone."""
    department_id, department_name = department.department_id, department.department_name
    students_deleted = db.execute(delete(Student).where(Student.department_id == department_id)).rowcount
    if db.execute(delete(Department).where(Department.department_id == department_id)).rowcount == 0:
        db.rollback()  # deleted concurrently by another request
        return None
    db.commit()
    db.expire_all()
    return DepartmentDeleted(
        department_id=department_id,
        department_name=department_name,
        students_deleted=students_deleted or 0,
    )


@router.get("/", response_model=list[DepartmentOut])
def get_departments(db: Session = Depends(get_db)) -> list[Department]:
    return list(db.scalars(select(Department)).all())


@router.post(
    "/",
    response_model=DepartmentOut,
    status_code=status.HTTP_201_CREATED,
)
def create_department(
    department: DepartmentCreate,
    db: Session = Depends(get_db),
) -> Department:
    db_department = Department(department_name=department.department_name)
    db.add(db_department)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Department already exists",
        )
    db.refresh(db_department)
    return db_department


@router.delete("/{department_id}", response_model=DepartmentDeleted)
def remove_department(department_id: int, db: Session = Depends(get_db)) -> DepartmentDeleted:
    department = db.get(Department, department_id)
    deleted = delete_department_and_students(db, department) if department is not None else None
    if deleted is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")
    return deleted