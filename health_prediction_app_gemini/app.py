from flask import Flask, render_template, request, redirect, url_for, flash
import google.generativeai as genai
import re
import os
from datetime import date
from dotenv import load_dotenv
from database import init_db, get_connection

load_dotenv()

app = Flask(__name__)
app.secret_key = "mira_health_app_secret_2024"
init_db()

# Configure Gemini AI
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))


@app.template_filter('split_sentence')
def split_sentence_filter(text, index):
    """Split remarks into sentences by '. ' and return the one at index."""
    if not text:
        return ""
    import re as _re
    # Split on ". " followed by capital letter — proper sentence boundary
    sentences = _re.split(r'(?<=[.!?])\s+(?=[A-Z])', text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]
    if index < len(sentences):
        s = sentences[index]
        return s if s.endswith('.') else s + '.'
    return ""


# ── Validation ──────────────────────────────────────────────────────────────────

def validate_patient_data(full_name, dob, email, age, gender, glucose, haemoglobin, cholesterol):
    errors = []
    if not full_name.strip() or len(full_name.strip()) < 2:
        errors.append("Full name must be at least 2 characters.")
    try:
        dob_date = date.fromisoformat(dob)
        if dob_date > date.today():
            errors.append("Date of birth cannot be a future date.")
        if dob_date.year < 1900:
            errors.append("Date of birth seems invalid (before 1900).")
    except ValueError:
        errors.append("Invalid date of birth. Please select a valid date.")
    email_pattern = r'^[\w\.\+\-]+@[\w\.-]+\.\w{2,}$'
    if not re.match(email_pattern, email.strip()):
        errors.append("Invalid email address format (e.g. name@example.com).")
    try:
        age_int = int(age)
        if age_int < 1 or age_int > 120:
            errors.append("Age must be between 1 and 120.")
    except (ValueError, TypeError):
        errors.append("Age must be a whole number.")
    if gender not in ["Male", "Female", "Other"]:
        errors.append("Please select a valid gender.")
    for label, value in [("Glucose", glucose), ("Haemoglobin", haemoglobin), ("Cholesterol", cholesterol)]:
        if not value:
            errors.append(f"{label} value is required.")
            continue
        try:
            v = float(value)
            if v < 0:
                errors.append(f"{label} cannot be negative.")
        except (ValueError, TypeError):
            errors.append(f"{label} must be a numeric value.")
    return errors


# ── Age-based consultation advice ───────────────────────────────────────────────

def get_age_advice(age):
    age = int(age)
    if age < 18:
        return {
            "level": "info",
            "title": "Age Guidance — Under 18",
            "text": "Consult a paediatrician before making any dietary or medication changes. Parental supervision is advised for all health decisions."
        }
    elif age < 30:
        return {
            "level": "info",
            "title": "Age Guidance — 18 to 29 years",
            "text": "Annual health check-ups are recommended. Focus on building healthy habits early — balanced diet, regular exercise, and adequate sleep."
        }
    elif age < 45:
        return {
            "level": "info",
            "title": "Age Guidance — 30 to 44 years",
            "text": "Schedule a full health screening every 1 to 2 years. Monitor blood pressure and weight regularly alongside blood tests."
        }
    elif age < 60:
        return {
            "level": "warning",
            "title": "Age Guidance — 45 to 59 years",
            "text": "Bi-annual health check-ups are strongly recommended. Risk of diabetes, hypertension and cardiovascular disease increases — consult a physician promptly if any value is abnormal."
        }
    else:
        return {
            "level": "danger",
            "title": "Urgent Age Guidance — 60 and above",
            "text": "Quarterly monitoring of blood values is advised. Consult a physician immediately if glucose, cholesterol or haemoglobin falls outside the normal range — complications can escalate rapidly at this age."
        }


# ── Dashboard stats ─────────────────────────────────────────────────────────────

def get_dashboard_stats(patients):
    normal  = sum(1 for p in patients if p["status_color"] == "success")
    monitor = sum(1 for p in patients if p["status_color"] == "warning")
    at_risk = sum(1 for p in patients if p["status_color"] == "danger")
    return normal, monitor, at_risk


# ── Blood value classification ──────────────────────────────────────────────────

def classify_blood_values(g, h, c, gender, age):
    hb_low   = 12.0 if gender == "Female" else 13.5
    hb_high  = 15.5 if gender == "Female" else 17.5
    hb_range = "12.0 to 15.5" if gender == "Female" else "13.5 to 17.5"

    if g < 70:
        g_cls = {"label": "Low", "level": "danger", "bar": int(g / 200 * 100),
                 "warning": "Hypoglycaemia risk — glucose is below the safe fasting level of 70 mg/dL."}
    elif g <= 100:
        g_cls = {"label": "Normal", "level": "success", "bar": int(g / 200 * 100), "warning": None}
    elif g <= 125:
        g_cls = {"label": "Pre-diabetic", "level": "warning", "bar": int(g / 200 * 100),
                 "warning": "Pre-diabetic range — impaired glucose regulation, high risk of developing type 2 diabetes if not addressed."}
    else:
        g_cls = {"label": "High", "level": "danger", "bar": min(int(g / 200 * 100), 98),
                 "warning": "Diabetic range — blood sugar critically elevated, active management and immediate physician review required."}

    if h < hb_low:
        sev = "danger" if h < (hb_low - 1.5) else "warning"
        h_cls = {"label": "Low — Anaemia", "level": sev, "bar": int(h / 20 * 100),
                 "warning": f"Haemoglobin below {hb_low} g/dL for {gender} — iron-deficiency anaemia confirmed, causing fatigue, dizziness and reduced oxygen supply to organs.",
                 "range": hb_range}
    elif h <= hb_high:
        h_cls = {"label": "Normal", "level": "success", "bar": int(h / 20 * 100),
                 "warning": None, "range": hb_range}
    else:
        h_cls = {"label": "High", "level": "warning", "bar": min(int(h / 20 * 100), 95),
                 "warning": "Haemoglobin above normal — may indicate dehydration, polycythaemia or other blood disorder.",
                 "range": hb_range}

    if c < 200:
        c_cls = {"label": "Desirable", "level": "success", "bar": int(c / 400 * 100), "warning": None}
    elif c < 240:
        c_cls = {"label": "Borderline High", "level": "warning", "bar": int(c / 400 * 100),
                 "warning": "Borderline high cholesterol — arterial plaque buildup risk is rising. Dietary changes and regular monitoring strongly advised."}
    else:
        c_cls = {"label": "High Risk", "level": "danger", "bar": min(int(c / 400 * 100), 96),
                 "warning": "High cholesterol — significantly elevated cardiovascular risk. Physician review, possible statin medication and strict dietary changes required."}

    issues = sum([g_cls["level"] != "success", h_cls["level"] != "success", c_cls["level"] != "success"])

    if issues == 0:
        overall = {"status": "Normal",  "color": "success", "summary": "All values within healthy range"}
    elif issues == 1:
        overall = {"status": "Monitor", "color": "warning", "summary": "1 value needs attention"}
    else:
        overall = {"status": "At Risk", "color": "danger",  "summary": f"{issues} values need attention"}

    return g_cls, h_cls, c_cls, overall


# ── AI Remarks ──────────────────────────────────────────────────────────────────

def get_ai_remarks(full_name, age, gender, glucose, haemoglobin, cholesterol):
    g, h, c = float(glucose), float(haemoglobin), float(cholesterol)
    age = int(age)

    hb_low   = 12.0 if gender == "Female" else 13.5
    hb_high  = 15.5 if gender == "Female" else 17.5
    hb_range = "12.0-15.5" if gender == "Female" else "13.5-17.5"

    # Precise status for every value
    if g < 70:
        g_status = f"CRITICALLY LOW at {g} mg/dL (normal 70-100) — hypoglycaemia, blood sugar dangerously below safe level"
    elif g <= 100:
        g_status = f"NORMAL at {g} mg/dL (healthy range 70-100)"
    elif g <= 110:
        g_status = f"MILDLY ELEVATED at {g} mg/dL (normal 70-100) — early pre-diabetic signal"
    elif g <= 125:
        g_status = f"PRE-DIABETIC at {g} mg/dL (normal 70-100) — impaired glucose regulation, high risk of type 2 diabetes"
    else:
        g_status = f"DIABETIC RANGE at {g} mg/dL (normal 70-100) — blood sugar critically elevated, active diabetes management required"

    if h < hb_low - 2:
        h_status = f"SEVERELY LOW at {h} g/dL (normal for {gender}: {hb_range}) — severe iron-deficiency anaemia, organ stress risk"
    elif h < hb_low:
        h_status = f"LOW at {h} g/dL (normal for {gender}: {hb_range}) — iron-deficiency anaemia, reduced oxygen transport"
    elif h <= hb_high:
        h_status = f"NORMAL at {h} g/dL (healthy for {gender}: {hb_range})"
    else:
        h_status = f"HIGH at {h} g/dL (normal {hb_range}) — possible polycythaemia or dehydration"

    if c < 200:
        c_status = f"DESIRABLE at {c} mg/dL (healthy: below 200)"
    elif c < 220:
        c_status = f"MILDLY ELEVATED at {c} mg/dL (desirable below 200) — borderline, dietary changes recommended"
    elif c < 240:
        c_status = f"BORDERLINE HIGH at {c} mg/dL (desirable below 200) — arterial plaque risk rising"
    else:
        c_status = f"HIGH RISK at {c} mg/dL (desirable below 200) — severely elevated, major cardiovascular and stroke risk"

    # Identify abnormal values
    abnormal_items = []
    normal_items   = []
    if not (70 <= g <= 100):
        abnormal_items.append(("glucose", g, g_status))
    else:
        normal_items.append(f"glucose at {g} mg/dL is normal")
    if not (hb_low <= h <= hb_high):
        abnormal_items.append(("haemoglobin", h, h_status))
    else:
        normal_items.append(f"haemoglobin at {h} g/dL is normal for {gender}")
    if c >= 200:
        abnormal_items.append(("cholesterol", c, c_status))
    else:
        normal_items.append(f"cholesterol at {c} mg/dL is desirable")

    all_normal = len(abnormal_items) == 0

    # Age-specific action sentence
    if age >= 60:
        action_sentence = (
            f"Given that {full_name} is {age} years old, these results require IMMEDIATE medical attention — "
            f"at this age abnormal blood values can escalate into serious complications such as heart failure, "
            f"diabetic coma, or severe anaemia much faster than in younger patients, and same-day physician contact is strongly advised."
        )
    elif age >= 45:
        action_sentence = (
            f"As {full_name} is {age} years old, a physician appointment within one week is strongly recommended "
            f"for a full evaluation including HbA1c test, full lipid panel, and cardiovascular risk scoring — "
            f"at this age these values significantly increase the combined risk of heart disease and diabetes."
        )
    elif age < 18:
        action_sentence = (
            f"As {full_name} is only {age} years old, a paediatrician must be consulted before any dietary changes, "
            f"iron supplements, or medication are introduced — adult reference ranges may not apply and "
            f"proper growth-stage assessment is essential before any treatment."
        )
    elif age < 30:
        action_sentence = (
            f"At {age} years old, {full_name} has a strong opportunity to correct these values through targeted lifestyle changes — "
            f"a follow-up blood test in 6 to 8 weeks is recommended to confirm improvement, "
            f"and a GP consultation is advised if values remain outside the healthy range."
        )
    else:
        action_sentence = (
            f"As {full_name} is {age} years old, a physician review within 2 to 3 weeks is advised "
            f"to determine whether dietary and lifestyle changes alone are sufficient or whether medication is needed — "
            f"early intervention at this stage can prevent these values from progressing to more serious conditions."
        )

    if all_normal:
        prompt = f"""You are a clinical health assistant. Write EXACTLY 3 sentences for a patient health report.
No preamble, no thinking, no markdown, no bullet points. Start directly with the patient's name.

Patient: {full_name}, Age: {age}, Gender: {gender}
ALL BLOOD VALUES NORMAL:
- Glucose: {g_status}
- Haemoglobin: {h_status}
- Cholesterol: {c_status}

Sentence 1: Confirm all three values are healthy. Explain what normal glucose means for diabetes prevention, what normal haemoglobin means for energy and oxygen levels, and what desirable cholesterol means for cardiovascular health.
Sentence 2: Recommend 2 specific foods to eat and 1 specific lifestyle habit to sustain these healthy levels long term.
Sentence 3: {action_sentence}

OUTPUT ONLY 3 SENTENCES. Begin with "{full_name}'s"."""

    else:
        abnormal_desc = "; ".join([s for _, _, s in abnormal_items])
        normal_desc   = "; ".join(normal_items) if normal_items else "all values are outside the healthy range"

        # Build food and cause guidance from known abnormal values
        eat_foods   = []
        avoid_foods = []
        cause_parts = []
        lifestyle   = "30 minutes of brisk walking daily"

        for name, val, _ in abnormal_items:
            if name == "glucose":
                if val >= 126:
                    eat_foods   += ["bitter gourd and fenugreek seeds (proven to lower blood sugar)", "whole oats and lentils (low glycaemic index)"]
                    avoid_foods += ["white rice, white bread and refined flour products", "sugary drinks, fruit juices and sweets"]
                    cause_parts += ["high carbohydrate and sugar diet", "physical inactivity reducing insulin sensitivity", "possible family history of diabetes"]
                    lifestyle    = "30 to 45 minutes of brisk walking or cycling after meals to lower post-meal glucose spikes"
                else:
                    eat_foods   += ["leafy greens (spinach, broccoli) and legumes (lentils, chickpeas)", "whole grains like brown rice and oats"]
                    avoid_foods += ["white rice and refined carbohydrates", "sugary snacks and beverages"]
                    cause_parts += ["diet high in refined carbohydrates", "sedentary lifestyle and low physical activity", "early insulin resistance"]
                    lifestyle    = "30 minutes of aerobic exercise 5 days a week to improve insulin sensitivity"
            if name == "haemoglobin":
                eat_foods   += ["iron-rich foods — red meat, chicken liver, spinach and fortified cereals", "vitamin C foods (oranges, tomatoes, capsicum) with every iron-rich meal to boost absorption"]
                avoid_foods += ["tea and coffee immediately before or after meals — tannins block iron absorption", "calcium-rich foods (milk, cheese) eaten at the same time as iron-rich foods"]
                cause_parts += ["diet lacking in iron-rich foods or poor iron absorption", "possible heavy menstrual blood loss (in women)", "chronic low-grade inflammation reducing haemoglobin production"]
                lifestyle    = "8 hours of quality sleep and light daily exercise to support red blood cell production"
            if name == "cholesterol":
                eat_foods   += ["fatty fish such as salmon and mackerel (omega-3 reduces LDL)", "oats with psyllium husk and walnuts to actively lower cholesterol"]
                avoid_foods += ["fried foods, fast food and anything containing trans fats or hydrogenated oils", "processed meats such as sausages, bacon and salami"]
                cause_parts += ["diet high in saturated and trans fats", "low physical activity reducing HDL (good cholesterol)", "possible genetic predisposition to high cholesterol (familial hypercholesterolaemia)"]
                lifestyle    = "40 minutes of aerobic exercise 5 days a week — this is the most effective non-medication intervention for lowering LDL cholesterol"

        # Deduplicate
        eat_foods   = list(dict.fromkeys(eat_foods))[:4]
        avoid_foods = list(dict.fromkeys(avoid_foods))[:3]
        cause_parts = list(dict.fromkeys(cause_parts))[:3]

        prompt = f"""You are a senior clinical health report writer. Write EXACTLY 4 detailed plain English sentences.
No preamble, no thinking, no markdown, no bullet points, no numbering. Every sentence must end with a full stop.
Be SPECIFIC — use the exact blood values provided. Each sentence must contain real medical detail.

Patient: {full_name}, Age: {age}, Gender: {gender}

ABNORMAL VALUES:
{abnormal_desc}

NORMAL VALUES:
{normal_desc}

Sentence 1 (Risk analysis): Name every abnormal value with its EXACT reading, explain the specific medical condition or disease each value indicates, and state what serious health consequences could occur if these values are left untreated over months or years.
Sentence 2 (Likely causes): Based on the specific abnormal values above, mention 2 to 3 likely lifestyle or dietary causes that commonly lead to these exact results — be practical and specific, not generic.
Sentence 3 (Food and lifestyle): Recommend these specific foods to EAT: {'; '.join(eat_foods[:2])}. Recommend avoiding: {'; '.join(avoid_foods[:2])}. Include this lifestyle change: {lifestyle}.
Sentence 4 (Action step): {action_sentence}

OUTPUT ONLY THE 4 SENTENCES. Begin sentence 1 directly with "{full_name}'s"."""

    # Gemini model fallback chain
    gemini_models = [
        "gemini-1.5-flash",
        "gemini-1.5-flash-8b",
        "gemini-1.0-pro",
        "gemini-2.0-flash-exp",
    ]

    system_instruction = (
        "You are a senior clinical health report writer. "
        "Write detailed, specific, medically informative sentences. "
        "NEVER write generic statements like 'medical review is needed'. "
        "ALWAYS use the patient's exact blood values and name every specific risk. "
        "No thinking, no reasoning, no preamble, no markdown, no bullet points, no numbering. "
        "Every sentence must end with a full stop. "
        "Begin the response directly with the patient's name."
    )

    for model_name in gemini_models:
        try:
            gemini_model = genai.GenerativeModel(
                model_name=model_name,
                system_instruction=system_instruction,
                generation_config=genai.GenerationConfig(
                    temperature=0.25,
                    max_output_tokens=650,
                )
            )
            response = gemini_model.generate_content(prompt)
            raw = response.text.strip()

            # Clean any stray markdown
            raw = re.sub(r'\*\*(.*?)\*\*', r'', raw)
            raw = re.sub(r'\*(.*?)\*',     r'', raw)
            raw = re.sub(r'#+\s+',          '',    raw)
            raw = re.sub(r'^\d+\.\s+',      '',    raw, flags=re.MULTILINE)

            skip = [
                "let's", "let me", "i need", "i will", "i should", "i'll",
                "the user", "they said", "they want", "we need", "we have",
                "sentence 1", "sentence 2", "sentence 3", "sentence 4",
                "here is", "here are", "here's",
                "thinking:", "reasoning:", "note:",
                "okay,", "alright,", "certainly,", "sure,",
                "as requested", "as instructed",
            ]
            lines = [l.strip() for l in raw.splitlines() if l.strip()]
            clean = [l for l in lines if not any(p in l.lower() for p in skip)]
            raw = ' '.join(clean).strip()

            if raw and not raw.endswith('.'):
                raw += '.'
            if raw and len(raw) > 100:
                return raw

        except Exception:
            continue

    # Detailed fallback built purely from our own data — never generic
    if all_normal:
        return (
            f"{full_name}'s glucose at {g} mg/dL confirms no diabetes risk, haemoglobin at {h} g/dL "
            f"confirms healthy oxygen-carrying capacity, and cholesterol at {c} mg/dL indicates low cardiovascular risk — "
            f"all three values reflect good overall metabolic health. "
            f"To sustain these levels, eat leafy greens and whole grains regularly and aim for 30 minutes of moderate exercise five days a week. "
            f"{action_sentence}"
        )
    else:
        parts = []
        food_lines = []
        cause_lines = []
        for name, val, _ in abnormal_items:
            if name == "glucose":
                if val >= 126:
                    parts.append(f"glucose at {val} mg/dL is in the diabetic range — uncontrolled blood sugar at this level causes progressive damage to kidneys, nerves, eyes and blood vessels, and significantly raises the risk of heart attack and stroke")
                    cause_lines.append("likely caused by a high-sugar and refined-carbohydrate diet combined with physical inactivity reducing the body's insulin sensitivity")
                    food_lines.append("eat bitter gourd, lentils and whole oats; strictly avoid white rice, sugary drinks and sweets")
                elif val >= 100:
                    parts.append(f"glucose at {val} mg/dL is in the pre-diabetic range — the body is already struggling to regulate blood sugar and without intervention type 2 diabetes will likely develop within 5 to 10 years")
                    cause_lines.append("likely caused by excess refined carbohydrate intake, sedentary lifestyle and early insulin resistance")
                    food_lines.append("eat leafy greens, lentils and whole grains; avoid white bread, white rice and sugary snacks")
                else:
                    parts.append(f"glucose at {val} mg/dL is critically low, indicating hypoglycaemia — without prompt correction this can cause confusion, fainting and in severe cases loss of consciousness")
                    cause_lines.append("likely caused by skipping meals, excessive exercise without adequate nutrition, or underlying metabolic conditions")
                    food_lines.append("eat frequent small meals with complex carbohydrates; carry glucose tablets or fruit juice for emergencies")
            if name == "haemoglobin":
                if h < hb_low - 2:
                    parts.append(f"haemoglobin at {h} g/dL is severely below the normal range for {gender} ({hb_range} g/dL) — this level of anaemia places dangerous strain on the heart as it must pump harder to compensate for reduced oxygen delivery, increasing the risk of heart failure")
                else:
                    parts.append(f"haemoglobin at {h} g/dL is below the normal range for {gender} ({hb_range} g/dL) — iron-deficiency anaemia at this level causes persistent fatigue, dizziness, shortness of breath and impaired cognitive function")
                cause_lines.append("likely caused by insufficient iron in the diet, poor iron absorption, or chronic blood loss")
                food_lines.append("eat red meat, chicken liver, spinach and fortified cereals paired with vitamin C; avoid tea and coffee with iron-rich meals")
            if name == "cholesterol":
                if c >= 240:
                    parts.append(f"cholesterol at {c} mg/dL is severely elevated — at this level arterial plaques form rapidly, dramatically increasing the risk of coronary artery disease, heart attack and stroke, often without any warning symptoms")
                else:
                    parts.append(f"cholesterol at {c} mg/dL is in the borderline-high range — arterial plaque is accumulating and if untreated this will progress to cardiovascular disease over the next several years")
                cause_lines.append("likely caused by a diet high in saturated and trans fats, low physical activity reducing HDL cholesterol, and possible genetic predisposition")
                food_lines.append("eat salmon, walnuts and oats; strictly avoid fried foods, processed meats and trans fats")

        s1 = full_name + "'s " + " and ".join(parts) + "."
        s2 = "These results are " + " and ".join(cause_lines) + "."
        s3 = "To address these values: " + "; ".join(food_lines) + f", and commit to {lifestyle} starting immediately."
        s4 = action_sentence

        return f"{s1} {s2} {s3} {s4}"


# ── Health Status Badge ─────────────────────────────────────────────────────────

def get_health_status(glucose, haemoglobin, cholesterol, gender="Other"):
    issues = 0
    try:
        g, h, c = float(glucose), float(haemoglobin), float(cholesterol)
        if g < 70 or g > 125:
            issues += 1
        hb_low = 12.0 if gender == "Female" else 13.5
        if h < hb_low or h > 17.5:
            issues += 1
        if c > 200:
            issues += 1
    except Exception:
        pass
    if issues == 0:
        return "Normal", "success"
    elif issues == 1:
        return "Monitor", "warning"
    return "At Risk", "danger"


# ── Routes ──────────────────────────────────────────────────────────────────────

@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/dashboard")
def index():
    search = request.args.get("search", "").strip()
    conn = get_connection()
    if search:
        patients = conn.execute(
            "SELECT * FROM patients WHERE full_name LIKE ? OR email LIKE ? ORDER BY id DESC",
            (f"%{search}%", f"%{search}%"),
        ).fetchall()
    else:
        patients = conn.execute("SELECT * FROM patients ORDER BY id DESC").fetchall()
    conn.close()

    patients_with_status = []
    for p in patients:
        gender = p["gender"] if "gender" in p.keys() else "Other"
        status_label, status_color = get_health_status(
            p["glucose"], p["haemoglobin"], p["cholesterol"], gender)
        patients_with_status.append({
            "id": p["id"], "full_name": p["full_name"], "dob": p["dob"],
            "email": p["email"],
            "age": p["age"] if "age" in p.keys() else "-",
            "gender": gender,
            "glucose": p["glucose"], "haemoglobin": p["haemoglobin"],
            "cholesterol": p["cholesterol"], "remarks": p["remarks"],
            "status_label": status_label, "status_color": status_color,
        })

    normal, monitor, at_risk = get_dashboard_stats(patients_with_status)
    return render_template("index.html", patients=patients_with_status,
                           search=search, normal=normal, monitor=monitor, at_risk=at_risk)


@app.route("/add", methods=["GET", "POST"])
def add_patient():
    if request.method == "POST":
        full_name   = request.form.get("full_name",   "").strip()
        dob         = request.form.get("dob",         "").strip()
        email       = request.form.get("email",       "").strip()
        age         = request.form.get("age",         "").strip()
        gender      = request.form.get("gender",      "").strip()
        glucose     = request.form.get("glucose",     "").strip()
        haemoglobin = request.form.get("haemoglobin", "").strip()
        cholesterol = request.form.get("cholesterol", "").strip()

        errors = validate_patient_data(full_name, dob, email, age, gender,
                                       glucose, haemoglobin, cholesterol)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("add.html", form_data=request.form)

        remarks = get_ai_remarks(full_name, int(age), gender,
                                 float(glucose), float(haemoglobin), float(cholesterol))
        conn = get_connection()
        conn.execute(
            "INSERT INTO patients "
            "(full_name, dob, email, age, gender, glucose, haemoglobin, cholesterol, remarks) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (full_name, dob, email, int(age), gender,
             float(glucose), float(haemoglobin), float(cholesterol), remarks),
        )
        conn.commit()
        conn.close()
        flash(f"Patient '{full_name}' added with AI health assessment.", "success")
        return redirect(url_for("index"))

    return render_template("add.html", form_data={})


@app.route("/edit/<int:patient_id>", methods=["GET", "POST"])
def edit_patient(patient_id):
    conn = get_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    conn.close()
    if not patient:
        flash("Patient record not found.", "danger")
        return redirect(url_for("index"))

    if request.method == "POST":
        full_name   = request.form.get("full_name",   "").strip()
        dob         = request.form.get("dob",         "").strip()
        email       = request.form.get("email",       "").strip()
        age         = request.form.get("age",         "").strip()
        gender      = request.form.get("gender",      "").strip()
        glucose     = request.form.get("glucose",     "").strip()
        haemoglobin = request.form.get("haemoglobin", "").strip()
        cholesterol = request.form.get("cholesterol", "").strip()

        errors = validate_patient_data(full_name, dob, email, age, gender,
                                       glucose, haemoglobin, cholesterol)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("edit.html", patient=patient, form_data=request.form)

        remarks = get_ai_remarks(full_name, int(age), gender,
                                 float(glucose), float(haemoglobin), float(cholesterol))
        conn = get_connection()
        conn.execute(
            "UPDATE patients SET full_name=?, dob=?, email=?, age=?, gender=?, "
            "glucose=?, haemoglobin=?, cholesterol=?, remarks=? WHERE id=?",
            (full_name, dob, email, int(age), gender,
             float(glucose), float(haemoglobin), float(cholesterol), remarks, patient_id),
        )
        conn.commit()
        conn.close()
        flash(f"Patient '{full_name}' updated with new AI assessment.", "success")
        return redirect(url_for("index"))

    return render_template("edit.html", patient=patient, form_data=patient)


@app.route("/delete/<int:patient_id>", methods=["POST"])
def delete_patient(patient_id):
    conn = get_connection()
    patient = conn.execute(
        "SELECT full_name FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if patient:
        conn.execute("DELETE FROM patients WHERE id = ?", (patient_id,))
        conn.commit()
        flash(f"Patient '{patient['full_name']}' deleted.", "info")
    else:
        flash("Patient not found.", "danger")
    conn.close()
    return redirect(url_for("index"))


@app.route("/view/<int:patient_id>")
def view_patient(patient_id):
    conn = get_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    conn.close()
    if not patient:
        flash("Patient record not found.", "danger")
        return redirect(url_for("index"))

    gender = patient["gender"] if "gender" in patient.keys() else "Other"
    age    = patient["age"]    if "age"    in patient.keys() else 0

    g_cls, h_cls, c_cls, overall = classify_blood_values(
        float(patient["glucose"]), float(patient["haemoglobin"]),
        float(patient["cholesterol"]), gender, int(age)
    )
    age_advice = get_age_advice(age)

    return render_template("view.html",
        patient=patient,
        g_cls=g_cls, h_cls=h_cls, c_cls=c_cls, overall=overall,
        age_advice=age_advice
    )


if __name__ == "__main__":
    app.run(debug=True)
