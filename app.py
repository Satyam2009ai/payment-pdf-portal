import csv
import html
import io
import os
import sqlite3
import uuid
import zipfile
from datetime import datetime, timedelta
from flask import Flask, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "database.db")

# Delete karne ke liye Admin PIN (Render ke Environment Variables mein change kar sakte hain)
ADMIN_PIN = os.environ.get("ADMIN_PIN", "1234")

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
                uploaded_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


init_db()


def get_ist_time():
    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    return ist_now.strftime("%d %b %Y, %I:%M %p")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/submissions", methods=["GET"])
def get_submissions():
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
    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.execute(
            "INSERT INTO submissions (name, filename, uploaded_at) VALUES (?, ?, ?)",
            (name, stored_filename, uploaded_at),
        )
        conn.commit()

    return jsonify({"message": "Payment PDF successfully upload ho gaya!"}), 201


@app.route("/view/<path:filename>")
def view_pdf(filename):
    return send_from_directory(
        UPLOAD_FOLDER,
        filename,
        as_attachment=False,
        mimetype="application/pdf",
    )


@app.route("/download/<int:item_id>")
def download_pdf(item_id):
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
    pin = request.headers.get("X-Admin-Pin", "")
    if pin != ADMIN_PIN:
        return jsonify({"error": "Galat Admin PIN!"}), 403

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
    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, name, filename, uploaded_at FROM submissions ORDER BY id ASC"
        ).fetchall()

    zip_buffer = io.BytesIO()
    csv_buffer = io.StringIO()
    csv_writer = csv.writer(csv_buffer)
    csv_writer.writerow(["S.No", "Student Name", "PDF File", "Uploaded At (IST)"])

    html_rows = []

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, row in enumerate(rows, start=1):
            safe_student = secure_filename(row["name"]) or f"student_{idx}"
            clean_pdf_name = f"{idx:02d}_{safe_student}.pdf"
            file_path = os.path.join(UPLOAD_FOLDER, row["filename"])

            if os.path.exists(file_path):
                zf.write(file_path, arcname=f"pdfs/{clean_pdf_name}")

            csv_writer.writerow([idx, row["name"], clean_pdf_name, row["uploaded_at"]])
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

        # Excel/CSV summary sheet add karein
        zf.writestr("Payment_List.csv", csv_buffer.getvalue().encode("utf-8-sig"))

        # Offline HTML Verification Sheet (Name left, PDF button right)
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
