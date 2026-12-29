from flask import Blueprint, flash, redirect, render_template, request, url_for
from smarthire.db import execute_query, fetch_one
from smarthire.security import hash_password, login_user, logout_user, verify_password

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        role = request.form.get("role", "").strip().lower()

        if not all([name, email, password, confirm_password, role]):
            flash("All fields marked with * are required.", "danger")
        elif role not in ("recruiter", "applicant"):
            flash("Role must be Recruiter or Applicant.", "danger")
        elif len(password) < 8:
            flash("Password must be at least 8 characters long.", "danger")
        elif password != confirm_password:
            flash("Password and Confirm Password do not match.", "danger")
        elif fetch_one("SELECT id FROM users WHERE email = ?", (email,)):
            flash("An account with this email already exists.", "danger")
        else:
            pw_hash = hash_password(password)
            execute_query(
                "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
                (name, email, pw_hash, role),
            )
            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("auth.login"))

    return render_template("auth/register.html")

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = fetch_one("SELECT id, password_hash, role FROM users WHERE email = ?", (email,))
        if user is None or not verify_password(password, user["password_hash"]):
            flash("Invalid email or password.", "danger")
        else:
            login_user(user["id"], user["role"])
            if user["role"] == "recruiter":
                return redirect(url_for("recruiter_dashboard"))
            return redirect(url_for("applicant_dashboard"))

    return render_template("auth/login.html")

@auth_bp.route("/logout", methods=["POST", "GET"])
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
