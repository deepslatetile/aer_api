import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "aer.db"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS airlines (
            airline_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            airline_name TEXT NOT NULL,
            website      TEXT,
            api_key      TEXT UNIQUE NOT NULL,
            color        TEXT DEFAULT '#96C2FF',
            ping_role    TEXT,
            banner_url   TEXT
        );

        CREATE TABLE IF NOT EXISTS flights (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            flight_number   TEXT NOT NULL,
            airline_id      INTEGER NOT NULL REFERENCES airlines(airline_id) ON DELETE CASCADE,
            departure       TEXT,
            arrival         TEXT,
            ptfs_departure  TEXT,
            ptfs_arrival    TEXT,
            aircraft        TEXT,
            status          TEXT DEFAULT 'Scheduled',
            route_type      TEXT DEFAULT 'ptfs',
            departure_time  INTEGER,
            arrival_time    INTEGER,
            line_color      TEXT DEFAULT '#FFFFFF',
            updated_at      INTEGER,
            UNIQUE(airline_id, flight_number)
        );

        CREATE TABLE IF NOT EXISTS board (
            id         INTEGER PRIMARY KEY CHECK (id = 1),
            message_id TEXT
        );

        INSERT OR IGNORE INTO board (id, message_id) VALUES (1, NULL);
        """
    )
    cols = [r["name"] for r in c.execute("PRAGMA table_info(airlines)").fetchall()]
    if "banner_url" not in cols:
        c.execute("ALTER TABLE airlines ADD COLUMN banner_url TEXT")

    conn.commit()
    conn.close()


def get_airline_by_key(api_key):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM airlines WHERE api_key = ?", (api_key,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_flight(airline_id, flight_number):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM flights WHERE airline_id = ? AND flight_number = ?",
        (airline_id, flight_number),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def upsert_flight(airline_id, data):
    conn = get_db()
    c = conn.cursor()
    existing = c.execute(
        "SELECT id FROM flights WHERE airline_id = ? AND flight_number = ?",
        (airline_id, data["flight_number"]),
    ).fetchone()

    if existing:
        fields = []
        values = []
        for k in (
            "departure", "arrival", "ptfs_departure", "ptfs_arrival",
            "aircraft", "status", "route_type", "departure_time",
            "arrival_time", "line_color",
        ):
            if k in data:
                fields.append(f"{k} = ?")
                values.append(data[k])
        fields.append("updated_at = ?")
        values.append(data.get("updated_at"))
        values.append(existing["id"])
        c.execute(f"UPDATE flights SET {', '.join(fields)} WHERE id = ?", values)
        fid = existing["id"]
    else:
        c.execute(
            """
            INSERT INTO flights (
                flight_number, airline_id, departure, arrival,
                ptfs_departure, ptfs_arrival, aircraft, status, route_type,
                departure_time, arrival_time, line_color, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["flight_number"], airline_id,
                data.get("departure", ""), data.get("arrival", ""),
                data.get("ptfs_departure", ""), data.get("ptfs_arrival", ""),
                data.get("aircraft", ""), data.get("status", "Scheduled"),
                data.get("route_type", "ptfs"),
                data.get("departure_time", 0), data.get("arrival_time", 0),
                data.get("line_color", "#FFFFFF"), data.get("updated_at"),
            ),
        )
        fid = c.lastrowid
    conn.commit()
    conn.close()
    return fid


def delete_flight(airline_id, flight_number):
    conn = get_db()
    c = conn.cursor()
    c.execute(
        "DELETE FROM flights WHERE airline_id = ? AND flight_number = ?",
        (airline_id, flight_number),
    )
    deleted = c.rowcount
    conn.commit()
    conn.close()
    return deleted > 0


def get_all_flights():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT f.*, a.airline_name, a.website, a.color AS airline_color,
               a.banner_url
        FROM flights f
        JOIN airlines a ON a.airline_id = f.airline_id
        ORDER BY f.departure_time ASC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_board_message_id():
    conn = get_db()
    row = conn.execute("SELECT message_id FROM board WHERE id = 1").fetchone()
    conn.close()
    return row["message_id"] if row else None


def set_board_message_id(message_id):
    conn = get_db()
    conn.execute("UPDATE board SET message_id = ? WHERE id = 1", (message_id,))
    conn.commit()
    conn.close()


def list_airlines():
    conn = get_db()
    rows = conn.execute("SELECT * FROM airlines ORDER BY airline_name").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_airline(data):
    conn = get_db()
    c = conn.cursor()
    c.execute(
        """INSERT INTO airlines (airline_name, website, api_key, color, ping_role, banner_url)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            data["airline_name"], data.get("website", ""),
            data["api_key"], data.get("color", "#96C2FF"),
            data.get("ping_role", ""), data.get("banner_url", ""),
        ),
    )
    conn.commit()
    aid = c.lastrowid
    conn.close()
    return aid


def update_airline(airline_id, data):
    conn = get_db()
    c = conn.cursor()
    fields = []
    values = []
    for k in ("airline_name", "website", "api_key", "color", "ping_role", "banner_url"):
        if k in data:
            fields.append(f"{k} = ?")
            values.append(data[k])
    if fields:
        values.append(airline_id)
        c.execute(f"UPDATE airlines SET {', '.join(fields)} WHERE airline_id = ?", values)
        conn.commit()
    conn.close()


def delete_airline(airline_id):
    conn = get_db()
    conn.execute("DELETE FROM airlines WHERE airline_id = ?", (airline_id,))
    conn.commit()
    conn.close()