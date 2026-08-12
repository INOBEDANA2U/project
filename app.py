from flask import Flask, render_template, request, redirect, url_for, flash
import sqlite3
from pathlib import Path

app = Flask(__name__)
app.secret_key = "guard-posting-local"
DB = Path(__file__).with_name("guard_posting.db")

BARRACKS = ["Florendo Hall", "Regis Hall", "Enrile Hall"]
FLOORS = ["4th Floor", "3rd Floor", "2nd Floor", "1st Floor"]

# Barracks Guard per floor
BARRACKS_POSTS = ["FI", "AFI", "CCQ", "ACCQ"] + [f"Sentinel {i}" for i in range(1, 7)]

# Separate Interior Guard
INTERIOR_POSTS = [
    "CAL1", "CAL2", "CAMO 1", "CAMO 2", "CEMA", "CAMOD",
    "OD", "OG1", "OG2", "SG1", "SG2", "RCCQ", "ARCCQ",
    "CCHC", "ACCHC", "HCFI"
]

# 2230H-0400H = 330 minutes / 6 = 55 minutes each
SENTINEL_TIMES = [
    ("2230H", "2325H"),
    ("2325H", "0020H"),
    ("0020H", "0115H"),
    ("0115H", "0210H"),
    ("0210H", "0305H"),
    ("0305H", "0400H"),
]

def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS personnel (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        serial_number TEXT NOT NULL UNIQUE,
        company TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Available'
    );
    CREATE TABLE IF NOT EXISTS postings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barracks TEXT NOT NULL,
        floor TEXT,
        guard_type TEXT NOT NULL,
        post TEXT NOT NULL,
        personnel_id INTEGER,
        FOREIGN KEY(personnel_id) REFERENCES personnel(id),
        UNIQUE(barracks, floor, guard_type, post)
    );
    """)
    c.commit()
    c.close()

@app.route("/")
def dashboard():
    c = db()
    people = c.execute("SELECT * FROM personnel ORDER BY name").fetchall()
    postings = c.execute("""
        SELECT p.*, x.name, x.serial_number, x.company
        FROM postings p LEFT JOIN personnel x ON x.id=p.personnel_id
        ORDER BY p.guard_type, p.barracks, p.floor, p.id
    """).fetchall()
    stats = {
        "personnel": len(people),
        "available": c.execute("SELECT COUNT(*) FROM personnel WHERE status='Available'").fetchone()[0],
        "assigned": c.execute("SELECT COUNT(*) FROM postings WHERE personnel_id IS NOT NULL").fetchone()[0],
        "slots": c.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
    }
    c.close()
    return render_template("dashboard.html", people=people, postings=postings, stats=stats,
                           barracks=BARRACKS, floors=FLOORS, sentinel_times=SENTINEL_TIMES)

@app.post("/personnel/add")
def add_personnel():
    name = request.form["name"].strip()
    serial = request.form["serial_number"].strip()
    company = request.form["company"].strip()
    if not all([name, serial, company]):
        flash("Name, serial number, and company are required.", "danger")
        return redirect(url_for("dashboard"))
    c = db()
    try:
        c.execute("INSERT INTO personnel(name,serial_number,company) VALUES(?,?,?)",
                  (name, serial, company))
        c.commit()
        flash(f"{name} added to Available Guards.", "success")
    except sqlite3.IntegrityError:
        flash("That serial number already exists.", "danger")
    c.close()
    return redirect(url_for("dashboard"))

@app.post("/personnel/<int:pid>/delete")
def delete_personnel(pid):
    c = db()
    c.execute("UPDATE postings SET personnel_id=NULL WHERE personnel_id=?", (pid,))
    c.execute("DELETE FROM personnel WHERE id=?", (pid,))
    c.commit()
    c.close()
    flash("Personnel removed.", "success")
    return redirect(url_for("dashboard"))

@app.post("/personnel/<int:pid>/status")
def status_personnel(pid):
    c = db()
    c.execute("UPDATE personnel SET status=? WHERE id=?", (request.form["status"], pid))
    c.commit()
    c.close()
    return redirect(url_for("dashboard"))

@app.route("/setup", methods=["GET", "POST"])
def setup():
    if request.method == "POST":
        b = request.form["barracks"]
        f = request.form["floor"]
        c = db()
        for post in BARRACKS_POSTS:
            c.execute("""INSERT OR IGNORE INTO postings(barracks,floor,guard_type,post)
                         VALUES(?,?,?,?)""", (b, f, "Barracks Guard", post))
        # Interior Guard is a separate, single organization.
        # It is NOT duplicated for every barracks or floor.
        for post in INTERIOR_POSTS:
            c.execute("""INSERT OR IGNORE INTO postings(barracks,floor,guard_type,post)
                         VALUES(?,?,?,?)""", ("INTERIOR GUARD", None, "Interior Guard", post))
        c.commit()
        c.close()
        flash(f"{b} — {f}: guard positions created.", "success")
        return redirect(url_for("dashboard"))
    return render_template("setup.html", barracks=BARRACKS, floors=FLOORS)

@app.post("/assign/<int:slot_id>")
def assign(slot_id):
    name = request.form.get("name", "").strip()
    serial = request.form.get("serial_number", "").strip()
    company = request.form.get("company", "").strip()

    if not name or not serial or not company:
        flash("Enter Name, Serial Number, and Company directly in the post.", "danger")
        return redirect(url_for("dashboard"))

    c = db()

    # A serial number represents one person. Do not allow the same person
    # to occupy another active post.
    existing_person = c.execute(
        "SELECT id, name, serial_number, company FROM personnel WHERE serial_number=?",
        (serial,)
    ).fetchone()

    if existing_person:
        existing_post = c.execute("""
            SELECT post, barracks, floor FROM postings
            WHERE personnel_id=? AND id<>?
        """, (existing_person["id"], slot_id)).fetchone()
        if existing_post:
            flash(
                f"{name} ({serial}) is already assigned to "
                f"{existing_post['post']} ({existing_post['barracks']} "
                f"{existing_post['floor'] or ''}).",
                "danger"
            )
            c.close()
            return redirect(url_for("dashboard"))
        pid = existing_person["id"]
        c.execute(
            "UPDATE personnel SET name=?, company=?, status='Unavailable' WHERE id=?",
            (name, company, pid)
        )
    else:
        cur = c.execute(
            "INSERT INTO personnel(name,serial_number,company,status) VALUES(?,?,?,'Unavailable')",
            (name, serial, company)
        )
        pid = cur.lastrowid

    # If this slot already had a different person, return that person to Available.
    old = c.execute("SELECT personnel_id FROM postings WHERE id=?", (slot_id,)).fetchone()
    if old and old["personnel_id"] and old["personnel_id"] != pid:
        c.execute("UPDATE personnel SET status='Available' WHERE id=?", (old["personnel_id"],))

    c.execute("UPDATE postings SET personnel_id=? WHERE id=?", (pid, slot_id))
    c.commit()
    c.close()
    flash(f"{name} assigned successfully.", "success")
    return redirect(url_for("dashboard"))

@app.post("/clear/<int:slot_id>")
def clear(slot_id):
    c = db()
    row = c.execute("SELECT personnel_id FROM postings WHERE id=?", (slot_id,)).fetchone()
    if row and row["personnel_id"]:
        c.execute("UPDATE personnel SET status='Available' WHERE id=?", (row["personnel_id"],))
    c.execute("UPDATE postings SET personnel_id=NULL WHERE id=?", (slot_id,))
    c.commit()
    c.close()
    flash("Post cleared. The guard is now Available.", "success")
    return redirect(url_for("dashboard"))

@app.post("/reset")
def reset():
    c = db()
    c.execute("DELETE FROM postings")
    c.commit()
    c.close()
    flash("All postings cleared. Personnel records were kept.", "success")
    return redirect(url_for("dashboard"))

if __name__ == "__main__":
    init_db()
    app.run(debug=True, host="127.0.0.1", port=5000)
