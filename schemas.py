from pydantic import AliasPath, BaseModel, ConfigDict, Field


class DepartmentCreate(BaseModel):
    department_name: str


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    department_id: int
    department_name: str


class StudentCreate(BaseModel):
    student_name: str
    department_id: int


class StudentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    student_id: int
    student_name: str
    department_id: int
    department_name: str = Field(
        validation_alias=AliasPath("department", "department_name")
    )


class UserCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    email: str