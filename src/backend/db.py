import json
import logging
import os
import time
from pathlib import Path
import bcrypt
from sqlalchemy import create_engine, func, inspect, text
from sqlalchemy.orm import sessionmaker

from src.config import PROJECT_ROOT
from src.backend.models import Base, User, Flow, Threat, Blocklist, Settings, MLFeedback

logger = logging.getLogger(__name__)

DB_PATH = PROJECT_ROOT / "data" / "aegis.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def _migrate_schema():
    """Add columns introduced after a database file was first created (create_all won't)."""
    insp = inspect(engine)
    if "threats" not in insp.get_table_names():
        return
    existing = {c["name"] for c in insp.get_columns("threats")}
    with engine.begin() as conn:
        for col in ("mitre_json", "features_json"):
            if col not in existing:
                conn.execute(text(f"ALTER TABLE threats ADD COLUMN {col} TEXT"))

def init_db():
    try:
        Base.metadata.create_all(bind=engine)
        _migrate_schema()
        db = SessionLocal()
        try:
            seed_users(db)
        finally:
            db.close()
        logger.info("Database initialized successfully with SQLAlchemy.")
    except Exception as e:
        logger.error(f"Database initialization failed: {e}")

def seed_users(db):
    if db.query(User).count() == 0:
        # Demo defaults; override with AEGIS_ADMIN_PASSWORD / AEGIS_ANALYST_PASSWORD for any real deployment.
        admin_pw = os.getenv("AEGIS_ADMIN_PASSWORD", "admin123")
        analyst_pw = os.getenv("AEGIS_ANALYST_PASSWORD", "analyst123")
        db.add(User(username="admin", password_hash=hash_password(admin_pw), role="admin"))
        db.add(User(username="analyst", password_hash=hash_password(analyst_pw), role="analyst"))
        db.commit()
        if admin_pw == "admin123" or analyst_pw == "analyst123":
            logger.warning("Seeded users with the DEFAULT demo passwords - set "
                           "AEGIS_ADMIN_PASSWORD / AEGIS_ANALYST_PASSWORD before exposing this server.")
        else:
            logger.info("Seeded admin and analyst users from environment passwords.")

def insert_flow(flow_data):
    db = SessionLocal()
    try:
        flow_info = flow_data.get("flow", {})
        flow = Flow(
            timestamp=flow_data.get("timestamp"),
            src_ip=flow_info.get("src_ip"),
            src_port=flow_info.get("src_port"),
            dst_ip=flow_info.get("dst_ip"),
            dst_port=flow_info.get("dst_port"),
            protocol=flow_info.get("protocol"),
            flags=flow_info.get("flags"),
            prediction=flow_info.get("prediction")
        )
        db.add(flow)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to insert flow: {e}")
    finally:
        db.close()

def insert_threat(threat_data):
    db = SessionLocal()
    try:
        cog = threat_data.get("cognitive_report", {})
        mitigation = json.dumps(cog.get("Recommended_Mitigation", []))
        threat = Threat(
            timestamp=threat_data.get("timestamp"),
            attack_type=threat_data.get("attack_type"),
            threat_analysis=cog.get("Threat_Analysis", ""),
            confidence=cog.get("Confidence_Validation", ""),
            mitigation_json=mitigation,
            mitre_json=json.dumps(cog.get("MITRE_Techniques", [])),
            features_json=json.dumps(threat_data.get("features") or {})
        )
        db.add(threat)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to insert threat: {e}")
    finally:
        db.close()

def insert_block(ip, reason, timestamp):
    db = SessionLocal()
    try:
        existing = db.query(Blocklist).filter(Blocklist.ip == ip).first()
        if not existing:
            block = Blocklist(timestamp=timestamp, ip=ip, reason=reason)
            db.add(block)
            db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to insert block: {e}")
    finally:
        db.close()

def get_recent_flows(limit=100):
    db = SessionLocal()
    try:
        rows = db.query(Flow).order_by(Flow.timestamp.desc()).limit(limit).all()
        result = []
        for row in rows:
            result.append({
                "type": "flow",
                "timestamp": row.timestamp,
                "flow": {
                    "src_ip": row.src_ip,
                    "src_port": row.src_port,
                    "dst_ip": row.dst_ip,
                    "dst_port": row.dst_port,
                    "protocol": row.protocol,
                    "flags": row.flags,
                    "prediction": row.prediction
                }
            })
        return result[::-1]
    finally:
        db.close()

def get_recent_threats(limit=100):
    db = SessionLocal()
    try:
        rows = db.query(Threat).order_by(Threat.timestamp.desc()).limit(limit).all()
        result = []
        for row in rows:
            mitigation = []
            if row.mitigation_json:
                try:
                    mitigation = json.loads(row.mitigation_json)
                except Exception:
                    mitigation = []
            mitre, features = [], {}
            try:
                mitre = json.loads(row.mitre_json) if row.mitre_json else []
                features = json.loads(row.features_json) if row.features_json else {}
            except Exception:
                pass
            result.append({
                "type": "threat",
                "timestamp": row.timestamp,
                "attack_type": row.attack_type,
                "features": features,
                "cognitive_report": {
                    "Threat_Analysis": row.threat_analysis or "",
                    "Confidence_Validation": row.confidence or "",
                    "Recommended_Mitigation": mitigation,
                    "MITRE_Techniques": mitre
                }
            })
        # Oldest -> newest, like get_recent_flows(); the dashboard treats the last item as "latest".
        return result[::-1]
    finally:
        db.close()

def count_threats() -> int:
    db = SessionLocal()
    try:
        return db.query(func.count(Threat.id)).scalar() or 0
    finally:
        db.close()

def get_blocklist():
    db = SessionLocal()
    try:
        rows = db.query(Blocklist).order_by(Blocklist.timestamp.desc()).all()
        result = []
        for row in rows:
            result.append({
                "type": "block",
                "timestamp": row.timestamp,
                "ip": row.ip,
                "reason": row.reason
            })
        return result
    finally:
        db.close()

def get_setting(key: str):
    db = SessionLocal()
    try:
        setting = db.query(Settings).filter(Settings.key == key).first()
        return setting.value if setting else None
    finally:
        db.close()

def set_setting(key: str, value: str):
    db = SessionLocal()
    try:
        setting = db.query(Settings).filter(Settings.key == key).first()
        if setting:
            setting.value = value
        else:
            setting = Settings(key=key, value=value)
            db.add(setting)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to set setting {key}: {e}")
    finally:
        db.close()

def insert_ml_feedback(threat_id: int, is_true_positive: bool = True, timestamp: int = None):
    if timestamp is None:
        timestamp = int(time.time() * 1000)
    db = SessionLocal()
    try:
        fb = MLFeedback(threat_id=threat_id, is_true_positive=is_true_positive, timestamp=timestamp)
        db.add(fb)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to insert ML feedback: {e}")
    finally:
        db.close()
