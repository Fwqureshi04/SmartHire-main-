import json
import os
import re
import time
from pathlib import Path
import docx
import fitz  # PyMuPDF
import requests
from google import genai
from groq import Groq
from smarthire.db import get_connection

# ==========================================
# STEP 1: EXTRACT RESUME TEXT (PDF & DOCX)
# ==========================================
def extract_resume_text(file_path: str | Path) -> str:
    """Extract plain text from a .pdf (PyMuPDF) or .docx (python-docx) file."""
    path = Path(file_path)
    ext = path.suffix.lower()

    if ext == ".pdf":
        text_chunks = []
        with fitz.open(str(path)) as doc:
            for page in doc:
                text_chunks.append(page.get_text("text"))
        return "\n".join(text_chunks).strip()

    if ext == ".docx":
        doc = docx.Document(str(path))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n".join(paragraphs).strip()

    raise ValueError(f"Unsupported file format: {ext}")

# ==========================================
# STEP 2: 4-TIER AI FALLBACK & RETRY LOGIC
# ==========================================
def _call_gemini(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set")
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-3.5-flash",
        contents=prompt,
    )
    if not response.text:
        raise RuntimeError("Empty response from Gemini")
    return response.text.strip()

def _call_groq(prompt: str) -> str:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY not set")
    client = Groq(api_key=api_key)
    chat = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        timeout=15.0,
    )
    content = chat.choices[0].message.content
    if not content:
        raise RuntimeError("Empty response from Groq")
    return content.strip()

def _call_ollama(prompt: str) -> str:
    response = requests.post(
        "http://localhost:11434/api/generate",
        json={"model": "llama3.2", "prompt": prompt, "stream": False},
        timeout=120,
    )
    response.raise_for_status()
    text = response.json().get("response", "").strip()
    if not text:
        raise RuntimeError("Empty response from Ollama")
    return text

def _local_backup_parser(resume_text: str) -> str:
    """Tier 4 fallback: pure Python extraction so the screen never crashes."""
    email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", resume_text)
    phone_match = re.search(r"(\+?\d[\d\s\-()]{7,}\d)", resume_text)
    common_skills = [
        "Python", "SQL", "Flask", "Django", "JavaScript", "HTML", "CSS",
        "Java", "C++", "React", "Node.js", "Git", "Docker", "Machine Learning",
    ]
    found_skills = [
        s for s in common_skills if re.search(rf"\b{re.escape(s)}\b", resume_text, re.I)
    ]
    fallback_data = {
        "name": resume_text.splitlines()[0][:60] if resume_text.splitlines() else "Unknown Applicant",
        "email": email_match.group(0) if email_match else "",
        "phone": phone_match.group(0).strip() if phone_match else "",
        "skills": found_skills,
        "education": [],
        "experience": [],
        "projects": [],
        "score": 50,
        "strengths": ", ".join(found_skills) if found_skills else "Resume uploaded successfully.",
        "missing_skills": "Manual review recommended (AI offline fallback used).",
        "feedback": "Generated via local backup parser.",
    }
    return json.dumps(fallback_data)

def generate_ai_response(prompt: str, fallback_text: str = "", retries: int = 2) -> tuple[str, str]:
    """
    Calls AI in required order: 1. Gemini -> 2. Groq -> 3. Ollama -> 4. Local Backup.
    Returns (response_text, provider_used).
    """
    providers = [
        ("gemini", _call_gemini),
        ("groq", _call_groq),
        ("ollama", _call_ollama),
    ]

    for name, func in providers:
        for attempt in range(retries):
            try:
                result = func(prompt)
                return result, name
            except Exception as exc:
                print(f"[AI Warning] {name} attempt {attempt + 1} failed: {exc}")
                if attempt < retries - 1:
                    time.sleep(1.5)  # Brief wait before retry on rate limit/timeout

    print("[AI Warning] All AI providers failed. Using local backup parser.")
    return _local_backup_parser(fallback_text or prompt), "local_backup"

def _extract_json(raw_text: str) -> dict:
    """Strip markdown code fences if present and parse JSON safely."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)

def parse_and_score_resume(
    resume_id: int,
    application_id: int,
    resume_text: str,
    job_title: str,
    job_description: str,
    job_skills: str,
    min_exp: int,
) -> dict:
    # 1. Parse resume into structured JSON
    parse_prompt = f"""
Extract details from the following resume and return ONLY valid JSON with these exact keys:
{{
  "name": "string",
  "email": "string",
  "phone": "string",
  "skills": ["skill1", "skill2"],
  "education": [{{"institution": "string", "degree": "string", "field_of_study": "string", "start_year": "string", "end_year": "string"}}],
  "experience": [{{"company": "string", "role": "string", "duration": "string", "description": "string"}}],
  "projects": [{{"title": "string", "description": "string", "technologies": "string"}}]
}}

Resume Text:
{resume_text[:6000]}
"""
    raw_parse, parse_provider = generate_ai_response(parse_prompt, fallback_text=resume_text)
    try:
        parsed = _extract_json(raw_parse)
    except Exception:
        parsed = json.loads(_local_backup_parser(resume_text))
        parse_provider = "local_backup"

    # 2. Compare resume with job & score
    score_prompt = f"""
Compare the candidate's resume against the job requirements and return ONLY valid JSON with these exact keys:
{{
  "score": 85,
  "strengths": "string summarizing matching skills and experience",
  "missing_skills": "string listing missing required skills or 'None'",
  "explanation": "short 1-2 sentence explanation of the match score",
  "feedback": "actionable resume improvement feedback for the applicant"
}}

Job Title: {job_title}
Minimum Experience: {min_exp} years
Required Skills: {job_skills}
Job Description: {job_description}

Candidate Resume:
{resume_text[:6000]}
"""
    raw_score, score_provider = generate_ai_response(score_prompt, fallback_text=resume_text)
    try:
        scored = _extract_json(raw_score)
    except Exception:
        scored = json.loads(_local_backup_parser(resume_text))
        score_provider = "local_backup"

    # 3. Save to database
    score_val = max(0.0, min(100.0, float(scored.get("score", 50))))
    explanation = str(scored.get("explanation", "")).strip()
    feedback = str(scored.get("feedback", "")).strip()
    combined_feedback = f"Explanation: {explanation}\n\nImprovement Feedback: {feedback}".strip()

    with get_connection() as conn:
        conn.execute(
            "UPDATE resumes SET parsed_name = ?, parsed_email = ?, parsed_phone = ? WHERE id = ?",
            (
                str(parsed.get("name", ""))[:120],
                str(parsed.get("email", ""))[:120],
                str(parsed.get("phone", ""))[:50],
                resume_id,
            ),
        )

        for skill in parsed.get("skills", []):
            skill_name = str(skill).strip()
            if skill_name:
                conn.execute("INSERT OR IGNORE INTO skills (name) VALUES (?)", (skill_name,))
                s_row = conn.execute("SELECT id FROM skills WHERE name = ?", (skill_name,)).fetchone()
                if s_row:
                    conn.execute(
                        "INSERT OR IGNORE INTO resume_skills (resume_id, skill_id) VALUES (?, ?)",
                        (resume_id, s_row["id"]),
                    )

        for edu in parsed.get("education", []):
            if isinstance(edu, dict) and edu.get("institution"):
                conn.execute(
                    """INSERT INTO education (resume_id, institution, degree, field_of_study, start_year, end_year)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        resume_id,
                        str(edu.get("institution", "")),
                        str(edu.get("degree", "")),
                        str(edu.get("field_of_study", "")),
                        str(edu.get("start_year", "")),
                        str(edu.get("end_year", "")),
                    ),
                )

        for exp in parsed.get("experience", []):
            if isinstance(exp, dict) and (exp.get("company") or exp.get("role")):
                conn.execute(
                    """INSERT INTO experience (resume_id, company, role, duration, description)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        resume_id,
                        str(exp.get("company", "N/A")),
                        str(exp.get("role", "N/A")),
                        str(exp.get("duration", "")),
                        str(exp.get("description", "")),
                    ),
                )

        for proj in parsed.get("projects", []):
            if isinstance(proj, dict) and proj.get("title"):
                conn.execute(
                    """INSERT INTO projects (resume_id, title, description, technologies)
                       VALUES (?, ?, ?, ?)""",
                    (
                        resume_id,
                        str(proj.get("title", "")),
                        str(proj.get("description", "")),
                        str(proj.get("technologies", "")),
                    ),
                )

        conn.execute(
            """INSERT OR REPLACE INTO ai_assessments
               (application_id, score, strengths, missing_skills, feedback)
               VALUES (?, ?, ?, ?, ?)""",
            (
                application_id,
                score_val,
                str(scored.get("strengths", "")),
                str(scored.get("missing_skills", "")),
                combined_feedback,
            ),
        )
        conn.commit()

    return {
        "parsed": parsed,
        "scored": scored,
        "provider": f"{parse_provider} / {score_provider}",
    }
