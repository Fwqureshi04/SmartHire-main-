import os
from flask import Flask, g, redirect, url_for
from dotenv import load_dotenv
from smarthire.db import init_db
from smarthire.security import init_security, role_required
from smarthire.auth import auth_bp

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret-key-change-me")

# Initialize database tables and security (CSRF + session user loader)
init_db()
init_security(app)

# Register Register/Login/Logout routes
app.register_blueprint(auth_bp)

@app.route("/")
def home():
    return redirect(url_for("auth.login"))

@app.route("/recruiter/dashboard")
@role_required("recruiter")
def recruiter_dashboard():
    return f"<h1>Recruiter Dashboard</h1><p>Welcome, {g.user['name']}!</p><a href='{url_for('auth.logout')}'>Logout</a>"

@app.route("/applicant/dashboard")
@role_required("applicant")
def applicant_dashboard():
    return f"<h1>Applicant Dashboard</h1><p>Welcome, {g.user['name']}!</p><a href='{url_for('auth.logout')}'>Logout</a>"

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
