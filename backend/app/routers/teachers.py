from datetime import date, datetime
import hashlib
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    Application,
    Class,
    Company,
    Department,
    Faculty,
    GuidanceMemo,
    InterviewRecord,
    Job,
    Resume,
    Student,
    Teacher,
)

router = APIRouter(prefix="/teachers", tags=["teachers"])

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
TEACHER_CREATE_HTML = TEMPLATES_DIR / "teacher_create.html"
TEACHER_DASHBOARD_HTML = TEMPLATES_DIR / "teacher_dashboard.html"
STUDENT_DETAIL_HTML = TEMPLATES_DIR / "student_detail.html"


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


class DashboardClassItem(BaseModel):
    class_id: int
    class_name: str
    teacher_name: str


class DashboardStudentItem(BaseModel):
    student_id: str
    student_name: str
    class_id: int
    class_name: str
    teacher_name: str
    application_count: int
    active_count: int
    offer_count: int
    activity_status: str
    needs_follow: bool


class StudentInterviewItem(BaseModel):
    interview_id: int
    interview_date: date
    selection_stage: str
    questions: str | None
    reflection_memo: str | None


class StudentApplicationItem(BaseModel):
    application_id: int
    company_name: str
    location: str
    recruit_url: str | None
    job_name: str
    application_type: str
    status: str
    interviews: list[StudentInterviewItem]


class StudentResumeItem(BaseModel):
    resume_id: int
    self_pr: str | None
    personal_requests: str | None
    created_date: date
    updated_date: date


class GuidanceMemoItem(BaseModel):
    memo_id: int
    student_id: str
    teacher_id: int
    teacher_name: str
    memo_content: str
    created_at: datetime


class GuidanceMemoCreate(BaseModel):
    teacher_id: int
    memo_content: str = Field(..., min_length=1, max_length=5000)

    @field_validator("memo_content")
    @classmethod
    def strip_memo(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("指導メモを入力してください")
        return cleaned


class StudentDetailResponse(BaseModel):
    student_id: str
    student_name: str
    class_name: str
    department_name: str
    faculty_name: str
    teacher_name: str
    enrollment_date: date
    expected_graduation_date: date
    applications: list[StudentApplicationItem]
    resumes: list[StudentResumeItem]
    memos: list[GuidanceMemoItem]
    teachers: list[TeacherResponse]


@router.get("/new", response_class=HTMLResponse, include_in_schema=False)
def teacher_create_page():
    return HTMLResponse(content=TEACHER_CREATE_HTML.read_text(encoding="utf-8"))


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def teacher_dashboard_page():
    return HTMLResponse(content=TEACHER_DASHBOARD_HTML.read_text(encoding="utf-8"))


@router.get("/students/{student_id}", response_class=HTMLResponse, include_in_schema=False)
def student_detail_page(student_id: str):
    return HTMLResponse(content=STUDENT_DETAIL_HTML.read_text(encoding="utf-8"))


@router.get("/dashboard/classes", response_model=list[DashboardClassItem])
def list_dashboard_classes(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Class, Teacher.teacher_name)
        .join(Teacher, Class.teacher_id == Teacher.teacher_id)
        .order_by(Class.class_id)
    ).all()
    return [
        DashboardClassItem(
            class_id=c.class_id,
            class_name=c.class_name,
            teacher_name=t_name,
        )
        for c, t_name in rows
    ]


@router.get("/dashboard/students", response_model=list[DashboardStudentItem])
def list_dashboard_students(
    class_id: int | None = Query(default=None, description="クラスIDで絞り込み"),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Student, Class.class_name, Teacher.teacher_name)
        .join(Class, Student.class_id == Class.class_id)
        .join(Teacher, Class.teacher_id == Teacher.teacher_id)
        .order_by(Student.student_id)
    )
    if class_id is not None:
        stmt = stmt.where(Student.class_id == class_id)

    student_rows = db.execute(stmt).all()
    apps = db.execute(select(Application)).scalars().all()

    apps_by_student: dict[str, list[Application]] = {}
    for app in apps:
        apps_by_student.setdefault(app.student_id, []).append(app)

    result: list[DashboardStudentItem] = []
    for student, class_name, teacher_name in student_rows:
        st_apps = apps_by_student.get(student.student_id, [])
        total_count = len(st_apps)
        offer_count = sum(1 for a in st_apps if a.status == "内定")
        active_count = sum(
            1 for a in st_apps if a.status in ("エントリー済", "選考中")
        )

        if offer_count > 0:
            activity_status = "内定獲得"
            needs_follow = False
        elif active_count > 0:
            activity_status = "活動中"
            needs_follow = False
        elif total_count == 0:
            activity_status = "未応募（要フォロー）"
            needs_follow = True
        else:
            activity_status = "活動停滞（要フォロー）"
            needs_follow = True

        result.append(
            DashboardStudentItem(
                student_id=student.student_id,
                student_name=student.student_name,
                class_id=student.class_id,
                class_name=class_name,
                teacher_name=teacher_name,
                application_count=total_count,
                active_count=active_count,
                offer_count=offer_count,
                activity_status=activity_status,
                needs_follow=needs_follow,
            )
        )
    return result


@router.post("/dashboard/seed-demo")
def seed_demo_data(db: Session = Depends(get_db)):
    existing_student = db.execute(select(Student)).scalars().first()
    if existing_student is not None:
        return {"message": "すでに学生データが存在するため、デモデータは追加しませんでした"}

    teacher = db.execute(select(Teacher)).scalars().first()
    if teacher is None:
        teacher = Teacher(
            login_id="teacher01",
            email="yamada@example.ac.jp",
            phone_number="090-1234-5678",
            teacher_name="山田 太郎",
            password_hash=hash_password("pass1234"),
        )
        db.add(teacher)
        db.flush()

    faculty = db.execute(select(Faculty)).scalars().first()
    if faculty is None:
        faculty = Faculty(faculty_name="情報IT学部")
        db.add(faculty)
        db.flush()

    department = db.execute(select(Department)).scalars().first()
    if department is None:
        department = Department(
            faculty_id=faculty.faculty_id,
            department_name="情報システム学科",
        )
        db.add(department)
        db.flush()

    class_2a = Class(
        class_name="2Aクラス",
        department_id=department.department_id,
        teacher_id=teacher.teacher_id,
    )
    class_2b = Class(
        class_name="2Bクラス",
        department_id=department.department_id,
        teacher_id=teacher.teacher_id,
    )
    db.add_all([class_2a, class_2b])
    db.flush()

    students = [
        Student(
            student_id="S25001",
            student_name="佐藤 健太",
            class_id=class_2a.class_id,
            password_hash=hash_password("pass1234"),
            enrollment_date=date(2025, 4, 1),
            expected_graduation_date=date(2027, 3, 31),
        ),
        Student(
            student_id="S25002",
            student_name="鈴木 美咲",
            class_id=class_2a.class_id,
            password_hash=hash_password("pass1234"),
            enrollment_date=date(2025, 4, 1),
            expected_graduation_date=date(2027, 3, 31),
        ),
        Student(
            student_id="S25003",
            student_name="高橋 翔太",
            class_id=class_2a.class_id,
            password_hash=hash_password("pass1234"),
            enrollment_date=date(2025, 4, 1),
            expected_graduation_date=date(2027, 3, 31),
        ),
        Student(
            student_id="S25004",
            student_name="田中 結衣",
            class_id=class_2b.class_id,
            password_hash=hash_password("pass1234"),
            enrollment_date=date(2025, 4, 1),
            expected_graduation_date=date(2027, 3, 31),
        ),
        Student(
            student_id="S25005",
            student_name="伊藤 大輝",
            class_id=class_2b.class_id,
            password_hash=hash_password("pass1234"),
            enrollment_date=date(2025, 4, 1),
            expected_graduation_date=date(2027, 3, 31),
        ),
    ]
    db.add_all(students)

    job = Job(job_name="Webエンジニア")
    db.add(job)

    c1 = Company(company_name="株式会社テックフロンティア", location="東京都渋谷区")
    c2 = Company(company_name="株式会社クラウドネクスト", location="愛知県名古屋市")
    c3 = Company(company_name="株式会社データソリューションズ", location="大阪府大阪市")
    db.add_all([c1, c2, c3])
    db.flush()

    apps = [
        Application(
            student_id="S25001",
            company_id=c1.company_id,
            job_id=job.job_id,
            application_type="本選考",
            status="内定",
        ),
        Application(
            student_id="S25001",
            company_id=c2.company_id,
            job_id=job.job_id,
            application_type="本選考",
            status="辞退",
        ),
        Application(
            student_id="S25002",
            company_id=c1.company_id,
            job_id=job.job_id,
            application_type="本選考",
            status="選考中",
        ),
        Application(
            student_id="S25002",
            company_id=c3.company_id,
            job_id=job.job_id,
            application_type="インターン",
            status="エントリー済",
        ),
        Application(
            student_id="S25004",
            company_id=c2.company_id,
            job_id=job.job_id,
            application_type="本選考",
            status="不合格",
        ),
        Application(
            student_id="S25005",
            company_id=c3.company_id,
            job_id=job.job_id,
            application_type="本選考",
            status="内定",
        ),
    ]
    db.add_all(apps)
    db.commit()
    return {"message": "テスト用のデモデータを5名分作成しました"}


@router.get("/students/{student_id}/detail", response_model=StudentDetailResponse)
def get_student_detail(student_id: str, db: Session = Depends(get_db)):
    row = db.execute(
        select(
            Student,
            Class.class_name,
            Department.department_name,
            Faculty.faculty_name,
            Teacher.teacher_name,
        )
        .join(Class, Student.class_id == Class.class_id)
        .join(Department, Class.department_id == Department.department_id)
        .join(Faculty, Department.faculty_id == Faculty.faculty_id)
        .join(Teacher, Class.teacher_id == Teacher.teacher_id)
        .where(Student.student_id == student_id)
    ).first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定された学生が見つかりません",
        )

    student, class_name, department_name, faculty_name, teacher_name = row

    app_rows = db.execute(
        select(Application, Company, Job.job_name)
        .join(Company, Application.company_id == Company.company_id)
        .join(Job, Application.job_id == Job.job_id)
        .where(Application.student_id == student_id)
        .order_by(Application.application_id.desc())
    ).all()

    app_ids = [app.application_id for app, _, _ in app_rows]
    interviews_by_app: dict[int, list[StudentInterviewItem]] = {}
    if app_ids:
        interview_rows = db.execute(
            select(InterviewRecord)
            .where(InterviewRecord.application_id.in_(app_ids))
            .order_by(InterviewRecord.interview_date.desc())
        ).scalars().all()
        for iv in interview_rows:
            interviews_by_app.setdefault(iv.application_id, []).append(
                StudentInterviewItem(
                    interview_id=iv.interview_id,
                    interview_date=iv.interview_date,
                    selection_stage=iv.selection_stage,
                    questions=iv.questions,
                    reflection_memo=iv.reflection_memo,
                )
            )

    applications = [
        StudentApplicationItem(
            application_id=app.application_id,
            company_name=comp.company_name,
            location=comp.location,
            recruit_url=comp.recruit_url,
            job_name=job_name,
            application_type=app.application_type,
            status=app.status,
            interviews=interviews_by_app.get(app.application_id, []),
        )
        for app, comp, job_name in app_rows
    ]

    resumes = db.execute(
        select(Resume)
        .where(Resume.student_id == student_id)
        .order_by(Resume.updated_date.desc())
    ).scalars().all()

    memo_rows = db.execute(
        select(GuidanceMemo, Teacher.teacher_name)
        .join(Teacher, GuidanceMemo.teacher_id == Teacher.teacher_id)
        .where(GuidanceMemo.student_id == student_id)
        .order_by(GuidanceMemo.memo_id.desc())
    ).all()

    memos = [
        GuidanceMemoItem(
            memo_id=m.memo_id,
            student_id=m.student_id,
            teacher_id=m.teacher_id,
            teacher_name=t_name,
            memo_content=m.memo_content,
            created_at=m.created_at,
        )
        for m, t_name in memo_rows
    ]

    teachers = db.execute(select(Teacher).order_by(Teacher.teacher_id)).scalars().all()

    return StudentDetailResponse(
        student_id=student.student_id,
        student_name=student.student_name,
        class_name=class_name,
        department_name=department_name,
        faculty_name=faculty_name,
        teacher_name=teacher_name,
        enrollment_date=student.enrollment_date,
        expected_graduation_date=student.expected_graduation_date,
        applications=applications,
        resumes=[
            StudentResumeItem(
                resume_id=r.resume_id,
                self_pr=r.self_pr,
                personal_requests=r.personal_requests,
                created_date=r.created_date,
                updated_date=r.updated_date,
            )
            for r in resumes
        ],
        memos=memos,
        teachers=[TeacherResponse.model_validate(t) for t in teachers],
    )


@router.post(
    "/students/{student_id}/memos",
    response_model=GuidanceMemoItem,
    status_code=status.HTTP_201_CREATED,
)
def create_guidance_memo(
    student_id: str,
    payload: GuidanceMemoCreate,
    db: Session = Depends(get_db),
):
    student = db.execute(
        select(Student).where(Student.student_id == student_id)
    ).scalar_one_or_none()
    if student is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定された学生が見つかりません",
        )

    teacher = db.execute(
        select(Teacher).where(Teacher.teacher_id == payload.teacher_id)
    ).scalar_one_or_none()
    if teacher is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="指定された教員が見つかりません",
        )

    memo = GuidanceMemo(
        student_id=student_id,
        teacher_id=payload.teacher_id,
        memo_content=payload.memo_content,
        created_at=datetime.now(),
    )
    db.add(memo)
    db.commit()
    db.refresh(memo)

    return GuidanceMemoItem(
        memo_id=memo.memo_id,
        student_id=memo.student_id,
        teacher_id=memo.teacher_id,
        teacher_name=teacher.teacher_name,
        memo_content=memo.memo_content,
        created_at=memo.created_at,
    )


@router.delete("/memos/{memo_id}")
def delete_guidance_memo(memo_id: int, db: Session = Depends(get_db)):
    memo = db.execute(
        select(GuidanceMemo).where(GuidanceMemo.memo_id == memo_id)
    ).scalar_one_or_none()
    if memo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定された指導メモが見つかりません",
        )
    db.delete(memo)
    db.commit()
    return {"deleted": memo_id}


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