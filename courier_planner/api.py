import os
from datetime import datetime
from pathlib import Path
from threading import Lock
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .algorithms import prioritize_parcels
from .io_utils import load_graph, load_parcels
from .models import Parcel
from .planner import create_plan

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.getenv("DATABASE_URL")
app = FastAPI(title="Courierly API", version="2.0.0", description="Persistent courier operations with DAA-powered route planning.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
graph = load_graph(ROOT / "data" / "roads.csv")
lock = Lock()
DEMO_COORDS = {
    "DEPOT": [28.6139, 77.2090],
    "A": [28.6205, 77.2050], "B": [28.6170, 77.2200], "C": [28.6060, 77.2180],
    "D": [28.6080, 77.1980], "E": [28.6260, 77.2180], "F": [28.6000, 77.2290],
    "G": [28.6190, 77.1920], "H": [28.6320, 77.2110], "I": [28.5950, 77.2070],
    "J": [28.6120, 77.2350], "K": [28.6280, 77.2320], "L": [28.6380, 77.2220]
}

class ParcelInput(BaseModel):
    parcel_id: str = Field(min_length=2, max_length=20)
    destination: str = Field(min_length=1, max_length=40)
    weight: float = Field(gt=0, le=10000)
    priority: int = Field(ge=1, le=5)
    deadline: str
    value: int = Field(ge=0)
    status: str = "Ready"

class PlanInput(BaseModel):
    capacity: int = Field(default=25, gt=0, le=100000)
    depot: str = "DEPOT"

def db():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10)

def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS parcels (
            parcel_id TEXT PRIMARY KEY,
            destination TEXT NOT NULL,
            weight NUMERIC(10,2) NOT NULL CHECK (weight > 0),
            priority INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 5),
            deadline DATE NOT NULL,
            value INTEGER NOT NULL DEFAULT 0 CHECK (value >= 0),
            status TEXT NOT NULL DEFAULT 'Ready' CHECK (status IN ('Ready','In transit','Delivered')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_parcels_status ON parcels(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_parcels_priority_deadline ON parcels(priority DESC, deadline ASC)")
        count = conn.execute("SELECT COUNT(*) AS count FROM parcels").fetchone()["count"]
        if count == 0:
            seed = load_parcels(ROOT / "data" / "parcels.csv")
            for p in seed:
                conn.execute("INSERT INTO parcels (parcel_id,destination,weight,priority,deadline,value) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (parcel_id) DO NOTHING", (p.parcel_id,p.destination,int(p.weight),p.priority,p.deadline.split(" ")[0],p.value))

@app.on_event("startup")
def startup():
    init_db()

def serialize(row):
    return {"id": row["parcel_id"], "destination": row["destination"], "weight": float(row["weight"]), "value": row["value"], "deadline": row["deadline"].isoformat(), "priority": "High" if row["priority"] >= 4 else "Medium" if row["priority"] == 3 else "Low", "status": row["status"]}

def model(row):
    return Parcel(row["parcel_id"], row["destination"], int(float(row["weight"])), row["priority"], row["deadline"].isoformat() + " 23:59", row["value"])

@app.get("/")
def dashboard():
    return FileResponse(ROOT / "web" / "index.html")

@app.get("/api/health")
def health():
    try:
        with db() as conn:
            conn.execute("SELECT 1")
        return {"status":"ok","service":"Courierly API","database":"connected"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}")

@app.get("/api/parcels")
def get_parcels():
    with db() as conn:
        rows = conn.execute("SELECT * FROM parcels ORDER BY priority DESC, deadline ASC, created_at DESC").fetchall()
    return {"parcels":[serialize(row) for row in rows]}

@app.post("/api/parcels", status_code=201)
def add_parcel(payload: ParcelInput):
    if payload.destination not in graph:
        raise HTTPException(status_code=422, detail=f"Choose a road-network node: {', '.join(sorted(graph))}.")
    try:
        deadline = datetime.strptime(payload.deadline, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Deadline must use YYYY-MM-DD format.")
    if payload.status not in ("Ready","In transit","Delivered"):
        raise HTTPException(status_code=422, detail="Invalid parcel status.")
    try:
        with db() as conn:
            row = conn.execute("INSERT INTO parcels (parcel_id,destination,weight,priority,deadline,value,status) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *", (payload.parcel_id.strip(),payload.destination.strip(),payload.weight,payload.priority,deadline,payload.value,payload.status)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Parcel ID already exists.")
    return {"parcel":serialize(row)}

@app.patch("/api/parcels/{parcel_id}/status")
def update_status(parcel_id: str, status: str):
    if status not in ("Ready","In transit","Delivered"):
        raise HTTPException(status_code=422, detail="Invalid parcel status.")
    with db() as conn:
        row = conn.execute("UPDATE parcels SET status=%s,updated_at=NOW() WHERE LOWER(parcel_id)=LOWER(%s) RETURNING *", (status,parcel_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Parcel not found.")
    return {"parcel":serialize(row)}

@app.post("/api/plan")
def optimize_plan(payload: PlanInput):
    if payload.depot not in graph:
        raise HTTPException(status_code=422, detail="Unknown depot node.")
    with db() as conn:
        rows = conn.execute("SELECT * FROM parcels WHERE status='Ready' ORDER BY priority DESC, deadline ASC").fetchall()
    available = [model(row) for row in rows]
    if not available:
        return {"selected":[],"total_weight":0,"total_value":0,"capacity":payload.capacity,"visit_order":[payload.depot],"road_path":[payload.depot],"route_distance":0,"shortest_paths":{},"coordinates":DEMO_COORDS}
    try:
        plan = create_plan(available, graph, payload.depot, payload.capacity)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"selected":[serialize(next(row for row in rows if row["parcel_id"]==p.parcel_id)) for p in plan["selected"]],"total_weight":plan["total_weight"],"total_value":plan["total_value"],"capacity":plan["capacity"],"visit_order":plan["visit_order"],"road_path":plan["road_path"],"route_distance":plan["route_distance"],"shortest_paths":plan["shortest_paths"],"coordinates":DEMO_COORDS,"algorithm":{"selection":"0/1 Knapsack Dynamic Programming","shortest_path":"Dijkstra","tour":"Nearest-Neighbor TSP heuristic"}}

app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
