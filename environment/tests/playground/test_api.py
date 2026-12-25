import json
import re
import socket
import sqlite3
from pathlib import Path

import pytest
from playground_client import HEADERS, Client

from diabetesworld import DiabetesWorld
from diabetesworld.playground import default_data_dir, main, server

ACTIONS = ["BASAL_UP", "MAINTAIN", "MEAL_COVER_UP", "BASAL_DOWN"]
OLD_NAME = "Diabetes" + "Gym"
INTERNAL = ("wm.", OLD_NAME.lower(), "t0" + "q", "p0-", "rel-", "draw", "generator")
HIDDEN = ("patient_fingerprint", "hidden", "reference_class", "true_class", "stored_patient", "env_run_seed")


def _keys(x):
    if isinstance(x, dict):
        yield from x
        for v in x.values():
            yield from _keys(v)
    elif isinstance(x, list):
        for v in x:
            yield from _keys(v)


def test_ready_and_library(client, patients):
    ready = client.get("/api/ready")
    assert ready["state"] == "ready" and ready["patients"] == len(patients) > 0
    listed = client.get("/api/patients")["patients"]
    assert [p["id"] for p in listed] == [p.id for p in patients]
    assert set(listed[0]) == {"id", "title", "task", "summary", "age_band", "sex", "bmi_band", "scenario", "tags"}


def test_full_episode_matches_the_sdk_and_survives_a_restart(client, data_dir, managed):
    case = client.treatment(managed[0])
    for turn, action in enumerate(ACTIONS):
        state = client.post(f"/api/cases/{case}/decisions", expected_revision=turn, action=action)
    assert state["revision"] == 4 and state["status"] == "active"

    reopened = Client(data_dir)                        # a new server over the same saved file
    assert reopened.get(f"/api/cases/{case}")["case"]["blocks"] == state["blocks"]
    done = reopened.post(f"/api/cases/{case}/continue", expected_revision=4, blocks=24)
    assert done["status"] == "complete" and done["revision"] == 28 and done["stage"] == "review"
    assert not set(_keys(done)) & set(HIDDEN)
    reopened.post(f"/api/cases/{case}/decisions", status=409, expected_revision=28, action="MAINTAIN")

    checked = reopened.post(f"/api/cases/{case}/verify")["verification"]
    assert checked["state"] == "matched" and checked["decisions"] == 28, checked

    with DiabetesWorld() as env:
        env.reset(managed[0])
        for name in ACTIONS + ["MAINTAIN"] * 24:
            env.step(name)
        sdk = env.export_trajectory()
    assert [g for b in done["blocks"] for g in b["series"]] == sdk["observed_cgm_mg_dl"]
    out = reopened.http.get(f"/api/cases/{case}/trajectory")
    assert out.headers["content-disposition"].startswith('attachment; filename="diabetes-world-DW-')
    assert out.json() == sdk

    summary = reopened.http.get(f"/api/cases/{case}/summary")
    assert summary.json()["patient_id"] == managed[0] and len(summary.json()["decisions"]) == 28
    assert not set(_keys(summary.json())) & set(HIDDEN)
    assert OLD_NAME not in summary.text


def test_compare_branch_and_continue(client, managed):
    case = client.treatment(managed[1])
    client.post(f"/api/cases/{case}/continue", expected_revision=0, blocks=4)
    made = client.post(f"/api/cases/{case}/compare", prefix_len=2, horizon_blocks=2, continuation="replay_original",
                       branches=[{"kind": "action", "action": "BASAL_UP"}, {"kind": "action", "action": "MAINTAIN"}])
    assert made["proof"]["ok"], made["proof"]
    assert client.get(f"/api/comparisons/{made['id']}") == made
    assert [c["id"] for c in client.get(f"/api/cases/{case}/comparisons")["comparisons"]] == [made["id"]]
    branch = made["branches"][0]["case_id"]
    state = client.get(f"/api/cases/{branch}")["case"]
    assert state["lineage"]["parent_id"] == case and state["revision"] == 4
    assert client.post(f"/api/cases/{branch}/decisions", expected_revision=4, action="MAINTAIN")["revision"] == 5
    assert client.get(f"/api/cases/{case}")["case"]["revision"] == 4      # the original never moves
    assert {c["id"] for c in client.get("/api/cases")["cases"]} >= {case, branch}


def test_diagnosis_visit_gives_nothing_away_before_the_answer(client, diagnosis_cases):
    shapes = set()
    for patient, _ in diagnosis_cases.items():
        visit = client.open(patient)
        intake = visit["intake"]
        assert visit["stage"] == "report" and intake["revealed"] is None and intake["chart"] == []
        assert intake["management_available"] is None and intake["condition"]["note"] is None
        assert [f["key"] for f in intake["patient"]] == ["age_years", "sex", "height_m", "weight_kg", "bmi_kg_m2"]
        assert not set(_keys(visit)) & set(HIDDEN)
        shapes.add((tuple(sorted(intake)), tuple(o["key"] for o in intake["lab_options"])))
    assert len(shapes) == 1, "the pre-diagnosis report differs between cases"


def test_lab_wrong_answer_then_right_answer(client, data_dir, diagnosis_cases):
    patient = next(p for p, c in diagnosis_cases.items() if c == "type_1")
    case = client.open(patient)["id"]
    client.post(f"/api/cases/{case}/start", status=409)
    client.post(f"/api/cases/{case}/decisions", status=409, expected_revision=0, action="MAINTAIN")
    client.get(f"/api/cases/{case}/trajectory", status=409)
    lab = client.post(f"/api/cases/{case}/labs", test="hba1c_percent")["intake"]["lab_results"]
    assert lab and lab[0]["key"] == "hba1c_percent"
    wrong = client.post(f"/api/cases/{case}/diagnosis", answer="prediabetes")
    assert wrong["matched"] is False and wrong["visit"]["intake"]["attempts"] == 1
    right = client.post(f"/api/cases/{case}/diagnosis", answer="type_1")
    assert right["matched"] and right["visit"]["intake"]["management_available"] is True
    again = Client(data_dir)                           # labs and the answer are restored on a new server
    again.post(f"/api/cases/{case}/start")
    state = again.post(f"/api/cases/{case}/continue", expected_revision=0, blocks=28)
    assert state["revision"] == 28 and state["labs"] == lab
    assert again.post(f"/api/cases/{case}/verify")["verification"]["state"] == "matched"
    out = again.get(f"/api/cases/{case}/trajectory")
    assert out["diagnosis_submitted"] == "type_1" and out["labs_requested"] == ["hba1c_percent"]
    assert len(out["actions"]) == 28


def test_assessment_only_case_ends_after_the_diagnosis(client, diagnosis_cases):
    patient, truth = next((p, c) for p, c in diagnosis_cases.items() if c != "type_1")
    case = client.open(patient)["id"]
    result = client.post(f"/api/cases/{case}/diagnosis", answer=truth)
    assert result["matched"] and result["visit"]["intake"]["management_available"] is False
    assert client.post(f"/api/cases/{case}/start", status=409)["error"]["code"] == "no_management"
    assert client.get("/api/cases")["cases"][0]["assessment_only"] is True
    assert client.get(f"/api/cases/{case}/trajectory")["actions"] == []


def test_group_of_stored_patients(client, patients, managed):
    job = client.post("/api/jobs", strategies=["maintain", "random"], patients=2, filters={})
    assert job["requested"] == 2 and job["status"] == "incomplete"
    while job["status"] == "incomplete":
        job = client.post(f"/api/jobs/{job['id']}/advance")
    assert job["completed"] == 2 and [u["display_id"] for u in job["units"]] == managed[:2]
    unit = client.get(f"/api/jobs/{job['id']}/units/0")
    assert len(unit["outcomes"][0]["series"]) == 28 * 144
    assert client.get("/api/jobs")["jobs"][0]["id"] == job["id"]
    none = client.post("/api/jobs", status=409, strategies=["maintain", "random"], patients=2,
                       filters={"age_band": "0-1"})
    assert none["error"]["code"] == "no_match"


def test_errors_and_request_guards(client, managed):
    assert client.post("/api/cases", status=404, patient_id="nobody")["error"]["code"] == "unknown_patient"
    client.post("/api/cases", status=400, patient_id="../etc")
    client.post("/api/cases", status=400, patient_id=managed[0], age_min=20)
    case = client.treatment(managed[0])
    client.post(f"/api/cases/{case}/decisions", status=400, expected_revision=0, action="DOUBLE_DOSE")
    client.post(f"/api/cases/{case}/decisions", op_id="same-operation", expected_revision=0, action="BASAL_UP")
    assert client.post(f"/api/cases/{case}/decisions", op_id="same-operation", expected_revision=0,
                       action="BASAL_UP")["revision"] == 1            # a resend changes nothing
    assert client.post(f"/api/cases/{case}/decisions", status=409, op_id="same-operation", expected_revision=0,
                       action="MAINTAIN")["error"]["code"] == "op_conflict"
    stale = client.post(f"/api/cases/{case}/decisions", status=409, expected_revision=0, action="MAINTAIN")
    assert stale["error"]["code"] == "stale_revision" and stale["error"]["revision"] == 1
    client.get("/api/cases/c00000000000000000000", status=404)
    client.get("/api/nothing", status=404)
    client.get("/docs/openapi.json", status=404)
    assert client.http.post(f"/api/cases/{case}/verify", json={"op_id": "no-origin-header"}).status_code == 403
    assert client.http.post("/api/reset", json={"op_id": "other-origin", "confirm": True},
                            headers={**HEADERS, "origin": "http://elsewhere.example"}).status_code == 403
    assert client.http.get("/api/ready", headers={"host": "elsewhere.example"}).status_code == 403
    assert client.post("/api/reset", confirm=True)["removed"] > 0
    assert client.get("/api/cases")["cases"] == []


def test_host_guard():
    assert server._allowed_host("localhost", "127.0.0.1")
    assert server._allowed_host("192.168.1.5", "0.0.0.0") and not server._allowed_host("evil.example", "0.0.0.0")
    assert not server._allowed_host("192.168.1.5", "127.0.0.1")


def test_interface_is_served_and_self_contained(client):
    page = client.http.get("/")
    assert page.status_code == 200 and "Diabetes World by Axomatic AI" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert client.http.get("/case/c00000000000000000000").text == page.text
    for url in re.findall(r'(?:src|href)="([^"]+)"', page.text):
        assert url.startswith("/"), url
        assert client.http.get(url).status_code == 200, url
    files = [p for p in server.STATIC.rglob("*") if p.suffix in (".js", ".css", ".html", ".svg")]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files)
    # XML namespace names and the error-message links inside React are identifiers, never fetched
    urls = {u for u in re.findall(r"https?://[^\s\"'`)<>\\]+", text)
            if not re.match(r"https?://(www\.w3\.org/|react(js)?\.(dev|org)/)", u)}
    assert not urls, urls
    assert not re.search(OLD_NAME + r"|rel-v\d|wm[./]v\d", text, re.I)


def test_no_outbound_connection(monkeypatch, data_dir, managed):
    seen = []
    real = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            seen.append(address)
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    client = Client(data_dir)
    case = client.treatment(managed[0])
    client.post(f"/api/cases/{case}/decisions", expected_revision=0, action="MAINTAIN")
    assert seen == []


def test_data_folder_and_help(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DIABETESWORLD_DATA_DIR", str(tmp_path))
    assert default_data_dir() == tmp_path
    with pytest.raises(SystemExit) as stop:
        main(["--help"])
    assert stop.value.code == 0 and "--data-dir" in capsys.readouterr().out


def _edit_saved(data_dir, change):
    """Rewrite what one saved run remembers, as if it had been made differently."""
    db = sqlite3.connect(data_dir / "playground.sqlite3")
    for kind in ("case", "decision", "receipt"):
        for doc_id, text in db.execute("SELECT id, body FROM docs WHERE kind=?", (kind,)).fetchall():
            body = json.loads(text)
            change(kind, body)
            db.execute("UPDATE docs SET body=? WHERE kind=? AND id=?", (json.dumps(body), kind, doc_id))
    db.commit()
    db.close()


def test_a_case_saved_on_another_platform_reopens_and_says_so(client, data_dir, managed):
    case = client.treatment(managed[0])
    client.post(f"/api/cases/{case}/continue", expected_revision=0, blocks=3)
    assert client.post(f"/api/cases/{case}/verify")["verification"]["note"] == "Replayed identically"
    elsewhere = {"python": "3.11.0", "system": "Elsewhere", "machine": "other"}

    def moved(kind, body):
        if kind == "decision":
            body.update(made_on=elsewhere, digest="0" * 64)
        elif kind == "case":
            body["opening"].update(made_on=elsewhere, digest="0" * 64)
        else:
            receipt = json.loads(body["text"])
            receipt.update(platform=elsewhere, initial_state_digest="0", effective_parameter_digest="0")
            body["text"] = json.dumps(receipt)

    _edit_saved(data_dir, moved)
    again = Client(data_dir)
    assert again.post(f"/api/cases/{case}/decisions", expected_revision=3, action="BASAL_UP")["revision"] == 4
    checked = Client(data_dir).post(f"/api/cases/{case}/verify")["verification"]
    assert checked["state"] == "matched", checked
    assert checked["note"].startswith("Replayed")
    made = again.post(f"/api/cases/{case}/compare", prefix_len=1, horizon_blocks=1,
                      branches=[{"kind": "action", "action": "BASAL_UP"}, {"kind": "action", "action": "MAINTAIN"}])
    assert made["proof"]["ok"], made["proof"]
    assert len(again.get(f"/api/cases/{case}/trajectory")["actions"]) == 4


def test_on_the_same_platform_the_replay_stays_exact(client, data_dir, managed):
    case = client.treatment(managed[0])
    client.post(f"/api/cases/{case}/continue", expected_revision=0, blocks=2)
    _edit_saved(data_dir, lambda kind, body: body.update(digest="0" * 64) if kind == "decision" else None)
    again = Client(data_dir)
    assert again.post(f"/api/cases/{case}/verify")["verification"]["state"] == "mismatch"
    refused = again.post(f"/api/cases/{case}/decisions", status=500, expected_revision=2, action="MAINTAIN")
    assert refused["error"]["code"] == "restore_mismatch"


def test_no_response_carries_engine_wording(client, managed, diagnosis_cases):
    texts = []

    def ask(method, path, **body):
        if method == "get":
            r = client.http.get(path)
        else:
            r = client.http.post(path, json={"op_id": f"wording-{len(texts):08d}", **body}, headers=HEADERS)
        texts.append(r.text)
        return r

    ask("get", "/api/patients")
    assert ask("post", "/api/cases", patient_id="dw-t1d-999").status_code == 404
    assert ask("post", "/api/jobs", strategies=["maintain", "random"], patients=2,
               filters={"scenario": "not-a-condition"}).status_code == 409
    assert ask("post", "/api/jobs", strategies=["maintain", "random"], patients=99, filters={}).status_code == 400
    other = next(p for p, c in diagnosis_cases.items() if c != "type_1")
    case = ask("post", "/api/cases", patient_id=other).json()["id"]
    assert ask("post", f"/api/cases/{case}/labs", test="egfr_ml_min_1_73m2").status_code == 400
    ask("post", f"/api/cases/{case}/labs", test="hba1c_percent")
    ask("post", f"/api/cases/{case}/diagnosis", answer=diagnosis_cases[other])
    assert ask("post", f"/api/cases/{case}/start").status_code == 409
    case = client.treatment(managed[0])
    assert ask("post", f"/api/cases/{case}/continue", expected_revision=0, blocks=99).status_code == 400
    for turn in range(6):                              # past the limit of a setting
        ask("post", f"/api/cases/{case}/decisions", expected_revision=turn, action="BASAL_UP")
    assert ask("post", f"/api/cases/{case}/compare", prefix_len=20, horizon_blocks=1,
               branches=[{"kind": "action", "action": "BASAL_UP"}] * 2).status_code == 400
    ask("get", f"/api/cases/{case}")
    ask("get", f"/api/cases/{case}/summary")
    for text in texts:
        assert not [w for w in INTERNAL if w in text.lower()], text[:400]


def test_memory_mode_keeps_nothing_and_says_so(managed):
    first = Client(":memory:")
    assert first.get("/api/ready")["persistent"] is False
    case = first.treatment(managed[0])
    assert first.get("/api/cases")["cases"][0]["id"] == case
    assert Client(":memory:").get("/api/cases")["cases"] == []


def test_startup_problems_are_one_line(tmp_path, capsys):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert main(["--port", str(port), "--data-dir", str(tmp_path)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.strip() == f"Port {port} is already in use. Choose another with --port."

    blocker = tmp_path / "a-file"
    blocker.write_text("")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "playground.sqlite3").write_text("this is not a database")
    for folder in (blocker / "data", tmp_path / "bad"):
        assert main(["--port", "0", "--data-dir", str(folder)]) == 2
        out, err = capsys.readouterr()
        assert out == "" and "--data-dir" in err and "DIABETESWORLD_DATA_DIR" in err and "Traceback" not in err


@pytest.mark.parametrize("path", ["%5C%5Chost.invalid%5Cshare%5Cfile", "%2F%2Fhost.invalid%2Fshare%2Ffile", "C:%5CWindows", "..%5C..%5Cfile"])
def test_url_never_becomes_a_windows_path(client, path):
    """On Windows such a path can name a network share, and looking it up would contact that host."""
    client.get("/" + path, status=404)
