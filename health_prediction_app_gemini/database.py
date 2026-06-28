import sqlite3

DB_NAME = "patients.db"

def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS patients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            dob TEXT NOT NULL,
            email TEXT NOT NULL,
            age INTEGER NOT NULL DEFAULT 0,
            gender TEXT NOT NULL DEFAULT 'Other',
            glucose REAL NOT NULL,
            haemoglobin REAL NOT NULL,
            cholesterol REAL NOT NULL,
            remarks TEXT DEFAULT ''
        )
    """)
    # Safe upgrade for existing databases
    for col_def in [
        "ALTER TABLE patients ADD COLUMN age INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE patients ADD COLUMN gender TEXT NOT NULL DEFAULT 'Other'"
    ]:
        try:
            cursor.execute(col_def)
        except Exception:
            pass
    conn.commit()
    conn.close()
