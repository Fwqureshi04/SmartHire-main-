import uuid
from pathlib import Path
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from smarthire.db import execute_query, fetch_all, fetch_one, get_connection
from smarthire.security import role_required
from smarthire.ai_services import extract_resume_text, parse_and_score_resume

jobs_bp = Blueprint("jobs", __name__)
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "storage" / "uploads"
ALLOWED_EXTENSIONS = {".pdf", ".docx"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB


# Helper 1: Breaks comma-separated skills into 'skills' and 'job_skills' tables
def _sync_job_skills(job_id: int, skills_raw: str) -> None:
    skill_names = {s.strip() for s in skills_raw.split(",") if s.strip()}
    with get_connection() as conn:
        conn.execute("DELETE FROM job_skills WHERE job_id = ?", (job_id,))
        for name in skill_names:
            conn.execute("INSERT OR IGNORE INTO skills (name) VALUES (?)", (name,))
            row = conn.execute("SELECT id FROM skills WHERE name = ?", (name,)).fetchone()
            if row:
                conn.execute(
                    "INSERT OR IGNORE INTO job_skills (job_id, skill_id) VALUES (?, ?)",
                    (job_id, row["id"]),
                )
        conn.commit()

# Helper 2: Joins 'skills' + 'job_skills' back into readable text for the HTML table
def _get_job_skills_text(job_id: int) -> str:
    rows = fetch_all(
        """SELECT s.name FROM skills s
           JOIN job_skills js ON s.id = js.skill_id
           WHERE js.job_id = ? ORDER BY s.name""",
        (job_id,),
    )
    return ", ".join(r["name"] for r in rows)

# REQUIREMENT: See only that recruiter's own jobs
@jobs_bp.route("/recruiter/jobs")
@role_required("recruiter")
def recruiter_jobs():
    jobs = fetch_all(
        "SELECT * FROM jobs WHERE recruiter_id = ? ORDER BY created_at DESC",
        (g.user["id"],),
    )
    job_list = []
    for j in jobs:
        item = dict(j)
        item["skills"] = _get_job_skills_text(j["id"])
        job_list.append(item)
    return render_template("recruiter/dashboard.html", jobs=job_list)

# REQUIREMENT: Create a job with title, description, required skills, and minimum experience
@jobs_bp.route("/recruiter/jobs/create", methods=["GET", "POST"])
@role_required("recruiter")
def create_job():

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        skills = request.form.get("skills", "").strip()
        min_exp = request.form.get("minimum_experience", "0").strip()

        if not title or not description or not skills:
            flash("Title, description, and required skills are mandatory.", "danger")
        else:
            job_id = execute_query(
                """INSERT INTO jobs (title, description, minimum_experience, status, recruiter_id)
                   VALUES (?, ?, ?, 'open', ?)""",
                (title, description, int(min_exp or 0), g.user["id"]),
            )
            _sync_job_skills(job_id, skills)
            flash("Job posted successfully!", "success")
            return redirect(url_for("jobs.recruiter_jobs"))

    return render_template("recruiter/job_form.html", job=None, skills="")

# REQUIREMENT: Edit the job (only if it belongs to this recruiter)
@jobs_bp.route("/recruiter/jobs/<int:job_id>/edit", methods=["GET", "POST"])
@role_required("recruiter")
def edit_job(job_id: int):
    job = fetch_one("SELECT * FROM jobs WHERE id = ? AND recruiter_id = ?", (job_id, g.user["id"]))
    if not job:
        abort(404)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        skills = request.form.get("skills", "").strip()
        min_exp = request.form.get("minimum_experience", "0").strip()

        if not title or not description or not skills:
            flash("Title, description, and required skills are mandatory.", "danger")
        else:
            execute_query(
                """UPDATE jobs SET title = ?, description = ?, minimum_experience = ?
                   WHERE id = ? AND recruiter_id = ?""",
                (title, description, int(min_exp or 0), job_id, g.user["id"]),
            )
            _sync_job_skills(job_id, skills)
            flash("Job updated successfully!", "success")
            return redirect(url_for("jobs.recruiter_jobs"))

    return render_template("recruiter/job_form.html", job=job, skills=_get_job_skills_text(job_id))

# REQUIREMENT: Close the job / Reopen the job
@jobs_bp.route("/recruiter/jobs/<int:job_id>/status", methods=["POST"])
@role_required("recruiter")
def toggle_job_status(job_id: int):
    job = fetch_one("SELECT id, status FROM jobs WHERE id = ? AND recruiter_id = ?", (job_id, g.user["id"]))
    if not job:
        abort(404)
    new_status = "closed" if job["status"] == "open" else "open"
    execute_query("UPDATE jobs SET status = ? WHERE id = ?", (new_status, job_id))
    flash(f"Job status changed to {new_status}.", "info")
    return redirect(url_for("jobs.recruiter_jobs"))

# REQUIREMENT: Delete the job
@jobs_bp.route("/recruiter/jobs/<int:job_id>/delete", methods=["POST"])
@role_required("recruiter")
def delete_job(job_id: int):
    job = fetch_one("SELECT id FROM jobs WHERE id = ? AND recruiter_id = ?", (job_id, g.user["id"]))
    if not job:
        abort(404)
    execute_query("DELETE FROM jobs WHERE id = ?", (job_id,))
    flash("Job deleted.", "info")
    return redirect(url_for("jobs.recruiter_jobs"))

@jobs_bp.route("/recruiter/jobs/<int:job_id>/applicants")
@role_required("recruiter")
def view_applicants(job_id: int):
    job = fetch_one("SELECT * FROM jobs WHERE id = ? AND recruiter_id = ?", (job_id, g.user["id"]))
    if not job:
        abort(404)

    apps = fetch_all(
        """SELECT a.id AS application_id, a.status, a.applied_date,
                  u.id AS applicant_id, u.name AS user_name, u.email AS user_email,
                  ai.score, ai.strengths, ai.missing_skills, ai.feedback
           FROM applications a
           JOIN users u ON a.applicant_id = u.id
           LEFT JOIN ai_assessments ai ON a.id = ai.application_id
           WHERE a.job_id = ?
           ORDER BY COALESCE(ai.score, 0) DESC""",
        (job_id,),
    )

    candidates = []
    for row in apps:
        item = dict(row)
        resume = fetch_one(
            "SELECT * FROM resumes WHERE applicant_id = ? ORDER BY uploaded_at DESC LIMIT 1",
            (row["applicant_id"],),
        )
        if resume:
            skill_rows = fetch_all(
                """SELECT s.name FROM skills s
                   JOIN resume_skills rs ON s.id = rs.skill_id
                   WHERE rs.resume_id = ? ORDER BY s.name""",
                (resume["id"],),
            )
            item["parsed_skills"] = ", ".join(s["name"] for s in skill_rows)
            item["parsed_phone"] = resume["parsed_phone"]
        else:
            item["parsed_skills"] = ""
            item["parsed_phone"] = ""
        candidates.append(item)

    return render_template("recruiter/applicants.html", job=job, candidates=candidates)

# 1. APPLICANT JOB LIST (Only shows 'open' jobs)
@jobs_bp.route("/applicant/jobs")
@role_required("applicant")
def applicant_jobs():
    open_jobs = fetch_all("SELECT * FROM jobs WHERE status = 'open' ORDER BY created_at DESC")
    applied_rows = fetch_all("SELECT job_id FROM applications WHERE applicant_id = ?", (g.user["id"],))
    applied_ids = {r["job_id"] for r in applied_rows}

    job_list = []
    for j in open_jobs:
        item = dict(j)
        item["skills"] = _get_job_skills_text(j["id"])
        item["already_applied"] = j["id"] in applied_ids
        job_list.append(item)

    return render_template("applicant/dashboard.html", jobs=job_list)

# 2. APPLY & UPLOAD RESUME (.pdf / .docx up to 5 MB)
@jobs_bp.route("/applicant/jobs/<int:job_id>/apply", methods=["GET", "POST"])
@role_required("applicant")
def apply_job(job_id: int):
    job = fetch_one("SELECT * FROM jobs WHERE id = ? AND status = 'open'", (job_id,))
    if not job:
        flash("This job is closed or does not exist.", "danger")
        return redirect(url_for("jobs.applicant_jobs"))

    existing = fetch_one(
        "SELECT id FROM applications WHERE applicant_id = ? AND job_id = ?",
        (g.user["id"], job_id),
    )
    if existing:
        flash("You have already applied to this job.", "warning")
        return redirect(url_for("jobs.applicant_jobs"))

    if request.method == "POST":
        uploaded = request.files.get("resume")
        if not uploaded or not uploaded.filename:
            flash("Please upload a resume file (.pdf or .docx).", "danger")
            return render_template("applicant/apply.html", job=job)

        ext = Path(uploaded.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            flash("Invalid file type. Only .pdf and .docx files are allowed.", "danger")
            return render_template("applicant/apply.html", job=job)

        uploaded.seek(0, 2)
        file_size = uploaded.tell()
        uploaded.seek(0)
        if file_size > MAX_FILE_SIZE:
            flash("File is too large. Maximum allowed size is 5 MB.", "danger")
            return render_template("applicant/apply.html", job=job)

        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        random_filename = f"{uuid.uuid4().hex}{ext}"
        save_path = UPLOAD_DIR / random_filename
        uploaded.save(str(save_path))

        extracted_text = extract_resume_text(save_path) 
        relative_path = f"storage/uploads/{random_filename}"
        resume_id = execute_query(
            "INSERT INTO resumes (applicant_id, file_path, extracted_text) VALUES (?, ?, ?)",
            (g.user["id"], relative_path, extracted_text),
        )
        application_id = execute_query(
            "INSERT INTO applications (applicant_id, job_id, status) VALUES (?, ?, 'applied')",
            (g.user["id"], job_id),
        )
         # Parse resume JSON & score against job requirements
        job_skills = _get_job_skills_text(job_id)
        parse_and_score_resume(
            resume_id=resume_id,
            application_id=application_id,
            resume_text=extracted_text,
            job_title=job["title"],
            job_description=job["description"],
            job_skills=job_skills,
            min_exp=job["minimum_experience"],
        )

        flash("Application submitted and analyzed by AI!", "success")
        return redirect(url_for("jobs.applicant_jobs"))

    return render_template("applicant/apply.html", job=job)