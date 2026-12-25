"""The test client shared by the playground tests (kept out of conftest so its name cannot clash)."""
import itertools

from fastapi.testclient import TestClient

from diabetesworld import DiabetesWorld
from diabetesworld.playground.server import create_app

HEADERS = {"origin": "http://127.0.0.1", "x-requested-with": "diabetesworld-playground"}
_ops = itertools.count()


class Client:
    def __init__(self, data_dir):
        self.app = create_app(data_dir)
        self.http = TestClient(self.app, base_url="http://127.0.0.1")

    def get(self, path, status=200):
        r = self.http.get(path)
        assert r.status_code == status, (path, r.status_code, r.text[:300])
        return r.json()

    def post(self, path, status=200, op_id=None, **body):
        r = self.http.post(path, json={"op_id": op_id or f"test-{next(_ops):08d}", **body}, headers=HEADERS)
        assert r.status_code == status, (path, r.status_code, r.text[:300])
        return r.json()

    def open(self, patient_id):
        return self.post("/api/cases", patient_id=patient_id)

    def treatment(self, patient_id):
        case = self.open(patient_id)["id"]
        self.post(f"/api/cases/{case}/start")
        return case
