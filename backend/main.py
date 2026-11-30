import hashlib
import os
import shutil
from contextlib import asynccontextmanager, contextmanager
from typing import Optional

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field

DATABASE_URL = os.getenv("DATABASE_URL")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
ADMIN_TOKEN = hashlib.sha256(f"{ADMIN_PASSWORD}_resume_salt".encode()).hexdigest()

UPLOAD_DIR = "/app/uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@contextmanager
def get_db():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    name_fa VARCHAR(150) DEFAULT 'نام و نام خانوادگی شما',
                    name_en VARCHAR(150) DEFAULT 'Your Full Name',
                    role_fa VARCHAR(200) DEFAULT 'توسعه‌دهنده وب و علاقه‌مند به DevOps',
                    role_en VARCHAR(200) DEFAULT 'Web Developer & DevOps Enthusiast',
                    bio_fa TEXT DEFAULT 'علاقه‌مند به ساخت سرویس‌های سریع، لینوکس و داکر.',
                    bio_en TEXT DEFAULT 'Passionate about building fast services, Linux, and Docker.',
                    photo_url TEXT DEFAULT '',
                    pdf_fa_path TEXT DEFAULT '',
                    pdf_en_path TEXT DEFAULT '',
                    pdf_downloads INTEGER DEFAULT 0
                );
                INSERT INTO profile (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

                CREATE TABLE IF NOT EXISTS resume_items (
                    id SERIAL PRIMARY KEY,
                    category VARCHAR(50) NOT NULL,
                    title_fa VARCHAR(200) NOT NULL,
                    title_en VARCHAR(200) NOT NULL,
                    subtitle_fa VARCHAR(200) DEFAULT '',
                    subtitle_en VARCHAR(200) DEFAULT '',
                    description_fa TEXT DEFAULT '',
                    description_en TEXT DEFAULT '',
                    meta VARCHAR(150) DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS posts (
                    id SERIAL PRIMARY KEY,
                    title_fa VARCHAR(250) NOT NULL,
                    title_en VARCHAR(250) NOT NULL,
                    content_fa TEXT NOT NULL,
                    content_en TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    email VARCHAR(150) NOT NULL,
                    message TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS download_logs (
                    id SERIAL PRIMARY KEY,
                    lang VARCHAR(10) NOT NULL,
                    client_info VARCHAR(255) DEFAULT '',
                    downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            conn.commit()
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


def verify_admin(x_admin_token: Optional[str] = Header(None)):
    if x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="دسترسی غیرمجاز")


# --- مدل‌های ورودی ---
class LoginRequest(BaseModel):
    password: str

class ProfileUpdate(BaseModel):
    name_fa: str
    name_en: str
    role_fa: str
    role_en: str
    bio_fa: str
    bio_en: str

class ResumeItemCreate(BaseModel):
    category: str  # experience | education | project | skill
    title_fa: str
    title_en: str
    subtitle_fa: str = ""
    subtitle_en: str = ""
    description_fa: str = ""
    description_en: str = ""
    meta: str = ""

class PostCreate(BaseModel):
    title_fa: str
    title_en: str
    content_fa: str
    content_en: str

class ContactForm(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    message: str = Field(..., min_length=5, max_length=2000)


# --- مسیرهای عمومی ---
@app.get("/api/health")
def health():
    return {"status": "healthy"}


@app.get("/api/public/data")
def get_public_data():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM profile WHERE id = 1;")
            profile = cur.fetchone()
            cur.execute("SELECT * FROM resume_items ORDER BY id DESC;")
            items = cur.fetchall()
            cur.execute("SELECT * FROM posts ORDER BY created_at DESC;")
            posts = cur.fetchall()
    return {"profile": profile, "items": items, "posts": posts}


@app.post("/api/contact")
def submit_contact(form: ContactForm):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO messages (name, email, message) VALUES (%s, %s, %s) RETURNING id;",
                (form.name, form.email, form.message),
            )
            conn.commit()
    return {"status": "ok", "detail": "پیام شما با موفقیت ثبت شد."}


@app.get("/api/resume/download/{lang}")
def download_pdf(lang: str, request: Request):
    col = "pdf_en_path" if lang == "en" else "pdf_fa_path"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {col} FROM profile WHERE id = 1;")
            row = cur.fetchone()
            file_path = row[col] if row else ""
            if not file_path or not os.path.exists(file_path):
                raise HTTPException(status_code=404, detail="فایل رزومه هنوز آپلود نشده است.")
            cur.execute("UPDATE profile SET pdf_downloads = pdf_downloads + 1 WHERE id = 1;")
            ua = request.headers.get("user-agent", "Unknown")[:100]
            cur.execute("INSERT INTO download_logs (lang, client_info) VALUES (%s, %s);", (lang.upper(), ua))
            conn.commit()
    return FileResponse(file_path, media_type="application/pdf", filename=f"Resume_{lang.upper()}.pdf")


# --- مسیرهای مدیریت (نیازمند رمز عبور) ---
@app.post("/api/admin/login")
def admin_login(data: LoginRequest):
    if data.password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="رمز عبور اشتباه است.")
    return {"token": ADMIN_TOKEN}


@app.get("/api/admin/overview", dependencies=[Depends(verify_admin)])
def admin_overview():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM messages ORDER BY created_at DESC;")
            messages = cur.fetchall()
            cur.execute("SELECT * FROM download_logs ORDER BY downloaded_at DESC LIMIT 20;")
            downloads = cur.fetchall()
            cur.execute("SELECT pdf_downloads FROM profile WHERE id = 1;")
            total_downloads = cur.fetchone()["pdf_downloads"]
    return {"messages": messages, "downloads": downloads, "total_downloads": total_downloads}


@app.put("/api/admin/profile", dependencies=[Depends(verify_admin)])
def update_profile(data: ProfileUpdate):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE profile SET name_fa=%s, name_en=%s, role_fa=%s, role_en=%s, bio_fa=%s, bio_en=%s
                WHERE id = 1;
            """, (data.name_fa, data.name_en, data.role_fa, data.role_en, data.bio_fa, data.bio_en))
            conn.commit()
    return {"status": "ok"}


@app.post("/api/admin/upload/photo", dependencies=[Depends(verify_admin)])
def upload_photo(file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="فرمت عکس باید jpg، png یا webp باشد.")
    dest = os.path.join(UPLOAD_DIR, f"profile{ext}")
    with open(dest, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    url = f"/uploads/profile{ext}"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE profile SET photo_url=%s WHERE id = 1;", (url,))
            conn.commit()
    return {"photo_url": url}


@app.post("/api/admin/upload/pdf/{lang}", dependencies=[Depends(verify_admin)])
def upload_pdf(lang: str, file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="فقط فایل PDF مجاز است.")
    dest = os.path.join(UPLOAD_DIR, f"resume_{lang}.pdf")
    with open(dest, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    col = "pdf_en_path" if lang == "en" else "pdf_fa_path"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE profile SET {col}=%s WHERE id = 1;", (dest,))
            conn.commit()
    return {"status": "ok"}


@app.post("/api/admin/items", dependencies=[Depends(verify_admin)])
def add_resume_item(item: ResumeItemCreate):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO resume_items (category, title_fa, title_en, subtitle_fa, subtitle_en, description_fa, description_en, meta)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id;
            """, (item.category, item.title_fa, item.title_en, item.subtitle_fa, item.subtitle_en, item.description_fa, item.description_en, item.meta))
            conn.commit()
    return {"status": "ok"}


@app.delete("/api/admin/items/{item_id}", dependencies=[Depends(verify_admin)])
def delete_resume_item(item_id: int):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM resume_items WHERE id = %s;", (item_id,))
            conn.commit()
    return {"status": "ok"}


@app.post("/api/admin/posts", dependencies=[Depends(verify_admin)])
def create_post(post: PostCreate):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO posts (title_fa, title_en, content_fa, content_en)
                VALUES (%s, %s, %s, %s) RETURNING id;
            """, (post.title_fa, post.title_en, post.content_fa, post.content_en))
            conn.commit()
    return {"status": "ok"}


@app.delete("/api/admin/posts/{post_id}", dependencies=[Depends(verify_admin)])
def delete_post(post_id: int):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM posts WHERE id = %s;", (post_id,))
            conn.commit()
    return {"status": "ok"}