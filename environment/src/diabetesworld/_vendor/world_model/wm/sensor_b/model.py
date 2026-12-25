from __future__ import annotations
import hashlib, json, math, os
from dataclasses import dataclass

ARTIFACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts", "sensor_b_v1.json")
AGE_EDGES_H = (0.0, 2.0, 6.0, 24.0, 72.0, 1e18)
TICK_MIN = 5


def digest_of(doc: dict) -> str:
    d = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_artifact(path: str = ARTIFACT, verify: bool = True) -> dict:
    doc = json.load(open(path, encoding="utf8"))
    if verify and digest_of(doc) != doc["digest"]:
        raise ValueError("sensor_b artifact digest mismatch")
    return doc


@dataclass(frozen=True)
class EmpiricalSensorParams:
    profile: str
    p_gap_start: float
    gap_len_q: tuple
    break_ticks: int
    tod_mult: tuple
    age_gap_mult: tuple
    age_noise_mult: tuple
    white_a: float
    white_b: float
    ar_rho: float
    ar_sd_frac: float
    session_bias_sd_frac: float
    bias_a: float
    bias_b: float
    min_mgdl: float
    max_mgdl: float
    start_age_h: float
    start_hour: float
    version: str
    artifact_digest: str

    @classmethod
    def from_artifact(cls, name: str = None, doc: dict = None, **over) -> "EmpiricalSensorParams":
        doc = doc or load_artifact()
        name = name or doc["default_profile"]
        p = dict(doc["profiles"][name])
        p.update(over)
        return cls(profile=name, p_gap_start=p["p_gap_start"], gap_len_q=tuple(p["gap_len_q_ticks"]), break_ticks=p["break_ticks"],
                   tod_mult=tuple(p["tod_mult"]), age_gap_mult=tuple(p["age_gap_mult"]), age_noise_mult=tuple(p["age_noise_mult"]),
                   white_a=p["white_sd_a"], white_b=p["white_sd_b"], ar_rho=p["ar_rho"], ar_sd_frac=p["ar_sd_frac"],
                   session_bias_sd_frac=p["session_bias_sd_frac"], bias_a=p["bias_a"], bias_b=p["bias_b"],
                   min_mgdl=p["min_mgdl"], max_mgdl=p["max_mgdl"], start_age_h=p["start_age_h"], start_hour=p.get("start_hour", 0.0),
                   version=doc["version"], artifact_digest=doc["digest"])

    def to_dict(self) -> dict:
        from dataclasses import asdict
        return asdict(self)


def _age_bin(age_h: float) -> int:
    for i in range(len(AGE_EDGES_H) - 1):
        if age_h < AGE_EDGES_H[i + 1]:
            return i
    return len(AGE_EDGES_H) - 2


class EmpiricalCGMSensor:
    def __init__(self, params: EmpiricalSensorParams):
        self.p = params
        self.ar = 0.0; self.bias = 0.0; self.gap_left = 0; self.cur_gap = 0
        self.tick = 0; self.age_ticks = 0

    def start_session(self, z_bias: float, z_ar0: float) -> None:
        p = self.p
        self.bias = p.session_bias_sd_frac * z_bias
        self.ar = p.ar_sd_frac * z_ar0
        self.gap_left = 0; self.cur_gap = 0
        self.tick = int(round(p.start_hour * 60 / TICK_MIN)); self.age_ticks = int(round(p.start_age_h * 60 / TICK_MIN))

    def _gap_len(self, u: float) -> int:
        q = self.p.gap_len_q; x = min(max(u, 0.0), 1.0) * (len(q) - 1); i = int(x)
        return max(1, int(round(q[i] if i >= len(q) - 1 else q[i] + (x - i) * (q[i + 1] - q[i]))))

    def sample(self, ig: float, z_ar: float, z_white: float, u_start: float, u_len: float):
        p = self.p
        self.ar = p.ar_rho * self.ar + p.ar_sd_frac * math.sqrt(1.0 - p.ar_rho ** 2) * z_ar
        hour = (self.tick * TICK_MIN // 60) % 24
        self.tick += 1
        if self.gap_left > 0:
            self.gap_left -= 1
            if self.gap_left == 0 and self.cur_gap >= p.break_ticks:
                self.age_ticks = 0
            return None
        ab = _age_bin(self.age_ticks * TICK_MIN / 60.0)
        haz = min(1.0, p.p_gap_start * p.tod_mult[hour] * p.age_gap_mult[ab])
        if u_start < haz:
            self.cur_gap = self._gap_len(u_len)
            self.gap_left = self.cur_gap - 1
            if self.gap_left == 0 and self.cur_gap >= p.break_ticks:
                self.age_ticks = 0
            return None
        self.age_ticks += 1
        sd = max(0.0, (p.white_a + p.white_b * ig) * p.age_noise_mult[ab])
        v = ig * (1.0 + self.bias + self.ar) + p.bias_a + p.bias_b * ig + sd * z_white
        return float(min(p.max_mgdl, max(p.min_mgdl, round(v))))

    def get_state(self) -> dict:
        return {"ar": self.ar, "bias": self.bias, "gap_left": self.gap_left, "cur_gap": self.cur_gap,
                "tick": self.tick, "age_ticks": self.age_ticks}

    def set_state(self, d: dict) -> None:
        self.ar, self.bias, self.gap_left = float(d["ar"]), float(d["bias"]), int(d["gap_left"])
        self.cur_gap, self.tick, self.age_ticks = int(d["cur_gap"]), int(d["tick"]), int(d["age_ticks"])


def to_bootstrap_params(params: EmpiricalSensorParams) -> dict:
    q = params.gap_len_q; mean_len = sum(q) / len(q)
    return {"ar_rho": params.ar_rho, "ar_sd_frac": params.ar_sd_frac, "white_sd_mgdl": params.white_a + params.white_b * 140.0,
            "session_bias_sd_frac": params.session_bias_sd_frac, "p_gap_start": params.p_gap_start, "gap_mean_len": mean_len,
            "min_mgdl": params.min_mgdl, "max_mgdl": params.max_mgdl, "version": params.version + "+bootstrap_projection"}
