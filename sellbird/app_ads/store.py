"""Separate SQLite audit trail; review never executes an advertising change."""
import json
from contextlib import contextmanager
import sqlite3
from datetime import datetime, timezone


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reviews (
                report_id TEXT NOT NULL, position INTEGER NOT NULL, decision TEXT NOT NULL,
                created TEXT NOT NULL, PRIMARY KEY(report_id, position),
                FOREIGN KEY(report_id) REFERENCES reports(id));''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, report):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO reports VALUES (?,?,?)',
                       (report['id'], datetime.now(timezone.utc).isoformat(), json.dumps(report, allow_nan=False)))

    def latest(self):
        with self.connect() as db:
            row = db.execute('SELECT payload, created FROM reports ORDER BY created DESC, rowid DESC LIMIT 1').fetchone()
        if row is None:
            return None
        report = json.loads(row[0])
        report['synced_at'] = row[1]
        with self.connect() as db:
            decisions = dict(db.execute('SELECT position, decision FROM reviews WHERE report_id=?', (report['id'],)))
        for i, recommendation in enumerate(report['recommendations']):
            recommendation['position'] = i
            recommendation['decision'] = decisions.get(i, 'pending')
        return report

    def review(self, report_id, position, decision):
        if decision not in ('reviewed', 'dismissed'):
            raise ValueError('Decision must be reviewed or dismissed')
        with self.connect() as db:
            row = db.execute('SELECT payload FROM reports WHERE id=?', (report_id,)).fetchone()
            if row is None or not 0 <= position < len(json.loads(row[0])['recommendations']):
                raise ValueError('Recommendation does not exist')
            if db.execute('SELECT 1 FROM reviews WHERE report_id=? AND position=?', (report_id, position)).fetchone():
                raise ValueError('Recommendation has already been reviewed')
            db.execute('INSERT INTO reviews VALUES (?,?,?,?)',
                       (report_id, position, decision, datetime.now(timezone.utc).isoformat()))
