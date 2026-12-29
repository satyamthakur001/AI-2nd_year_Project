from ast import literal_eval
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import string
from typing import List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_PATH = BASE_DIR / "safeschool_frontend.html"
DB_PATH = BASE_DIR / "safeschool.db"

# --- DATABASE SETUP (SQLite) ---
SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_PATH.as_posix()}"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

ALLOWED_STATUSES = Literal[
    "Pending", "Investigating", "Resolved", "Closed", "Escalated"
]


def utc_now() -> datetime:
  return datetime.now(timezone.utc)


def to_utc_iso(dt: Optional[datetime]) -> str:
  if dt is None:
    return utc_now().isoformat()
  if dt.tzinfo is None:
    dt = dt.replace(tzinfo=timezone.utc)
  return dt.isoformat()


def parse_updates(raw: Optional[str], fallback_dt: Optional[datetime] = None) -> List[dict]:
  if not raw:
    return [
        {
            "status": "Pending",
            "date": to_utc_iso(fallback_dt),
            "message": "Report received.",
        }
    ]
  try:
    data = json.loads(raw)
    if isinstance(data, list):
      return data
  except (TypeError, ValueError):
    pass
  # Fallback for legacy single-quoted Python list strings
  try:
    data = literal_eval(raw)
    if isinstance(data, list):
      return [
          {
              "status": str(item.get("status", "Pending")),
              "date": item.get("date") or to_utc_iso(fallback_dt),
              "message": str(item.get("message", "Status updated.")),
          }
          for item in data
          if isinstance(item, dict)
      ]
  except (SyntaxError, ValueError):
    pass
  return [
      {
          "status": "Pending",
          "date": to_utc_iso(fallback_dt),
          "message": "Report received.",
      }
  ]


class ReportDB(Base):
  __tablename__ = "reports"

  id = Column(Integer, primary_key=True, index=True)
  code = Column(String, unique=True, index=True)
  title = Column(String, index=True)
  description = Column(Text)
  type = Column(String, index=True)
  severity = Column(String)
  date = Column(String, nullable=True)
  time = Column(String, nullable=True)
  school = Column(String)
  location = Column(String, nullable=True)
  role = Column(String, nullable=True)
  repeat = Column(String, nullable=True)
  people = Column(Text, nullable=True)
  witnesses = Column(Text, nullable=True)
  impact = Column(String, nullable=True)
  status = Column(String, default="Pending")
  created_at = Column(DateTime, default=lambda: utc_now().replace(tzinfo=None))
  updates = Column(Text, default="[]")


Base.metadata.create_all(bind=engine)

# --- FASTAPI APP ---
app = FastAPI(
    title="Safe School Backend",
    description=(
        "API for student-to-staff online bullying complaint system"
    ),
    version="1.0.0",
)

# Enable CORS so the frontend can communicate with this backend smoothly
# (also works when opened directly via file://)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, replace with your frontend domain
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Dependency to get DB session
def get_db():
  db = SessionLocal()
  try:
    yield db
  finally:
    db.close()


# --- PYDANTIC SCHEMAS ---
class StatusHistoryItem(BaseModel):
  status: str
  date: str
  message: str


class ReportCreate(BaseModel):
  type: str
  severity: str
  title: str = Field(..., min_length=4, max_length=100)
  description: str = Field(..., min_length=15, max_length=2500)
  date: Optional[str] = None
  time: Optional[str] = None
  school: str = Field(..., min_length=1, max_length=120)
  location: Optional[str] = None
  role: Optional[str] = None
  repeat: Optional[str] = None
  people: Optional[str] = None
  witnesses: Optional[str] = None
  impact: Optional[str] = None


class StatusUpdate(BaseModel):
  status: ALLOWED_STATUSES
  message: Optional[str] = Field(default=None, max_length=300)


class ReportResponse(ReportCreate):
  model_config = ConfigDict(from_attributes=True)

  code: str
  status: str
  created_at: str
  updates: List[StatusHistoryItem] = Field(default_factory=list)


def serialize_report(report: ReportDB) -> ReportResponse:
  return ReportResponse(
      code=report.code,
      title=report.title,
      description=report.description,
      type=report.type,
      severity=report.severity,
      date=report.date,
      time=report.time,
      school=report.school,
      location=report.location,
      role=report.role,
      repeat=report.repeat,
      people=report.people,
      witnesses=report.witnesses,
      impact=report.impact,
      status=report.status,
      created_at=to_utc_iso(report.created_at),
      updates=parse_updates(report.updates, report.created_at),
  )


# Helper generator for tracking code
def generate_tracking_code() -> str:
  return "SAFE-" + "".join(
      random.choices(string.ascii_uppercase + string.digits, k=6)
  )


# --- FRONTEND ROUTE ---


@app.get("/", include_in_schema=False)
def serve_frontend():
  if not FRONTEND_PATH.exists():
    raise HTTPException(
        status_code=404, detail="safeschool_frontend.html not found"
    )
  return FileResponse(FRONTEND_PATH)


# --- API ENDPOINTS ---


@app.post("/api/reports", response_model=ReportResponse, status_code=201)
def create_report(report_in: ReportCreate, db: Session = Depends(get_db)):
  code = generate_tracking_code()
  while db.query(ReportDB).filter(ReportDB.code == code).first():
    code = generate_tracking_code()

  now = utc_now()
  initial_updates = [
      {
          "status": "Pending",
          "date": now.isoformat(),
          "message": "Report submitted and saved to the Safe School database.",
      }
  ]

  db_report = ReportDB(
      code=code,
      title=report_in.title.strip(),
      description=report_in.description.strip(),
      type=report_in.type,
      severity=report_in.severity,
      date=report_in.date,
      time=report_in.time,
      school=report_in.school.strip(),
      location=report_in.location,
      role=report_in.role,
      repeat=report_in.repeat,
      people=report_in.people,
      witnesses=report_in.witnesses,
      impact=report_in.impact,
      status="Pending",
      created_at=now.replace(tzinfo=None),
      updates=json.dumps(initial_updates),
  )
  db.add(db_report)
  db.commit()
  db.refresh(db_report)
  return serialize_report(db_report)


@app.get("/api/reports", response_model=List[ReportResponse])
def get_all_reports(db: Session = Depends(get_db)):
  reports = db.query(ReportDB).order_by(ReportDB.created_at.desc()).all()
  return [serialize_report(r) for r in reports]


@app.get("/api/reports/{code}", response_model=ReportResponse)
def get_report_by_code(code: str, db: Session = Depends(get_db)):
  report = (
      db.query(ReportDB)
      .filter(ReportDB.code.ilike(code.strip()))
      .first()
  )
  if not report:
    raise HTTPException(status_code=404, detail="Report not found")
  return serialize_report(report)


@app.patch("/api/reports/{code}/status", response_model=ReportResponse)
def update_report_status(
    code: str, status_in: StatusUpdate, db: Session = Depends(get_db)
):
  report = (
      db.query(ReportDB)
      .filter(ReportDB.code.ilike(code.strip()))
      .first()
  )
  if not report:
    raise HTTPException(status_code=404, detail="Report not found")

  history = parse_updates(report.updates, report.created_at)
  note = (
      status_in.message.strip()
      if status_in.message and status_in.message.strip()
      else f"Status changed to {status_in.status} in the portal dashboard."
  )
  history.append(
      {
          "status": status_in.status,
          "date": utc_now().isoformat(),
          "message": note,
      }
  )

  report.status = status_in.status
  report.updates = json.dumps(history)
  db.commit()
  db.refresh(report)
  return serialize_report(report)


@app.delete("/api/reports")
def clear_all_reports(db: Session = Depends(get_db)):
  deleted = db.query(ReportDB).delete()
  db.commit()
  return {"deleted": deleted}


@app.get("/api/stats")
def get_dashboard_stats(db: Session = Depends(get_db)):
  total = db.query(ReportDB).count()
  pending = (
      db.query(ReportDB)
      .filter(ReportDB.status.in_(["Pending", "Investigating"]))
      .count()
  )
  critical = (
      db.query(ReportDB)
      .filter(ReportDB.severity.in_(["High", "Critical"]))
      .count()
  )
  resolved = (
      db.query(ReportDB)
      .filter(ReportDB.status.in_(["Resolved", "Closed"]))
      .count()
  )
  return {
      "total": total,
      "pending": pending,
      "critical": critical,
      "resolved": resolved,
  }


if __name__ == "__main__":
  import uvicorn
  uvicorn.run("end:app", host="127.0.0.1", port=8000, reload=True)
