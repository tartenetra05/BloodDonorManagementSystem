# Blood Donor and Patient Management System

A Flask web app for a blood bank: register donors and patients, record donations, track stock by
blood group, and fulfil patient blood requests using blood-group compatibility rules.

**Stack:** Python 3.12, Flask, SQLite (local) / PostgreSQL (Render), Jinja templates, plain CSS, gunicorn.

## Features
- Staff login with admin and staff roles, plus self-service donor and patient portals
- Role-scoped accounts, password hashing, CSRF protection, and recorded portal consent version/time
- Donors: add, edit, search by name/phone/city, filter by blood group and "can donate today"
- Eligibility: age 18-65 and a minimum gap between donations (90 days for men, 120 days otherwise)
- Interactive donor guide with an animated journey infographic, expandable care steps, and a knowledge quiz
- Recording a donation updates the donor's history and adds 1 unit to stock
- Patients: add, edit, search, raise blood requests, and view their own request status
- Fulfilling a request deducts compatible stock (exact group first, then compatible groups) and records what was issued
- When stock is short, the request page lists eligible donors to call, same city first
- Dashboard with a stock board, low-stock flags, open requests, latest donations
- Admin: manage staff accounts, correct stock counts, delete records

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python seed.py            # optional demo data
flask --app app run --debug
```
Open http://127.0.0.1:5000. With an empty database you are asked to create the admin account.
Without `DATABASE_URL`, data is stored in `bloodbank.db` (SQLite).

Staff sign in at `/login`; donors and patients can register and sign in at `/portal/donor/login`
and `/portal/patient/login`. Patient-submitted requests enter the staff queue as Routine for review.
The portal terms page is a sample notice, not legal advice. Review and adapt it for local privacy,
health-data, consent, and retention requirements before collecting real personal or patient data.

## Tests
```bash
python -m unittest discover -s tests -v
```

## Deploy on Render
1. Push this folder to a GitHub repository.
2. In Render: **New > Blueprint**, pick the repo. Render reads `render.yaml` and creates the web service and a PostgreSQL database.
3. When asked, enter a strong value for `ADMIN_PASSWORD`. `SECRET_KEY` is generated for you and `DATABASE_URL` is wired to the database automatically.
4. After the first deploy, open the service URL and sign in as `admin`.
5. Optional demo data: in the service's **Shell** tab run `python seed.py`.

Render's health check hits `/healthz`. Free-tier web services sleep after inactivity (first request is slow), and free
databases have time limits, so check Render's current free-plan terms before relying on one for real data.

Manual setup instead of the Blueprint: create a PostgreSQL database, then a Web Service with build command
`pip install -r requirements.txt`, start command `gunicorn app:app --preload --workers 2 --bind 0.0.0.0:$PORT`,
and env vars `SECRET_KEY`, `DATABASE_URL` (the database's internal URL), `ADMIN_USERNAME`, `ADMIN_PASSWORD`.

## Project layout
```
app.py          routes and app factory
db.py           SQLite/PostgreSQL access layer and schema
rules.py        blood compatibility, eligibility, validation
seed.py         demo data
templates/      Jinja pages        static/style.css  styling
tests/          end-to-end and rules tests
render.yaml     Render Blueprint
```

## Ideas to extend
Blood unit expiry dates, per-donation volume, SMS/email alerts to eligible donors, audit log, CSV export, password reset.
