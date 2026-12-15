"""Separate SQLite audit trail; review never executes an advertising change."""
import json
from contextlib import contextmanager
import sqlite3
from datetime import datetime, timezone


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = path
        newly_created = not path.exists()
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reviews (
                report_id TEXT NOT NULL, position INTEGER NOT NULL, decision TEXT NOT NULL,
                created TEXT NOT NULL, PRIMARY KEY(report_id, position),
                FOREIGN KEY(report_id) REFERENCES reports(id));''')

        if newly_created:
            path.chmod(0o600)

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

    def history(self, limit=20):
        if not 1 <= limit <= 200:
            raise ValueError('History limit must be between 1 and 200')
        with self.connect() as db:
            rows = db.execute('SELECT payload, created FROM reports ORDER BY created DESC, rowid DESC LIMIT ?', (limit,)).fetchall()
        return [{**json.loads(payload), 'synced_at':created} for payload,created in rows]

    def get(self, report_id):
        with self.connect() as db:
            row = db.execute('SELECT payload, created FROM reports WHERE id=?', (report_id,)).fetchone()
        return {**json.loads(row[0]), 'synced_at':row[1]} if row else None

    def save_analysis(self, analysis):
        import hashlib
        payload = json.dumps(analysis, sort_keys=True, allow_nan=False)
        identifier = hashlib.sha256(payload.encode()).hexdigest()[:20]
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS analyses (id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO analyses VALUES (?,?,?)', (identifier, datetime.now(timezone.utc).isoformat(), payload))
        return identifier

    def latest_analysis(self):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS analyses (id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL)')
            row = db.execute('SELECT id, payload, created FROM analyses ORDER BY created DESC, rowid DESC LIMIT 1').fetchone()
        return {**json.loads(row[1]), 'id':row[0], 'saved_at':row[2]} if row else None

    def record_outcome(self, report_id, position, status, note):
        if status not in ('planned', 'implemented_externally', 'measured'):
            raise ValueError('Outcome status must be planned, implemented_externally or measured')
        report = self.get(report_id)
        if not report or not 0 <= position < len(report.get('recommendations', [])):
            raise ValueError('Recommendation does not exist')
        if not note or len(note) > 2000:
            raise ValueError('Supply a nonempty note of at most 2000 characters')
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS outcomes (report_id TEXT, position INTEGER, status TEXT, note TEXT, created TEXT)')
            db.execute('INSERT INTO outcomes VALUES (?,?,?,?,?)', (report_id, position, status, note, datetime.now(timezone.utc).isoformat()))
        return {'recorded':True, 'google_ads_changed':False}

    def outcomes(self):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS outcomes (report_id TEXT, position INTEGER, status TEXT, note TEXT, created TEXT)')
            return [dict(zip(('report_id','position','status','note','created'),row)) for row in db.execute('SELECT * FROM outcomes ORDER BY created DESC LIMIT 200')]

    def alert_transitions(self, alerts, *, observed_at, cooldown_hours=24):
        """Track active/recovered alerts. Return local events; never send a message."""
        import math
        stamp = datetime.fromisoformat(observed_at)
        if stamp.tzinfo is None or not math.isfinite(cooldown_hours) or cooldown_hours < 0:
            raise ValueError('Timezone-aware observation and nonnegative cooldown required')
        current = {str(a['key']):a for a in alerts}
        if len(current) != len(alerts):
            raise ValueError('Alert keys must be unique')
        events = []
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, active INTEGER, emitted TEXT, payload TEXT)')
            previous = {row[0]:row[1:] for row in db.execute('SELECT key, active, emitted, payload FROM alerts')}
            for key, alert in current.items():
                old = previous.get(key)
                due = old is None or not old[0] or (stamp-datetime.fromisoformat(old[1])).total_seconds() >= cooldown_hours*3600
                if due:
                    events.append({'state':'active', **alert})
                emitted = observed_at if due else old[1]
                db.execute('INSERT OR REPLACE INTO alerts VALUES (?,?,?,?)', (key,1,emitted,json.dumps(alert,allow_nan=False)))
            for key,(active,emitted,payload) in previous.items():
                if active and key not in current:
                    events.append({'state':'recovered', **json.loads(payload)})
                    db.execute('UPDATE alerts SET active=0 WHERE key=?', (key,))
        return events
