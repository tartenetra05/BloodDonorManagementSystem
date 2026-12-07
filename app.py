import os
import re
import secrets
from datetime import date, datetime, timezone
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import db
from rules import (BLOOD_GROUPS, COMPATIBLE_DONORS, GENDERS, URGENCIES, age_of,
                   eligibility, parse_date, validate_person)

PORTAL_TERMS_VERSION = "2026-12-07"
PUBLIC_ENDPOINTS = {
    "login", "setup", "healthz", "static", "portal_login", "portal_register",
    "donation_guide", "portal_terms",
}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def today():
    return date.today().isoformat()


def create_app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
    )
    db.init_app(app)
    with app.app_context():
        db.init_db()
        bootstrap_admin()

    # ---------------------------------------------------------------- helpers
    def current_user():
        if "user" not in g:
            uid = session.get("uid")
            g.user = db.one("SELECT id, username, role FROM users WHERE id = ?", (uid,)) if uid else None
        return g.user

    def landing_url(user):
        if user["role"] in ("donor", "patient"):
            return url_for("portal_dashboard", role=user["role"])
        return url_for("dashboard")

    def admin_required(view):
        @wraps(view)
        def wrapped(*a, **kw):
            user = current_user()
            if not user or user["role"] != "admin":
                abort(403)
            return view(*a, **kw)
        return wrapped

    def staff_required(view):
        @wraps(view)
        def wrapped(*a, **kw):
            user = current_user()
            if not user or user["role"] not in ("admin", "staff"):
                abort(403)
            return view(*a, **kw)
        return wrapped

    def safe_next(target):
        return target if target and target.startswith("/") and not target.startswith("//") else url_for("dashboard")

    @app.before_request
    def gate():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not secrets.compare_digest(sent, session["csrf"]):
                abort(400)
        if request.endpoint and request.endpoint not in PUBLIC_ENDPOINTS and not current_user():
            if not db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
                return redirect(url_for("setup"))
            if request.endpoint == "portal_dashboard":
                return redirect(url_for("portal_login", role=request.view_args["role"]))
            if request.endpoint == "portal_patient_request":
                return redirect(url_for("portal_login", role="patient"))
            return redirect(url_for("login", next=request.path))

    @app.context_processor
    def inject():
        return dict(user=current_user(), csrf=session.get("csrf", ""), BLOOD_GROUPS=BLOOD_GROUPS,
                    GENDERS=GENDERS, URGENCIES=URGENCIES, today=today(), eligibility=eligibility, age_of=age_of)

    @app.errorhandler(403)
    def forbidden(_):
        return render_template("error.html", code=403, message="You do not have permission to access this page."), 403

    @app.errorhandler(404)
    def missing(_):
        return render_template("error.html", code=404, message="That page or record doesn't exist."), 404

    @app.errorhandler(400)
    def bad(_):
        return render_template("error.html", code=400, message="The form expired. Go back, refresh and try again."), 400

    def stock_map():
        return {r["blood_group"]: r["units"] for r in db.query("SELECT * FROM inventory")}

    def add_stock(group, units):
        db.execute("UPDATE inventory SET units = units + ? WHERE blood_group = ?", (units, group))

    # ------------------------------------------------------------------- auth
    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
            return redirect(url_for("login"))
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
                error = "Username must be 3-30 letters, numbers, dots, dashes or underscores."
            elif len(password) < 8:
                error = "Password must be at least 8 characters."
            else:
                uid = db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                                 (username, generate_password_hash(password), "admin", now()), returning_id=True)
                session.clear()
                session["uid"] = uid
                return redirect(url_for("dashboard"))
        return render_template("setup.html", error=error)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        existing = current_user()
        if existing:
            return redirect(landing_url(existing))
        if not db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
            return redirect(url_for("setup"))
        error = None
        if request.method == "POST":
            row = db.one("SELECT * FROM users WHERE username = ? AND role IN ('admin', 'staff')",
                         (request.form.get("username", "").strip(),))
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session.clear()
                session["uid"] = row["id"]
                return redirect(safe_next(request.args.get("next")))
            error = "Wrong username or password."
        return render_template("login.html", error=error)

    @app.route("/portal/<role>/login", methods=["GET", "POST"])
    def portal_login(role):
        if role not in ("donor", "patient"):
            abort(404)
        if not db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
            return redirect(url_for("setup"))
        existing = current_user()
        if existing:
            return redirect(landing_url(existing))
        error = None
        if request.method == "POST":
            row = db.one("SELECT * FROM users WHERE username = ? AND role = ?",
                         (request.form.get("username", "").strip(), role))
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session.clear()
                session["uid"] = row["id"]
                return redirect(url_for("portal_dashboard", role=role))
            error = "The username or password didn't match this portal."
        return render_template("portal_login.html", role=role, error=error)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/healthz")
    def healthz():
        db.one("SELECT 1 AS ok")
        return "ok"

    # -------------------------------------------------------------- dashboard
    @app.get("/")
    @staff_required
    def dashboard():
        stock = stock_map()
        donors = db.query("SELECT * FROM donors")
        ready = sum(1 for d in donors if eligibility(d)[0])
        pending = db.query("""SELECT r.*, p.name AS patient_name, p.hospital FROM requests r
                              JOIN patients p ON p.id = r.patient_id WHERE r.status = 'pending'
                              ORDER BY CASE r.urgency WHEN 'Critical' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                              r.requested_on LIMIT 8""")
        recent = db.query("""SELECT n.*, d.name AS donor_name, d.blood_group FROM donations n
                             JOIN donors d ON d.id = n.donor_id ORDER BY n.donated_on DESC, n.id DESC LIMIT 6""")
        counts = dict(
            donors=len(donors), ready=ready,
            patients=db.one("SELECT COUNT(*) AS c FROM patients")["c"],
            pending=db.one("SELECT COUNT(*) AS c FROM requests WHERE status = 'pending'")["c"],
            total_units=sum(stock.values()))
        return render_template("dashboard.html", stock=stock, counts=counts, pending=pending, recent=recent)

    @app.get("/api/stock")
    @staff_required
    def api_stock():
        return jsonify(stock_map())

    # ----------------------------------------------------------------- donors
    def donor_form_data(form):
        data, errors = validate_person(form)
        data["email"] = form.get("email", "").strip()
        if data["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", data["email"]):
            errors["email"] = "Enter a valid email address or leave it blank."
        data["last_donation"] = form.get("last_donation", "").strip()
        if data["last_donation"]:
            ld = parse_date(data["last_donation"])
            if not ld or ld > date.today():
                errors["last_donation"] = "Enter a past date or leave it blank."
        data["notes"] = form.get("notes", "").strip()
        return data, errors

    @app.get("/donors")
    @staff_required
    def donors():
        q = request.args.get("q", "").strip()
        group = request.args.get("group", "")
        only_ready = request.args.get("eligible") == "1"
        sql, args = "SELECT * FROM donors WHERE 1=1", []
        if q:
            like = f"%{q.lower()}%"
            sql += " AND (LOWER(name) LIKE ? OR phone LIKE ? OR LOWER(city) LIKE ?)"
            args += [like, like, like]
        if group in BLOOD_GROUPS:
            sql += " AND blood_group = ?"
            args.append(group)
        rows = db.query(sql + " ORDER BY name LIMIT 500", args)
        for r in rows:
            r["ok"], r["why"], _ = eligibility(r)
        if only_ready:
            rows = [r for r in rows if r["ok"]]
        return render_template("donors.html", rows=rows, q=q, group=group, only_ready=only_ready)

    @app.route("/donors/new", methods=["GET", "POST"])
    @staff_required
    def donor_new():
        data, errors = {}, {}
        if request.method == "POST":
            data, errors = donor_form_data(request.form)
            if not errors:
                cols = ["name", "dob", "gender", "blood_group", "phone", "email", "city", "last_donation", "notes"]
                vals = [data[c] or None if c in ("email", "last_donation", "notes") else data[c] for c in cols]
                did = db.execute(f"INSERT INTO donors ({', '.join(cols)}, created_at) VALUES ({', '.join('?' * (len(cols) + 1))})",
                                 vals + [now()], returning_id=True)
                flash(f"Added donor {data['name']}.", "ok")
                return redirect(url_for("donor_detail", did=did))
        return render_template("donor_form.html", d=data, errors=errors, mode="new")

    def get_donor(did):
        row = db.one("SELECT * FROM donors WHERE id = ?", (did,))
        if not row:
            abort(404)
        return row

    @app.get("/donors/<int:did>")
    @staff_required
    def donor_detail(did):
        d = get_donor(did)
        history = db.query("SELECT * FROM donations WHERE donor_id = ? ORDER BY donated_on DESC, id DESC", (did,))
        return render_template("donor_detail.html", d=d, history=history, elig=eligibility(d))

    @app.route("/donors/<int:did>/edit", methods=["GET", "POST"])
    @staff_required
    def donor_edit(did):
        d = get_donor(did)
        errors = {}
        if request.method == "POST":
            data, errors = donor_form_data(request.form)
            if not errors:
                db.execute("""UPDATE donors SET name=?, dob=?, gender=?, blood_group=?, phone=?, email=?, city=?,
                              last_donation=?, notes=? WHERE id=?""",
                           (data["name"], data["dob"], data["gender"], data["blood_group"], data["phone"],
                            data["email"] or None, data["city"], data["last_donation"] or None,
                            data["notes"] or None, did))
                flash("Donor updated.", "ok")
                return redirect(url_for("donor_detail", did=did))
            d = {**d, **data}
        return render_template("donor_form.html", d=d, errors=errors, mode="edit")

    @app.post("/donors/<int:did>/donate")
    @staff_required
    def donor_donate(did):
        d = get_donor(did)
        when = parse_date(request.form.get("donated_on", "")) or date.today()
        if when > date.today():
            flash("The donation date can't be in the future.", "error")
            return redirect(url_for("donor_detail", did=did))
        ok, why, _ = eligibility(d, today=when)
        if not ok:
            flash(f"Not recorded. {why}.", "error")
            return redirect(url_for("donor_detail", did=did))
        db.execute("INSERT INTO donations (donor_id, donated_on, units, created_at) VALUES (?,?,1,?)",
                   (did, when.isoformat(), now()))
        if not d["last_donation"] or d["last_donation"] < when.isoformat():
            db.execute("UPDATE donors SET last_donation = ? WHERE id = ?", (when.isoformat(), did))
        add_stock(d["blood_group"], 1)
        flash(f"Recorded 1 unit of {d['blood_group']} from {d['name']}. Stock updated.", "ok")
        return redirect(url_for("donor_detail", did=did))

    @app.post("/donors/<int:did>/delete")
    @admin_required
    def donor_delete(did):
        d = get_donor(did)
        db.execute("DELETE FROM donors WHERE id = ?", (did,))
        flash(f"Deleted donor {d['name']}. Blood already in stock is unchanged.", "ok")
        return redirect(url_for("donors"))

    # --------------------------------------------------------------- patients
    def patient_form_data(form):
        data, errors = validate_person(form)
        data["email"] = form.get("email", "").strip()
        if data["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", data["email"]):
            errors["email"] = "Enter a valid email address or leave it blank."
        data["hospital"] = form.get("hospital", "").strip()
        data["diagnosis"] = form.get("diagnosis", "").strip()
        return data, errors

    @app.route("/portal/<role>/register", methods=["GET", "POST"])
    def portal_register(role):
        if role not in ("donor", "patient"):
            abort(404)
        existing = current_user()
        if existing:
            return redirect(landing_url(existing))
        if not db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
            return redirect(url_for("setup"))

        data, errors = {}, {}
        if request.method == "POST":
            data, errors = donor_form_data(request.form) if role == "donor" else patient_form_data(request.form)
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
                errors["username"] = "Use 3-30 letters, numbers, dots, dashes or underscores."
            elif db.one("SELECT id FROM users WHERE username = ?", (username,)):
                errors["username"] = "That username is already in use."
            if len(password) < 10:
                errors["password"] = "Use at least 10 characters."
            if request.form.get("accept_terms") != "yes":
                errors["accept_terms"] = "Please read and accept the terms to create an account."
            if not errors:
                uid = db.execute(
                    """INSERT INTO users (username, password_hash, role, created_at, consent_at, consent_version)
                       VALUES (?,?,?,?,?,?)""",
                    (username, generate_password_hash(password), role, now(), now(), PORTAL_TERMS_VERSION),
                    returning_id=True,
                )
                if role == "donor":
                    db.execute(
                        """INSERT INTO donors
                           (name, dob, gender, blood_group, phone, email, city, last_donation, created_at, user_id)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (data["name"], data["dob"], data["gender"], data["blood_group"], data["phone"],
                         data["email"] or None, data["city"], data["last_donation"] or None, now(), uid),
                    )
                else:
                    db.execute(
                        """INSERT INTO patients
                           (name, dob, gender, blood_group, phone, email, hospital, city, diagnosis, created_at, user_id)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (data["name"], data["dob"], data["gender"], data["blood_group"], data["phone"],
                         data["email"] or None, data["hospital"] or None, data["city"],
                         data["diagnosis"] or None, now(), uid),
                    )
                session.clear()
                session["uid"] = uid
                flash("Your portal account is ready. Staff will confirm eligibility or requests as needed.", "ok")
                return redirect(url_for("portal_dashboard", role=role))
        return render_template("portal_register.html", role=role, data=data, errors=errors,
                               terms_version=PORTAL_TERMS_VERSION)

    def get_patient(pid):
        row = db.one("SELECT * FROM patients WHERE id = ?", (pid,))
        if not row:
            abort(404)
        return row

    @app.get("/portal/<role>")
    def portal_dashboard(role):
        user = current_user()
        if role not in ("donor", "patient") or not user or user["role"] != role:
            abort(403)
        if role == "donor":
            donor = db.one("SELECT * FROM donors WHERE user_id = ?", (user["id"],))
            if not donor:
                abort(404)
            donor["eligibility"] = eligibility(donor)
            history = db.query(
                "SELECT * FROM donations WHERE donor_id = ? ORDER BY donated_on DESC, id DESC",
                (donor["id"],),
            )
            return render_template("portal_dashboard.html", role=role, profile=donor,
                                   history=history, requests=[])
        patient = db.one("SELECT * FROM patients WHERE user_id = ?", (user["id"],))
        if not patient:
            abort(404)
        requests = db.query(
            "SELECT * FROM requests WHERE patient_id = ? ORDER BY id DESC",
            (patient["id"],),
        )
        return render_template("portal_dashboard.html", role=role, profile=patient,
                               history=[], requests=requests)

    @app.post("/portal/patient/requests")
    def portal_patient_request():
        user = current_user()
        if not user or user["role"] != "patient":
            abort(403)
        patient = db.one("SELECT * FROM patients WHERE user_id = ?", (user["id"],))
        if not patient:
            abort(404)
        group = request.form.get("blood_group", patient["blood_group"])
        note = request.form.get("note", "").strip()
        try:
            units = int(request.form.get("units", ""))
        except ValueError:
            units = 0
        if group not in BLOOD_GROUPS or not 1 <= units <= 20 or len(note) > 500:
            flash("Choose a blood group and 1 to 20 units. Keep the note under 500 characters.", "error")
            return redirect(url_for("portal_dashboard", role="patient"))
        db.execute(
            """INSERT INTO requests (patient_id, blood_group, units, urgency, status, requested_on, note)
               VALUES (?,?,?, 'Routine', 'pending', ?, ?)""",
            (patient["id"], group, units, today(), note or None),
        )
        flash("Your request was sent to blood-bank staff for review.", "ok")
        return redirect(url_for("portal_dashboard", role="patient"))

    @app.get("/donation-guide")
    def donation_guide():
        return render_template("donation_guide.html")

    @app.get("/portal/terms")
    def portal_terms():
        return render_template("portal_terms.html", terms_version=PORTAL_TERMS_VERSION)

    @app.get("/patients")
    @staff_required
    def patients():
        q = request.args.get("q", "").strip()
        group = request.args.get("group", "")
        sql, args = """SELECT p.*, (SELECT COUNT(*) FROM requests r WHERE r.patient_id = p.id AND r.status = 'pending') AS open_requests
                       FROM patients p WHERE 1=1""", []
        if q:
            like = f"%{q.lower()}%"
            sql += " AND (LOWER(p.name) LIKE ? OR p.phone LIKE ? OR LOWER(COALESCE(p.hospital, '')) LIKE ?)"
            args += [like, like, like]
        if group in BLOOD_GROUPS:
            sql += " AND p.blood_group = ?"
            args.append(group)
        rows = db.query(sql + " ORDER BY p.name LIMIT 500", args)
        return render_template("patients.html", rows=rows, q=q, group=group)

    @app.route("/patients/new", methods=["GET", "POST"])
    @staff_required
    def patient_new():
        data, errors = {}, {}
        if request.method == "POST":
            data, errors = patient_form_data(request.form)
            if not errors:
                pid = db.execute("""INSERT INTO patients (name, dob, gender, blood_group, phone, email, hospital, city, diagnosis, created_at)
                                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                 (data["name"], data["dob"], data["gender"], data["blood_group"], data["phone"],
                                  data["email"] or None, data["hospital"] or None, data["city"],
                                  data["diagnosis"] or None, now()),
                                 returning_id=True)
                flash(f"Added patient {data['name']}.", "ok")
                return redirect(url_for("patient_detail", pid=pid))
        return render_template("patient_form.html", p=data, errors=errors, mode="new")

    @app.get("/patients/<int:pid>")
    @staff_required
    def patient_detail(pid):
        p = get_patient(pid)
        reqs = db.query("SELECT * FROM requests WHERE patient_id = ? ORDER BY id DESC", (pid,))
        return render_template("patient_detail.html", p=p, reqs=reqs)

    @app.route("/patients/<int:pid>/edit", methods=["GET", "POST"])
    @staff_required
    def patient_edit(pid):
        p = get_patient(pid)
        errors = {}
        if request.method == "POST":
            data, errors = patient_form_data(request.form)
            if not errors:
                db.execute("""UPDATE patients SET name=?, dob=?, gender=?, blood_group=?, phone=?, email=?, hospital=?, city=?,
                              diagnosis=? WHERE id=?""",
                           (data["name"], data["dob"], data["gender"], data["blood_group"], data["phone"],
                            data["email"] or None, data["hospital"] or None, data["city"],
                            data["diagnosis"] or None, pid))
                flash("Patient updated.", "ok")
                return redirect(url_for("patient_detail", pid=pid))
            p = {**p, **data}
        return render_template("patient_form.html", p=p, errors=errors, mode="edit")

    @app.post("/patients/<int:pid>/delete")
    @admin_required
    def patient_delete(pid):
        p = get_patient(pid)
        db.execute("DELETE FROM patients WHERE id = ?", (pid,))
        flash(f"Deleted patient {p['name']} and their requests.", "ok")
        return redirect(url_for("patients"))

    # --------------------------------------------------------------- requests
    @app.post("/patients/<int:pid>/requests")
    @staff_required
    def request_new(pid):
        p = get_patient(pid)
        group = request.form.get("blood_group", p["blood_group"])
        urgency = request.form.get("urgency", "Routine")
        try:
            units = int(request.form.get("units", ""))
        except ValueError:
            units = 0
        if group not in BLOOD_GROUPS or urgency not in URGENCIES or not 1 <= units <= 20:
            flash("Choose a blood group, urgency and 1 to 20 units.", "error")
            return redirect(url_for("patient_detail", pid=pid))
        rid = db.execute("""INSERT INTO requests (patient_id, blood_group, units, urgency, status, requested_on, note)
                            VALUES (?,?,?,?, 'pending', ?, ?)""",
                         (pid, group, units, urgency, today(), request.form.get("note", "").strip() or None),
                         returning_id=True)
        flash(f"Request created for {p['name']}.", "ok")
        return redirect(url_for("request_detail", rid=rid))

    def get_request(rid):
        row = db.one("""SELECT r.*, p.name AS patient_name, p.hospital, p.city AS patient_city, p.phone AS patient_phone
                        FROM requests r JOIN patients p ON p.id = r.patient_id WHERE r.id = ?""", (rid,))
        if not row:
            abort(404)
        return row

    @app.get("/requests")
    @staff_required
    def requests_list():
        status = request.args.get("status", "pending")
        sql, args = """SELECT r.*, p.name AS patient_name, p.hospital FROM requests r
                       JOIN patients p ON p.id = r.patient_id""", []
        if status in ("pending", "fulfilled", "rejected", "cancelled"):
            sql += " WHERE r.status = ?"
            args.append(status)
        else:
            status = "all"
        rows = db.query(sql + """ ORDER BY CASE r.urgency WHEN 'Critical' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, r.id DESC
                                 LIMIT 300""", args)
        return render_template("requests.html", rows=rows, status=status)

    @app.get("/requests/<int:rid>")
    @staff_required
    def request_detail(rid):
        r = get_request(rid)
        stock = stock_map()
        usable = [(g_, stock.get(g_, 0)) for g_ in COMPATIBLE_DONORS[r["blood_group"]]]
        available = sum(u for _, u in usable)
        allocations = db.query("SELECT * FROM allocations WHERE request_id = ?", (rid,))
        candidates = []
        if r["status"] == "pending" and available < r["units"]:
            marks = ",".join("?" * len(COMPATIBLE_DONORS[r["blood_group"]]))
            rows = db.query(f"SELECT * FROM donors WHERE blood_group IN ({marks})", COMPATIBLE_DONORS[r["blood_group"]])
            for d in rows:
                d["ok"], d["why"], _ = eligibility(d)
                d["exact"] = d["blood_group"] == r["blood_group"]
                d["same_city"] = d["city"].lower() == r["patient_city"].lower()
            candidates = sorted((d for d in rows if d["ok"]),
                                key=lambda d: (not d["exact"], not d["same_city"], d["name"]))[:25]
        return render_template("request_detail.html", r=r, usable=usable, available=available,
                               allocations=allocations, candidates=candidates)

    @app.post("/requests/<int:rid>/fulfill")
    @staff_required
    def request_fulfill(rid):
        r = get_request(rid)
        if r["status"] != "pending":
            flash("That request is already closed.", "error")
            return redirect(url_for("request_detail", rid=rid))
        stock, need, plan = stock_map(), r["units"], []
        for grp in COMPATIBLE_DONORS[r["blood_group"]]:
            take = min(stock.get(grp, 0), need)
            if take:
                plan.append((grp, take))
                need -= take
            if need == 0:
                break
        if need:
            flash(f"Not enough compatible blood in stock. Short by {need} unit(s).", "error")
            return redirect(url_for("request_detail", rid=rid))
        for grp, take in plan:
            if db.execute("UPDATE inventory SET units = units - ? WHERE blood_group = ? AND units >= ?",
                          (take, grp, take)) != 1:
                db.rollback()
                flash("Stock changed while you were working. Try again.", "error")
                return redirect(url_for("request_detail", rid=rid))
            db.execute("INSERT INTO allocations (request_id, blood_group, units) VALUES (?,?,?)", (rid, grp, take))
        db.execute("UPDATE requests SET status = 'fulfilled', closed_on = ? WHERE id = ?", (today(), rid))
        flash("Request fulfilled. Stock has been deducted.", "ok")
        return redirect(url_for("request_detail", rid=rid))

    @app.post("/requests/<int:rid>/close")
    @staff_required
    def request_close(rid):
        r = get_request(rid)
        outcome = request.form.get("outcome")
        if r["status"] != "pending" or outcome not in ("rejected", "cancelled"):
            abort(400)
        db.execute("UPDATE requests SET status = ?, closed_on = ? WHERE id = ?", (outcome, today(), rid))
        flash(f"Request {outcome}.", "ok")
        return redirect(url_for("request_detail", rid=rid))

    # -------------------------------------------------------------- inventory
    @app.get("/inventory")
    @staff_required
    def inventory():
        stock = stock_map()
        out = db.query("""SELECT blood_group, COUNT(*) AS donors FROM donors GROUP BY blood_group""")
        donor_counts = {r["blood_group"]: r["donors"] for r in out}
        return render_template("inventory.html", stock=stock, donor_counts=donor_counts)

    @app.post("/inventory/<group>")
    @admin_required
    def inventory_set(group):
        if group not in BLOOD_GROUPS:
            abort(404)
        try:
            units = int(request.form.get("units", ""))
        except ValueError:
            units = -1
        if not 0 <= units <= 10000:
            flash("Enter a whole number of units, 0 or more.", "error")
        else:
            db.execute("UPDATE inventory SET units = ? WHERE blood_group = ?", (units, group))
            flash(f"{group} stock set to {units} units.", "ok")
        return redirect(url_for("inventory"))

    # ------------------------------------------------------------------ staff
    @app.route("/staff", methods=["GET", "POST"])
    @admin_required
    def staff():
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            role = request.form.get("role", "staff")
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
                error = "Username must be 3-30 letters, numbers, dots, dashes or underscores."
            elif len(password) < 8:
                error = "Password must be at least 8 characters."
            elif role not in ("staff", "admin"):
                error = "Choose a role."
            elif db.one("SELECT id FROM users WHERE username = ?", (username,)):
                error = "That username is taken."
            else:
                db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                           (username, generate_password_hash(password), role, now()))
                flash(f"Added {role} account {username}.", "ok")
                return redirect(url_for("staff"))
        return render_template("staff.html", error=error, rows=db.query("SELECT id, username, role, created_at FROM users ORDER BY username"))

    @app.post("/staff/<int:uid>/delete")
    @admin_required
    def staff_delete(uid):
        if uid == current_user()["id"]:
            flash("You can't delete your own account.", "error")
        else:
            db.execute("DELETE FROM users WHERE id = ?", (uid,))
            flash("Account deleted.", "ok")
        return redirect(url_for("staff"))

    return app


def bootstrap_admin():
    """On Render, create the first admin from env vars so the site is usable straight after deploy."""
    name, pw = os.environ.get("ADMIN_USERNAME"), os.environ.get("ADMIN_PASSWORD")
    if name and pw and len(pw) >= 8 and not db.one("SELECT id FROM users WHERE role = 'admin' LIMIT 1"):
        db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                   (name, generate_password_hash(pw), "admin", now()))


app = create_app()
