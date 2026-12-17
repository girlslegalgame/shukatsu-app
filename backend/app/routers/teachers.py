import hashlib
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Teacher

router = APIRouter(prefix="/teachers", tags=["teachers"])

TEMPLATE_PATH = (
    Path(__file__).resolve().parent.parent / "templates" / "teacher_create.html"
)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    iterations = 100_000
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


class TeacherCreate(BaseModel):
    login_id: str = Field(..., min_length=1, max_length=50, description="ログインID")
    email: str = Field(..., min_length=3, max_length=255, description="メールアドレス")
    phone_number: str = Field(..., min_length=1, max_length=20, description="電話番号")
    teacher_name: str = Field(..., min_length=1, max_length=100, description="氏名")
    password: str = Field(..., min_length=4, max_length=128, description="パスワード")

    @field_validator("login_id", "email", "phone_number", "teacher_name")
    @classmethod
    def strip_and_not_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("空文字は指定できません")
        return cleaned

    @field_validator("email")
    @classmethod
    def check_email_format(cls, v: str) -> str:
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("正しいメールアドレスの形式で入力してください")
        return v


class TeacherResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    teacher_id: int
    login_id: str
    email: str
    phone_number: str
    teacher_name: str


@router.get("/new", response_class=HTMLResponse, include_in_schema=False)
def teacher_create_page():
    return HTMLResponse(content=TEMPLATE_PATH.read_text(encoding="utf-8"))


@router.get("", response_model=list[TeacherResponse])
def list_teachers(db: Session = Depends(get_db)):
    teachers = db.execute(select(Teacher).order_by(Teacher.teacher_id)).scalars().all()
    return teachers


@router.post("", response_model=TeacherResponse, status_code=status.HTTP_201_CREATED)
def create_teacher(payload: TeacherCreate, db: Session = Depends(get_db)):
    existing_login = db.execute(
        select(Teacher).where(Teacher.login_id == payload.login_id)
    ).scalar_one_or_none()
    if existing_login:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="このログインIDはすでに使われています",
        )

    existing_email = db.execute(
        select(Teacher).where(Teacher.email == payload.email)
    ).scalar_one_or_none()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="このメールアドレスはすでに使われています",
        )

    teacher = Teacher(
        login_id=payload.login_id,
        email=payload.email,
        phone_number=payload.phone_number,
        teacher_name=payload.teacher_name,
        password_hash=hash_password(payload.password),
    )
    db.add(teacher)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ログインIDまたはメールアドレスがすでに登録されています",
        )
    db.refresh(teacher)
    return teacher