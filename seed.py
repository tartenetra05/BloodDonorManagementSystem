"""Fill the database with demo data:  python seed.py"""
from datetime import date, timedelta

import db
from app import app, now
from rules import eligibility

DONORS = [
    ("Aarav Patil", "1996-03-14", "Male", "O+", "9876501001", "Solapur"),
    ("Isha Kulkarni", "1999-07-02", "Female", "A+", "9876501002", "Solapur"),
    ("Rohan Deshmukh", "1992-11-23", "Male", "B+", "9876501003", "Pune"),
    ("Sneha Jadhav", "2000-01-30", "Female", "O-", "9876501004", "Solapur"),
    ("Vikram Shinde", "1988-05-09", "Male", "AB+", "9876501005", "Pune"),
    ("Meera Joshi", "1994-09-17", "Female", "B-", "9876501006", "Mumbai"),
    ("Karan More", "1997-12-05", "Male", "A-", "9876501007", "Solapur"),
    ("Pooja Pawar", "1990-04-21", "Female", "O+", "9876501008", "Pune"),
    ("Siddharth Rao", "1985-08-11", "Male", "O+", "9876501009", "Mumbai"),
    ("Ananya Gokhale", "2001-02-28", "Female", "AB-", "9876501010", "Solapur"),
]
PATIENTS = [
    ("Ramesh Bhosale", "1964-06-12", "Male", "A+", "9822201001", "Civil Hospital", "Solapur", "Anaemia"),
    ("Kavita Salunkhe", "1978-10-03", "Female", "O+", "9822201002", "Ashwini Hospital", "Solapur", "Post-surgery recovery"),
    ("Arjun Mane", "2008-01-19", "Male", "B+", "9822201003", "Sassoon Hospital", "Pune", "Thalassemia"),
    ("Lata Gaikwad", "1955-03-25", "Female", "AB-", "9822201004", "KEM Hospital", "Mumbai", "Surgery"),
]


def seed():
    with app.app_context():
        if db.one("SELECT id FROM donors LIMIT 1"):
            print("Donors already exist, skipping.")
            return
        for i, (name, dob, gender, grp, phone, city) in enumerate(DONORS):
            did = db.execute("""INSERT INTO donors (name, dob, gender, blood_group, phone, city, created_at)
                                VALUES (?,?,?,?,?,?,?)""", (name, dob, gender, grp, phone, city, now()), returning_id=True)
            if i % 2 == 0:  # half of them have donated at some point
                when = (date.today() - timedelta(days=30 + i * 40)).isoformat()
                db.execute("INSERT INTO donations (donor_id, donated_on, units, created_at) VALUES (?,?,1,?)", (did, when, now()))
                db.execute("UPDATE donors SET last_donation = ? WHERE id = ?", (when, did))
                db.execute("UPDATE inventory SET units = units + ? WHERE blood_group = ?", (3 + i, grp))
        for name, dob, gender, grp, phone, hospital, city, dx in PATIENTS:
            pid = db.execute("""INSERT INTO patients (name, dob, gender, blood_group, phone, hospital, city, diagnosis, created_at)
                                VALUES (?,?,?,?,?,?,?,?,?)""", (name, dob, gender, grp, phone, hospital, city, dx, now()), returning_id=True)
            if grp in ("A+", "AB-"):
                db.execute("""INSERT INTO requests (patient_id, blood_group, units, urgency, status, requested_on)
                              VALUES (?,?,?,?, 'pending', ?)""", (pid, grp, 2 if grp == "A+" else 6, "Urgent" if grp == "A+" else "Critical", date.today().isoformat()))
        print("Seeded demo donors, patients and requests.")


if __name__ == "__main__":
    seed()
