"""Domain rules: blood groups, compatibility, donor eligibility, validation."""
import re
from datetime import date, timedelta

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
GENDERS = ["Male", "Female", "Other"]
URGENCIES = ["Routine", "Urgent", "Critical"]

# For each recipient group: donor red-cell groups that can be given,
# exact match first, then the most specific compatible groups.
COMPATIBLE_DONORS = {
    "O-": ["O-"],
    "O+": ["O+", "O-"],
    "A-": ["A-", "O-"],
    "A+": ["A+", "A-", "O+", "O-"],
    "B-": ["B-", "O-"],
    "B+": ["B+", "B-", "O+", "O-"],
    "AB-": ["AB-", "A-", "B-", "O-"],
    "AB+": ["AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"],
}

MIN_DONOR_AGE, MAX_DONOR_AGE = 18, 65
GAP_DAYS = {"Female": 120, "Male": 90, "Other": 120}  # conservative: 4 months unless male


def parse_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def age_of(dob, today=None):
    d = parse_date(dob) if isinstance(dob, str) else dob
    if not d:
        return None
    today = today or date.today()
    return today.year - d.year - ((today.month, today.day) < (d.month, d.day))


def eligibility(donor, today=None):
    """Return (ok, message, next_date)."""
    today = today or date.today()
    age = age_of(donor["dob"], today)
    if age is None:
        return False, "Date of birth missing", None
    if age < MIN_DONOR_AGE or age > MAX_DONOR_AGE:
        return False, f"Donors must be {MIN_DONOR_AGE}-{MAX_DONOR_AGE} years old", None
    last = parse_date(donor.get("last_donation") or "")
    if last:
        nxt = last + timedelta(days=GAP_DAYS.get(donor.get("gender"), 120))
        if nxt > today:
            return False, f"Can donate again on {nxt.strftime('%d %b %Y')}", nxt
    return True, "Eligible to donate", None


def validate_person(form, max_age=120):
    """Validate the fields donors and patients share. Returns (data, errors)."""
    data, errors = {}, {}
    data["name"] = form.get("name", "").strip()
    if len(data["name"]) < 2:
        errors["name"] = "Enter the full name."
    data["dob"] = form.get("dob", "").strip()
    dob = parse_date(data["dob"])
    if not dob or dob > date.today() or age_of(dob) > max_age:
        errors["dob"] = "Enter a valid date of birth."
    data["gender"] = form.get("gender", "")
    if data["gender"] not in GENDERS:
        errors["gender"] = "Choose a gender."
    data["blood_group"] = form.get("blood_group", "")
    if data["blood_group"] not in BLOOD_GROUPS:
        errors["blood_group"] = "Choose a blood group."
    phone = re.sub(r"[\s\-()]", "", form.get("phone", ""))
    data["phone"] = phone
    if not re.fullmatch(r"\+?\d{7,15}", phone):
        errors["phone"] = "Enter a phone number with 7 to 15 digits."
    data["city"] = form.get("city", "").strip()
    if not data["city"]:
        errors["city"] = "Enter the city."
    return data, errors
