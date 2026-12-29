import secrets
from functools import wraps
from flask import abort, flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from smarthire.db import fetch_one

# 1. Password Hashing
def hash_password(plain_password: str) -> str:
    """Hash a plain-text password securely."""
    return generate_password_hash(plain_password)

def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password against its stored hash."""
    return check_password_hash(password_hash, plain_password)

# 2. CSRF Protection
def generate_csrf_token() -> str:
    """Generate and store a CSRF token in the user session."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]

def validate_csrf() -> None:
    """Check the CSRF token on every POST request."""
    if request.method == "POST":
        session_token = session.get("_csrf_token")
        form_token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
        if not session_token or not form_token or not secrets.compare_digest(session_token, form_token):
            abort(403, description="Invalid or missing CSRF token.")

# 3. Session Management
def login_user(user_id: int, role: str) -> None:
    """Remember the logged-in user and role in the session."""
    session.clear()
    session["user_id"] = user_id
    session["role"] = role
    generate_csrf_token()

def logout_user() -> None:
    """Clear the user session on logout."""
    session.clear()

def load_logged_in_user() -> None:
    """Load the current user from the database into flask.g before each request."""
    user_id = session.get("user_id")
    if user_id is None:
        g.user = None
    else:
        g.user = fetch_one("SELECT id, name, email, role FROM users WHERE id = ?", (user_id,))
        if g.user is None:
            session.clear()

# 4. Route & Role Protection Decorators
def login_required(view):
    """Block access if the user is logged out."""
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if getattr(g, "user", None) is None:
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("login"))  # Update 'login' if your route uses a blueprint (e.g. 'auth.login')
        return view(*args, **kwargs)
    return wrapped_view

def role_required(*allowed_roles: str):
    """Block access if the user is logged out or has the wrong role."""
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if getattr(g, "user", None) is None:
                flash("Please log in to access this page.", "warning")
                return redirect(url_for("login"))
            if g.user["role"] not in allowed_roles:
                abort(403, description="You do not have permission to access this page.")
            return view(*args, **kwargs)
        return wrapped_view
    return decorator

# Helper to wire security hooks directly into your Flask app
def init_security(app) -> None:
    """Register global CSRF checks, user loader, and template CSRF helper."""
    app.before_request(load_logged_in_user)
    app.before_request(validate_csrf)
    app.jinja_env.globals["csrf_token"] = generate_csrf_token
