from pathlib import Path
from threading import Lock
from typing import Literal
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
app = FastAPI(title="Courierly API", version="1.0.0", description="Courier operations API powered by the Mini-Courier-Planner DAA algorithms.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
graph = load_graph(ROOT / "data" / "roads.csv")
parcels = load_parcels(ROOT / "data" / "parcels.csv")
statuses = {p.parcel_id: "Ready" for p in parcels}
lock = Lock()

class ParcelInput(BaseModel):
    parcel_id: str = Field(min_length=2, max_length=20)
    destination: str = Field(min_length=1, max_length=40)
    weight: int = Field(gt=0, le=10000)
    priority: int = Field(ge=1, le=5)
    deadline: str
    value: int = Field(ge=0)
    status: Literal["Ready", "In transit", "Delivered"] = "Ready"

class PlanInput(BaseModel):
    capacity: int = Field(default=25, gt=0, le=100000)
    depot: str = "DEPOT"

def serialize(p):
    return {"id": p.parcel_id, "destination": p.destination, "weight": p.weight, "value": p.value, "deadline": p.deadline.split(" ")[0], "priority": "High" if p.priority >= 4 else "Medium" if p.priority == 3 else "Low", "status": statuses.get(p.parcel_id, "Ready")}

@app.get("/")
def dashboard():
    return FileResponse(ROOT / "web" / "index.html")

@app.get("/api/health")
def health():
    return {"status": "ok", "service": "Courierly API", "algorithm_engine": "Mini-Courier-Planner"}

@app.get("/api/parcels")
def get_parcels():
    with lock:
        return {"parcels": [serialize(p) for p in prioritize_parcels(parcels)]}

@app.post("/api/parcels", status_code=201)
def add_parcel(payload: ParcelInput):
    with lock:
        if any(p.parcel_id.lower() == payload.parcel_id.lower() for p in parcels):
            raise HTTPException(status_code=409, detail="Parcel ID already exists.")
        if payload.destination not in graph:
            raise HTTPException(status_code=422, detail=f"Destination must be a node in the road network: {', '.join(sorted(graph))}.")
        try:
            from datetime import datetime
            datetime.strptime(payload.deadline, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=422, detail="Deadline must use YYYY-MM-DD format.")
        parcel = Parcel(payload.parcel_id, payload.destination, payload.weight, payload.priority, payload.deadline + " 23:59", payload.value)
        parcels.append(parcel)
        statuses[parcel.parcel_id] = payload.status
        return {"parcel": serialize(parcel)}

@app.patch("/api/parcels/{parcel_id}/status")
def update_status(parcel_id: str, status: Literal["Ready", "In transit", "Delivered"]):
    with lock:
        parcel = next((p for p in parcels if p.parcel_id.lower() == parcel_id.lower()), None)
        if parcel is None:
            raise HTTPException(status_code=404, detail="Parcel not found.")
        statuses[parcel.parcel_id] = status
        return {"parcel": serialize(parcel)}

@app.post("/api/plan")
def optimize_plan(payload: PlanInput):
    if payload.depot not in graph:
        raise HTTPException(status_code=422, detail="Unknown depot node.")
    with lock:
        available = [p for p in parcels if statuses.get(p.parcel_id, "Ready") == "Ready"]
    if not available:
        return {"selected": [], "total_weight": 0, "total_value": 0, "capacity": payload.capacity, "visit_order": [payload.depot], "road_path": [payload.depot], "route_distance": 0, "shortest_paths": {}}
    try:
        plan = create_plan(available, graph, payload.depot, payload.capacity)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "selected": [serialize(p) for p in plan["selected"]],
        "total_weight": plan["total_weight"],
        "total_value": plan["total_value"],
        "capacity": plan["capacity"],
        "visit_order": plan["visit_order"],
        "road_path": plan["road_path"],
        "route_distance": plan["route_distance"],
        "shortest_paths": plan["shortest_paths"],
        "algorithm": {"selection": "0/1 Knapsack Dynamic Programming", "shortest_path": "Dijkstra", "tour": "Nearest-Neighbor TSP heuristic"}
    }

app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
