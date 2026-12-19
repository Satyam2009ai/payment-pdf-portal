import csv
import html
import io
import os
import secrets
import sqlite3
import uuid
import zipfile
from datetime import datetime, timedelta
from flask import Flask, jsonify, render_template, request, send_file, send_from_directory, session
from werkzeug.utils import secure_filename

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "database.db")

# Admin PIN aur Session Key (Render ke Environment Variables mein change kar sakte hain)
ADMIN_PIN = os.environ.get("ADMIN_PIN", "1234")
app.secret_key = os.environ.get("SECRET_KEY", "final-payment-portal-secret-2026")

# Max PDF size: 10 MB
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def init_db():
    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                filename TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                edit_token TEXT NOT NULL DEFAULT ''
            )
            """
        )
        # Agar purana database already bana hai toh edit_token column add kar dega
        cols = [row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()]
        if "edit_token" not in cols:
            conn.execute("ALTER TABLE submissions ADD COLUMN edit_token TEXT NOT NULL DEFAULT ''")
        conn.commit()


init_db()


def get_ist_time():
    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    return ist_now.strftime("%d %b %Y, %I:%M %p")


def is_admin():
    return bool(session.get("is_admin", False))


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/admin/status", methods=["GET"])
def admin_status():
    return jsonify({"is_admin": is_admin()})


@app.route("/api/admin/login", methods=["POST"])
def admin_login():
    data = request.get_json(silent=True) or {}
    pin = str(data.get("pin", "")).strip()
    if pin != ADMIN_PIN:
        return jsonify({"error": "Galat Admin PIN! Dobara try karein."}), 403

    session["is_admin"] = True
    return jsonify({"message": "Admin login successful!", "is_admin": True}), 200


@app.route("/api/admin/logout", methods=["POST"])
def admin_logout():
    session.pop("is_admin", None)
    return jsonify({"message": "Logged out", "is_admin": False}), 200


@app.route("/api/submissions", methods=["GET"])
def get_submissions():
    if not is_admin():
        return jsonify({"error": "Unauthorized"}), 401

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, name, filename, uploaded_at FROM submissions ORDER BY id DESC"
        ).fetchall()

    data = [dict(row) for row in rows]
    return jsonify({"count": len(data), "submissions": data})


@app.route("/api/upload", methods=["POST"])
def upload_payment():
    name = request.form.get("name", "").strip()
    pdf_file = request.files.get("pdf")

    if not name:
        return jsonify({"error": "Apna naam likhna zaroori hai."}), 400

    if not pdf_file or not pdf_file.filename:
        return jsonify({"error": "PDF file select karein."}), 400

    if not pdf_file.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Sirf .pdf file hi allow hai."}), 400

    safe_name = secure_filename(name) or "student"
    unique_tag = uuid.uuid4().hex[:8]
    stored_filename = f"{safe_name}_{unique_tag}.pdf"
    save_path = os.path.join(UPLOAD_FOLDER, stored_filename)
    pdf_file.save(save_path)

    uploaded_at = get_ist_time()
    edit_token = secrets.token_urlsafe(16)

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        cur = conn.execute(
            "INSERT INTO submissions (name, filename, uploaded_at, edit_token) VALUES (?, ?, ?, ?)",
            (name, stored_filename, uploaded_at, edit_token),
        )
        new_id = cur.lastrowid
        conn.commit()

    return jsonify(
        {
            "id": new_id,
            "name": name,
            "filename": stored_filename,
            "uploaded_at": uploaded_at,
            "edit_token": edit_token,
            "message": "Aapka Final Payment PDF successfully submit ho gaya hai!",
        }
    ), 201


@app.route("/api/edit/<int:item_id>", methods=["POST"])
def edit_payment(item_id):
    token = request.form.get("edit_token", "").strip()
    new_name = request.form.get("name", "").strip()
    pdf_file = request.files.get("pdf")

    if not new_name:
        return jsonify({"error": "Apna naam likhna zaroori hai."}), 400

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, name, filename, edit_token FROM submissions WHERE id = ?",
            (item_id,),
        ).fetchone()

        if not row:
            return jsonify({"error": "Submission record nahi mila."}), 404

        if not is_admin() and (not token or token != row["edit_token"]):
            return jsonify({"error": "Aap is entry ko edit nahi kar sakte."}), 403

        stored_filename = row["filename"]

        # Agar naya PDF upload kiya hai toh purana hata kar naya save karein
        if pdf_file and pdf_file.filename:
            if not pdf_file.filename.lower().endswith(".pdf"):
                return jsonify({"error": "Sirf .pdf file hi allow hai."}), 400

            safe_name = secure_filename(new_name) or "student"
            unique_tag = uuid.uuid4().hex[:8]
            new_filename = f"{safe_name}_{unique_tag}.pdf"
            pdf_file.save(os.path.join(UPLOAD_FOLDER, new_filename))

            old_path = os.path.join(UPLOAD_FOLDER, stored_filename)
            if os.path.exists(old_path):
                os.remove(old_path)

            stored_filename = new_filename

        uploaded_at = get_ist_time()
        conn.execute(
            "UPDATE submissions SET name = ?, filename = ?, uploaded_at = ? WHERE id = ?",
            (new_name, stored_filename, uploaded_at, item_id),
        )
        conn.commit()

    return jsonify(
        {
            "id": item_id,
            "name": new_name,
            "filename": stored_filename,
            "uploaded_at": uploaded_at,
            "message": "Aapka Payment PDF successfully update ho gaya hai!",
        }
    ), 200


@app.route("/view/<path:filename>")
def view_pdf(filename):
    if not is_admin():
        token = request.args.get("token", "").strip()
        if not token:
            return "Unauthorized", 403
        with sqlite3.connect(DB_PATH, timeout=15) as conn:
            row = conn.execute(
                "SELECT id FROM submissions WHERE filename = ? AND edit_token = ?",
                (filename, token),
            ).fetchone()
        if not row:
            return "Unauthorized", 403

    return send_from_directory(
        UPLOAD_FOLDER,
        filename,
        as_attachment=False,
        mimetype="application/pdf",
    )


@app.route("/download/<int:item_id>")
def download_pdf(item_id):
    if not is_admin():
        return "Unauthorized", 403

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT name, filename FROM submissions WHERE id = ?", (item_id,)
        ).fetchone()

    if not row:
        return "Record nahi mila", 404

    clean_download_name = f"{secure_filename(row['name']) or 'student'}_Payment.pdf"
    return send_from_directory(
        UPLOAD_FOLDER,
        row["filename"],
        as_attachment=True,
        download_name=clean_download_name,
    )


@app.route("/api/delete/<int:item_id>", methods=["DELETE"])
def delete_submission(item_id):
    if not is_admin():
        return jsonify({"error": "Sirf Admin delete kar sakta hai!"}), 403

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT filename FROM submissions WHERE id = ?", (item_id,)
        ).fetchone()

        if not row:
            return jsonify({"error": "Record nahi mila."}), 404

        file_path = os.path.join(UPLOAD_FOLDER, row["filename"])
        if os.path.exists(file_path):
            os.remove(file_path)

        conn.execute("DELETE FROM submissions WHERE id = ?", (item_id,))
        conn.commit()

    return jsonify({"message": "Entry delete ho gayi."}), 200


@app.route("/export/zip")
def export_all_zip():
    if not is_admin():
        return "Unauthorized", 403

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, name, filename, uploaded_at FROM submissions ORDER BY id ASC"
        ).fetchall()

    zip_buffer = io.BytesIO()
    csv_buffer = io.StringIO()
    csv_writer = csv.writer(csv_buffer)
    csv_writer.writerow(["S.No", "Student Name", "Status", "PDF File", "Uploaded At (IST)"])

    html_rows = []

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, row in enumerate(rows, start=1):
            safe_student = secure_filename(row["name"]) or f"student_{idx}"
            clean_pdf_name = f"{idx:02d}_{safe_student}.pdf"
            file_path = os.path.join(UPLOAD_FOLDER, row["filename"])

            if os.path.exists(file_path):
                zf.write(file_path, arcname=f"pdfs/{clean_pdf_name}")

            csv_writer.writerow([idx, row["name"], "Submitted", clean_pdf_name, row["uploaded_at"]])
            html_rows.append(
                f"""
                <tr>
                    <td>{idx}</td>
                    <td><strong>{html.escape(row['name'])}</strong><br><small>{html.escape(row['uploaded_at'])}</small></td>
                    <td style="text-align:right;">
                        <a href="pdfs/{html.escape(clean_pdf_name)}" target="_blank" class="btn">View / Open PDF</a>
                    </td>
                </tr>
                """
            )

        zf.writestr("Payment_List.csv", csv_buffer.getvalue().encode("utf-8-sig"))

        offline_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Final Payment Verification Sheet</title>
<style>
    body {{ font-family: Arial, sans-serif; max-width: 900px; margin: 30px auto; padding: 0 16px; color: #111; }}
    h2 {{ margin-bottom: 6px; }}
    p {{ color: #555; margin-top: 0; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 20px; }}
    th, td {{ padding: 12px; border-bottom: 1px solid #ddd; text-align: left; }}
    th {{ background: #f4f6f8; }}
    small {{ color: #666; }}
    .btn {{ background: #2563eb; color: #fff; text-decoration: none; padding: 7px 14px; border-radius: 6px; font-size: 14px; display: inline-block; }}
</style>
</head>
<body>
    <h2>Final Payment Verification List</h2>
    <p>Total Submissions: {len(rows)} | Exported: {get_ist_time()}</p>
    <table>
        <thead>
            <tr>
                <th style="width: 60px;">#</th>
                <th>Student Name</th>
                <th style="text-align:right;">Attached PDF</th>
            </tr>
        </thead>
        <tbody>
            {''.join(html_rows)}
        </tbody>
    </table>
</body>
</html>"""
        zf.writestr("Verification_Sheet.html", offline_html.encode("utf-8"))

    zip_buffer.seek(0)
    return send_file(
        zip_buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name="All_Final_Payments.zip",
    )


@app.errorhandler(413)
def file_too_large(e):
    return jsonify({"error": "PDF file 10 MB se chhoti honi chahiye."}), 413


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
