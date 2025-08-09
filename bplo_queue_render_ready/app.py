
from flask import Flask, render_template, request, redirect, url_for, abort
import sqlite3, os
from datetime import datetime
import qrcode

DB_PATH = "queue.db"
QR_DIR = os.path.join("static", "qrcodes")
os.makedirs(QR_DIR, exist_ok=True)

# Environment-configurable settings
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
WORKFLOW = os.getenv("WORKFLOW", "BPLO Intake,City Health,Engineering,Treasury,BPLO Final Approval").split(",")
PREFIX = os.getenv("PREFIX", "A")

app = Flask(__name__, static_folder="static", template_folder="templates")

def db_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

db = db_conn()

def init_db():
    c = db.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS tickets ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "queue_number TEXT,"
        "tracking_number TEXT UNIQUE,"
        "service_type TEXT,"
        "priority INTEGER DEFAULT 0,"
        "status TEXT,"
        "hold_reason TEXT,"
        "created_at TEXT,"
        "called_at TEXT,"
        "served_at TEXT"
        ")"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS steps ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "tracking_number TEXT,"
        "step_order INTEGER,"
        "step_name TEXT,"
        "status TEXT,"
        "updated_at TEXT"
        ")"
    )
    db.commit()

init_db()

def today_count():
    c = db.cursor()
    c.execute("SELECT COUNT(*) FROM tickets WHERE date(created_at)=date('now','localtime')")
    v = c.fetchone()[0]
    return v or 0

def new_queue_number():
    n = today_count() + 1
    return f"{PREFIX}-{n:03d}"

def new_tracking_number():
    datepart = datetime.now().strftime("%Y%m%d")
    n = today_count() + 1
    return f"BP-{datepart}-{n:03d}"

def create_qr(tracking, host_url):
    path = os.path.join(QR_DIR, f"{tracking}.png")
    url = host_url.rstrip('/') + url_for('track', tracking=tracking)
    img = qrcode.make(url)
    img.save(path)
    return path

@app.route('/')
def home():
    return render_template('home.html')

# ---------- Kiosk ----------
@app.route('/kiosk')
def kiosk():
    return render_template('kiosk.html')

@app.route('/get_ticket', methods=['POST'])
def get_ticket():
    service = request.form.get('service', 'Business Permit')
    priority = 1 if request.form.get('priority') == 'on' else 0
    qnum = new_queue_number()
    tnum = new_tracking_number()
    created_at = datetime.now().isoformat(' ', 'seconds')

    c = db.cursor()
    c.execute(
        "INSERT INTO tickets (queue_number, tracking_number, service_type, priority, status, created_at) "
        "VALUES (?, ?, ?, ?, 'waiting', ?)",
        (qnum, tnum, service, priority, created_at)
    )
    # Initialize steps from WORKFLOW
    for i, step in enumerate(WORKFLOW, start=1):
        c.execute(
            "INSERT INTO steps (tracking_number, step_order, step_name, status, updated_at) "
            "VALUES (?, ?, ?, 'pending', ?)",
            (tnum, i, step, created_at)
        )
    db.commit()

    create_qr(tnum, request.host_url)
    return redirect(url_for('ticket', tracking=tnum))

@app.route('/ticket/<tracking>')
def ticket(tracking):
    c = db.cursor()
    c.execute("SELECT * FROM tickets WHERE tracking_number=?", (tracking,))
    t = c.fetchone()
    if not t:
        abort(404)
    qr_url = url_for('static', filename=f"qrcodes/{tracking}.png")
    return render_template('ticket.html', ticket=t, qr_url=qr_url)

# ---------- Tracking ----------
from flask import url_for
@app.route('/track/<tracking>')
def track(tracking):
    c = db.cursor()
    c.execute("SELECT * FROM tickets WHERE tracking_number=?", (tracking,))
    t = c.fetchone()
    if not t:
        abort(404)
    c.execute("SELECT * FROM steps WHERE tracking_number=? ORDER BY step_order", (tracking,))
    steps = c.fetchall()
    return render_template('track.html', ticket=t, steps=steps)

# ---------- Public display ----------
@app.route('/display')
def display():
    c = db.cursor()
    c.execute("SELECT * FROM tickets WHERE status='called' ORDER BY called_at DESC LIMIT 1")
    current = c.fetchone()
    c.execute("SELECT * FROM tickets WHERE status='waiting' ORDER BY priority DESC, id ASC LIMIT 10")
    next_up = c.fetchall()
    return render_template('display.html', current=current, next_up=next_up)

# ---------- Staff dashboard ----------
@app.route('/staff')
def staff():
    c = db.cursor()
    c.execute("SELECT * FROM tickets WHERE status='called' ORDER BY called_at DESC LIMIT 3")
    current = c.fetchall()
    c.execute("SELECT * FROM tickets WHERE status='waiting' ORDER BY priority DESC, id ASC LIMIT 50")
    waiting = c.fetchall()
    c.execute("SELECT * FROM tickets WHERE status='on_hold' ORDER BY id ASC LIMIT 50")
    onhold = c.fetchall()
    return render_template('staff.html', current=current, waiting=waiting, onhold=onhold)

@app.route('/call_next', methods=['POST'])
def call_next():
    c = db.cursor()
    c.execute("SELECT * FROM tickets WHERE status='waiting' ORDER BY priority DESC, id ASC LIMIT 1")
    nxt = c.fetchone()
    if not nxt:
        return "No waiting tickets.", 400
    now = datetime.now().isoformat(' ', 'seconds')
    c.execute("UPDATE tickets SET status='called', called_at=? WHERE id=?", (now, nxt['id']))
    # start first step
    c.execute("UPDATE steps SET status='in_progress', updated_at=? WHERE tracking_number=? AND step_order=1",
              (now, nxt['tracking_number']))
    db.commit()
    return redirect(url_for('staff'))

@app.route('/advance_step/<tracking>', methods=['POST'])
def advance_step(tracking):
    c = db.cursor()
    now = datetime.now().isoformat(' ', 'seconds')
    # finish current in_progress
    c.execute("SELECT * FROM steps WHERE tracking_number=? AND status='in_progress' ORDER BY step_order LIMIT 1",
              (tracking,))
    cur = c.fetchone()
    if cur:
        c.execute("UPDATE steps SET status='done', updated_at=? WHERE id=?", (now, cur['id']))
        # start next pending
        c.execute("SELECT * FROM steps WHERE tracking_number=? AND status='pending' ORDER BY step_order LIMIT 1",
                  (tracking,))
        nxt = c.fetchone()
        if nxt:
            c.execute("UPDATE steps SET status='in_progress', updated_at=? WHERE id=?", (now, nxt['id']))
        else:
            # mark ticket completed
            c.execute("UPDATE tickets SET status='completed', served_at=? WHERE tracking_number=?", (now, tracking))
    else:
        # no step active, start first pending
        c.execute("UPDATE steps SET status='in_progress', updated_at=? WHERE tracking_number=? AND step_order=1",
                  (now, tracking))
    db.commit()
    return redirect(url_for('staff'))

# ---------- Hold / Resume ----------
@app.route('/hold/<tracking>', methods=['POST'])
def hold(tracking):
    reason = request.form.get('reason', '').strip() or 'On hold'
    c = db.cursor()
    c.execute("UPDATE tickets SET status='on_hold', hold_reason=? WHERE tracking_number=?", (reason, tracking))
    db.commit()
    return redirect(url_for('staff'))

@app.route('/resume/<tracking>', methods=['POST'])
def resume(tracking):
    c = db.cursor()
    c.execute("UPDATE tickets SET status='waiting' WHERE tracking_number=?", (tracking,))
    db.commit()
    return redirect(url_for('staff'))

# ---------- Admin ----------
@app.route('/admin', methods=['GET', 'POST'])
def admin():
    msg = ""
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if pw != ADMIN_PASSWORD:
            msg = "Wrong password."
        else:
            action = request.form.get('action')
            c = db.cursor()
            if action == 'reset_today':
                c.execute("DELETE FROM tickets WHERE date(created_at)=date('now','localtime')")
                c.execute("DELETE FROM steps WHERE tracking_number NOT IN (SELECT tracking_number FROM tickets)")
                db.commit()
                msg = "Today's records cleared."
            elif action == 'delete_all':
                c.execute("DELETE FROM tickets")
                c.execute("DELETE FROM steps")
                db.commit()
                msg = "All records cleared."
    return render_template('admin.html', msg=msg)

if __name__ == '__main__':
    # For Render, gunicorn will run this app; this is for local testing
    app.run(host='0.0.0.0', port=5000, debug=True)
