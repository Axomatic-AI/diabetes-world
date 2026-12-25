"""Checks on the built image. Needs Docker and the image (DW_IMAGE, default diabetesworld:0.1.0rc3):

    docker compose build && python -m pytest tests/packaging -q
"""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

IMAGE = os.environ.get("DW_IMAGE", "diabetesworld:0.1.0rc3")
MAX_FILESYSTEM_MB = 350          # python:3.11-slim is about 130 MB; numpy, FastAPI and the package sit on top
TREE = Path(__file__).resolve().parents[2]
FORBIDDEN_DISTS = {"lightgbm", "scikit-learn", "scipy", "pandas", "joblib", "pyarrow", "diabetesgym"}
FORBIDDEN_TEXT = {
    "developer_path": r"[A-Za-z]:[\\/]{1,2}(Users|intern|dw-)|/home/[a-z_]|/Users/[A-Za-z]",
    "private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "access_token": r"AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|sk-[A-Za-z0-9_-]{32,}|AIza[0-9A-Za-z_-]{35}",
}
FORBIDDEN_NAME = (r"(^\.env|credential|password|id_rsa|service[-_]?account|\.(pem|key|p12|pfx|parquet|sqlite3?|"
                  r"joblib|pkl|pickle|log)$)")


def docker(*args, check=True, timeout=300):
    r = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    if check:
        assert r.returncode == 0, f"docker {' '.join(args[:3])} -> {r.returncode}\n{r.stdout}\n{r.stderr}"
    return r


@pytest.fixture(scope="module", autouse=True)
def image():
    if not shutil.which("docker") or docker("image", "inspect", IMAGE, check=False).returncode:
        pytest.skip(f"docker or image {IMAGE} not available")


def offline(*cmd):
    return docker("run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", IMAGE, *cmd).stdout


def test_selfcheck_without_network():
    out = offline("diabetesworld", "selfcheck")
    assert len(re.findall(r"^PASS dw-", out, re.M)) == 50 and not re.search(r"^FAIL", out, re.M), out[-2000:]


def test_not_root_and_read_only_root():
    assert offline("id", "-u").strip() == "10001"
    assert offline("python", "-c", "import os\ntry: open('/opt-probe','w')\nexcept OSError: print('refused')").strip() == "refused"


def test_any_user_id_without_tmpfs_or_volume():
    """The simulator needs no particular user, tmpfs or mount; the playground needs only a writable data folder."""
    run = ("run", "--rm", "--network", "none", "--read-only", "--user", "54321:54321", "--cap-drop", "ALL")
    episode = ("from diabetesworld import DiabetesWorld\ne = DiabetesWorld(); e.reset('dw-t1d-001')\n"
               "while e.available_actions(): e.step('MAINTAIN')\nprint('turn', e.status.turn)")
    assert docker(*run, IMAGE, "python", "-c", episode).stdout.strip() == "turn 28"
    saved = ("import sqlite3, os\nc = sqlite3.connect('/data/probe.sqlite'); c.execute('create table t(x)'); c.commit()\n"
             "print(os.getuid(), os.path.exists('/data/probe.sqlite'))")
    assert docker(*run, "--tmpfs", "/data:mode=1777", IMAGE, "python", "-c", saved).stdout.strip() == "54321 True"
    name = "dwtest-anyuid"
    docker("rm", "-f", name, check=False); docker("volume", "rm", name, check=False)
    try:
        docker("run", "-d", "--name", name, "--network", "none", "--read-only", "--user", "54321:54321",
               "-v", f"{name}:/data", IMAGE)
        probe = "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4).status)"
        for _ in range(30):
            if docker("exec", name, "python", "-c", probe, check=False).stdout.strip() == "200":
                break
            time.sleep(1)
        else:
            pytest.fail(docker("logs", name, check=False).stdout[-1500:])
    finally:
        docker("rm", "-f", name, check=False); docker("volume", "rm", name, check=False)


# Runs inside the container (stdlib only), against the playground on its loopback address.
EPISODE = r"""
import json, sys, time, urllib.request
B = "http://127.0.0.1:8000"
def call(path, body=None):
    head = {"origin": B, "x-requested-with": "diabetesworld-playground", "content-type": "application/json"}
    req = urllib.request.Request(B + path, None if body is None else json.dumps(body).encode(), head if body is not None else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode(), r.headers["content-type"]
def api(path, body=None):
    return json.loads(call(path, body)[0])
if sys.argv[1] == "play":
    page, kind = call("/")
    assert "text/html" in kind and "<script" in page
    case = api("/api/cases", {"op_id": "pkg-create-1", "patient_id": "dw-t1d-001"})["id"]
    api(f"/api/cases/{case}/start", {"op_id": "pkg-start-1"})
    ms = []
    for i in range(28):
        t = time.perf_counter()
        state = api(f"/api/cases/{case}/decisions", {"op_id": f"pkg-step-{i:03d}", "expected_revision": i,
                    "action": ("MAINTAIN", "BASAL_UP", "MAINTAIN", "BASAL_DOWN")[i % 4]})
        ms.append((time.perf_counter() - t) * 1000)
    print(json.dumps({"case": case, "revision": state["revision"], "status": state["status"], "ms": ms}))
else:
    v = api(f"/api/cases/{sys.argv[2]}")["case"]
    print(json.dumps({"revision": v["revision"], "status": v["status"]}))
"""


def wait_healthy(cid):
    deadline = time.time() + 120
    while (state := docker("inspect", "-f", "{{.State.Health.Status}}", cid).stdout.strip()) != "healthy":
        assert time.time() < deadline, f"health is {state}\n{docker('logs', cid, check=False).stderr}"
        time.sleep(1)


def test_full_episode_offline_and_saved_case_survives_restart():
    volume = "dw-packaging-test-data"
    docker("volume", "rm", "-f", volume)
    run = ("run", "-d", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges:true", "-v", f"{volume}:/data", IMAGE)
    cid = docker(*run).stdout.strip()
    try:
        wait_healthy(cid)
        played = json.loads(docker("exec", cid, "python", "-c", EPISODE, "play").stdout)
        assert (played["revision"], played["status"]) == (28, "complete")
        docker("rm", "-f", cid)                  # a new container on the same volume, not only a restart
        cid = docker(*run).stdout.strip()
        wait_healthy(cid)
        again = json.loads(docker("exec", cid, "python", "-c", EPISODE, "read", played["case"]).stdout)
        assert again == {"revision": 28, "status": "complete"}
    finally:
        docker("rm", "-f", "-v", cid, check=False)
        docker("volume", "rm", "-f", volume, check=False)


def test_no_generator_or_training_packages():
    names = {p["name"].lower() for p in json.loads(offline("pip", "list", "--format", "json"))}
    assert "diabetesworld" in names
    assert not names & FORBIDDEN_DISTS


SCAN = r"""
import json, pathlib, re, sys, diabetesworld
rules, name = json.loads(sys.argv[1]), re.compile(sys.argv[2], re.I)
root, bad, n = pathlib.Path(diabetesworld.__file__).parent, [], 0
for p in root.rglob("*"):
    if not p.is_file() or "__pycache__" in p.parts:
        continue
    n += 1
    rel = p.relative_to(root).as_posix()
    if name.search(p.name) or ("generator" in p.parts and p.suffix == ".py"):
        bad.append([rel, "name"])
    text = p.read_bytes().decode("latin-1")
    bad += [[rel, k] for k, v in rules.items() if re.search(v, text)]
print(json.dumps({"files": n, "bad": bad}))
"""


def test_installed_package_is_clean():
    out = json.loads(offline("python", "-c", SCAN, json.dumps(FORBIDDEN_TEXT), FORBIDDEN_NAME))
    assert out["files"] > 20
    assert out["bad"] == []


def test_installed_package_has_no_build_leftovers():
    probe = ("import diabetesworld, json, pathlib\nr = pathlib.Path(diabetesworld.__file__).parent\n"
             "print(json.dumps([str(p) for p in [*r.rglob('*.pyc'), *r.parent.glob('diabetesworld-*/direct_url.json')]]))")
    assert json.loads(offline("python", "-c", probe)) == []


def test_distribution_tree_is_clean():
    skip = {"node_modules", "__pycache__", ".pytest_cache", "dist", "build", "tests"}
    bad = []
    for p in TREE.rglob("*"):
        rel = p.relative_to(TREE)
        if not p.is_file() or skip & set(rel.parts):
            continue
        if re.search(FORBIDDEN_NAME, p.name, re.I):
            bad.append((rel.as_posix(), "name"))
        text = p.read_bytes().decode("latin-1")
        bad += [(rel.as_posix(), k) for k, v in FORBIDDEN_TEXT.items() if re.search(v, text)]
    assert bad == []


SIZE = ("import os\nt=0\nfor r,d,f in os.walk('/'):\n"
        " d[:]=[x for x in d if os.path.join(r,x) not in ('/proc','/sys','/dev')]\n"
        " t+=sum(os.lstat(os.path.join(r,x)).st_size for x in f)\nprint(t)")


def test_image_size():
    assert int(offline("python", "-c", SIZE)) / 1e6 < MAX_FILESYSTEM_MB


def test_container_becomes_healthy_and_serves():
    cid = docker("run", "-d", "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges:true", "-p", "127.0.0.1::8000", IMAGE).stdout.strip()
    try:
        wait_healthy(cid)
        base = "http://" + docker("port", cid, "8000").stdout.split()[0]
        with urllib.request.urlopen(base + "/api/ready", timeout=10) as r:
            assert json.load(r)["state"] == "ready"
        with urllib.request.urlopen(base + "/", timeout=10) as r:
            assert r.status == 200 and "text/html" in r.headers["content-type"]
    finally:
        docker("rm", "-f", "-v", cid)
