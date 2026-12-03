"""Làn nhanh: xử lý một giao dịch trong một request (bước 2–7 trên Hình 2)."""
from __future__ import annotations

import logging
import time

import psycopg
from fastapi import HTTPException
from prometheus_client import Counter, Histogram

from fraudlens.api.history import HistoryStore
from fraudlens.api.scorer_client import ScorerClient
from fraudlens.common import pii
from fraudlens.common.config import settings
from fraudlens.common.db import J, audit, tx
from fraudlens.common.features import FEATURE_SET_VERSION, compute, record_of
from fraudlens.common.registry import load_json
from fraudlens.common.routing import CASE_ROUTES, UNSCORED, route
from fraudlens.common.validation import validate

log = logging.getLogger("fraudlens.api")
LAT = Histogram("api_transaction_latency_seconds", "Độ trễ làn nhanh (nhận -> ghi xong)",
                buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5))
ROUTES = Counter("api_routes_total", "Số giao dịch theo luồng", ["route"])
STATUS = Counter("api_score_status_total", "Trạng thái chấm điểm", ["status"])
HIST_ERR = Counter("api_history_errors_total", "Lỗi đọc/ghi Redis")
VALID_ERR = Counter("api_validation_errors_total", "Lỗi kiểm tra dữ liệu theo loại", ["code"])
DUP_CONFLICT = Counter("api_duplicate_conflicts_total", "Gửi lại mã giao dịch đã có nhưng dữ liệu hỏng hoặc khác bản gốc")
# Trường so khớp khi một mã giao dịch được gửi lại (sau khi tối thiểu hóa: card_hash thay số thẻ)
DUP_FIELDS = ("event_ts", "card_hash", "amt", "merchant", "category")
# Trường nhãn không bao giờ được đi kèm giao dịch cần chấm (SRS 9.1): nguồn gửi nhãn chung payload là lỗi tích hợp có thể
# làm lộ nhãn -> từ chối cả request (HTTP 422), không ghi gì, thay vì lặng lẽ bỏ trường đó đi. Nhãn đi qua /v1/labels.
FORBIDDEN_FIELDS = frozenset({"is_fraud"})
LABEL_REJECTED = Counter("api_label_in_payload_total", "Request bị từ chối vì payload giao dịch chứa trường nhãn")
DATA_VERSION_MAX = 64
LOCK_WAIT = Histogram("api_card_lock_wait_seconds", "Thời gian chờ khóa theo thẻ",
                      buckets=(0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5))


class FastLane:
    def __init__(self, routing_config: dict | None):
        self.rc = routing_config
        self.hist = HistoryStore()
        self.scorer = ScorerClient()
        self.key = settings.require_hmac()
        # category lúc huấn luyện: category lạ -> UNKNOWN:category -> UNSCORED (không lặng lẽ thành NaN)
        self.categories = set(load_json(routing_config["model_version"], "manifest.json")["categories"]) if routing_config else None
        self.stream_ts: int | None = None  # thời điểm hiện tại của luồng = event_ts lớn nhất đã nhận (đặt lúc khởi động)

    # ---- tra cứu kết quả cũ (gửi trùng mã giao dịch -> trả lại kết quả đã lưu, không tạo hồ sơ mới)
    @staticmethod
    def _existing(conn, trans_num: str) -> dict | None:
        r = conn.execute(
            "SELECT t.trans_num, t.status AS txn_status, s.status, s.score, s.model_version, d.route, d.config_version, c.id AS case_id, "
            "t.event_ts, t.card_hash, t.amt, t.merchant, t.category "
            "FROM transactions t LEFT JOIN scores s ON s.txn_id = t.id LEFT JOIN routing_decisions d ON d.txn_id = t.id "
            "LEFT JOIN cases c ON c.txn_id = t.id WHERE t.trans_num = %s", (trans_num,)).fetchone()
        return dict(r) if r else None

    def _duplicate(self, raw: dict, old: dict) -> dict:
        """Mã giao dịch đã có. Gửi lại NGUYÊN VẸN -> trả kết quả đã lưu (idempotent).
        Gửi lại mà payload hỏng hoặc khác bản gốc -> KHÔNG trả kết quả cũ (có thể là LOW): trả UNSCORED kèm lý do,
        ghi audit DUPLICATE_CONFLICT; bản gốc và quyết định của nó giữ nguyên, không tạo hồ sơ mới (T-FAIL-01)."""
        stored = {k: old.pop(k, None) for k in DUP_FIELDS}  # không trả card_hash ra ngoài
        old["duplicate"] = True
        if old["txn_status"] != "VALID":  # bản gốc lỗi (đã UNSCORED) hoặc lịch sử SEED: không có kết quả LOW để lộ ra
            return old
        # gửi lại thì không xét độ tươi theo đồng hồ luồng: giao dịch cũ gửi lại vẫn là giao dịch cũ
        errors = validate(raw, self.categories)
        if not errors:
            m = pii.minimize(raw, self.key)
            errors = [f"CONFLICT:{k}" for k in DUP_FIELDS if not _same(m[k], stored[k])]
        if not errors:
            return old
        for e in errors:
            VALID_ERR.labels(e).inc()
        DUP_CONFLICT.inc()
        original = {k: old.get(k) for k in ("txn_status", "status", "route", "score", "model_version", "config_version", "case_id")}
        with tx() as conn:
            audit(conn, "transaction", old["trans_num"], "DUPLICATE_CONFLICT", "system:api",
                  {"errors": errors, "original_route": original["route"], "case_id": original["case_id"]})
        return {"trans_num": old["trans_num"], "status": "DUPLICATE_CONFLICT", "route": UNSCORED, "score": None,
                "errors": errors, "duplicate": True, "case_id": None, "original": original}

    def process(self, raw: dict, data_version: str | None = None) -> dict:
        t0 = time.perf_counter()
        bad = sorted(FORBIDDEN_FIELDS & set(raw)) if isinstance(raw, dict) else []
        if bad:
            LABEL_REJECTED.inc()
            raise HTTPException(422, {"error": "FORBIDDEN_FIELD", "fields": bad,
                                      "message": "payload giao dịch không được chứa nhãn; gửi nhãn qua /v1/labels"})
        dv = clean_data_version(data_version)
        tn = raw.get("trans_num") if isinstance(raw, dict) else None
        tn = tn.strip() if isinstance(tn, str) and 0 < len(tn.strip()) <= 64 else None
        if tn:
            with tx() as conn:
                old = self._existing(conn, tn)
            if old:
                return self._duplicate(raw, old)

        errors = validate(raw, self.categories, self.stream_ts, settings.max_future_s, settings.max_late_s)
        for e in errors:
            VALID_ERR.labels(e).inc()
        m, feats, sc = None, None, {"status": "INVALID", "error": ",".join(errors)}
        lock = None
        if not errors:
            m = pii.minimize(raw, self.key)
            try:
                # khóa theo thẻ giữ tới khi cập nhật lịch sử xong (bước 7) -> cùng thẻ xử lý tuần tự như offline
                tl = time.perf_counter()
                lock = self.hist.lock(m["card_hash"])
                if not lock.acquire():
                    lock = None
                    raise TimeoutError("CARD_LOCK_TIMEOUT")
                LOCK_WAIT.observe(time.perf_counter() - tl)
                history = self.hist.get(m["card_hash"], m["event_ts"])
                feats = compute(m, history)
            except Exception as e:  # noqa: BLE001 – Redis lỗi / chờ khóa quá lâu: không đoán, đưa cho người xem
                HIST_ERR.inc()
                sc = {"status": "HISTORY_UNAVAILABLE", "error": str(e) if isinstance(e, TimeoutError) else type(e).__name__}
            if feats is not None:
                if self.rc is None:
                    sc = {"status": "SCORING_FAILED", "error": "NO_APPROVED_ROUTING_CONFIG"}
                else:
                    sc = self.scorer.score(feats, self.rc["model_version"])
        try:
            return self._finish(raw, tn, errors, m, feats, sc, t0, dv)
        finally:
            if lock is not None:
                try:
                    lock.release()
                except Exception:  # noqa: BLE001 – khóa đã hết hạn: TTL đã nhả, không cần làm gì
                    pass

    def _finish(self, raw, tn, errors, m, feats, sc, t0, dv: str) -> dict:
        t_med = self.rc["t_medium"] if self.rc else 1.0
        t_high = self.rc["t_high"] if self.rc else 1.0
        rt = route(sc["status"], sc.get("score"), t_med, t_high)
        # độ trễ validation -> ML scoring -> routing (mục 4.2, không gồm LLM); lưu để dashboard tính p95
        lat_ms = round((time.perf_counter() - t0) * 1000, 2)

        try:
            with tx() as conn:
                txn_id = self._write(conn, raw, tn, errors, m, feats, sc, rt, t_med, t_high, lat_ms, dv)
                case_id = None
                if rt in CASE_ROUTES:
                    case_id = conn.execute(
                        "INSERT INTO cases (txn_id, route) VALUES (%s,%s) RETURNING id", (txn_id, rt)).fetchone()["id"]
                    conn.execute("INSERT INTO brief_jobs (case_id) VALUES (%s)", (case_id,))
                audit(conn, "transaction", str(tn or txn_id), "ROUTED", "system:api", {
                    "txn_id": txn_id, "score_status": sc["status"], "score": sc.get("score"), "route": rt,
                    "model_version": sc.get("model_version"), "config_version": self.rc and self.rc["config_version"],
                    "case_id": case_id, "errors": errors})
        except psycopg.errors.UniqueViolation:
            with tx() as conn:  # hai request trùng mã đến cùng lúc
                old = self._existing(conn, tn)
            if old:
                return self._duplicate(raw, old)
            raise HTTPException(503, "xung đột ghi, hãy gửi lại")
        except Exception as e:  # noqa: BLE001 – chưa ghi được thì không trả kết quả
            log.exception("ghi PostgreSQL thất bại")
            raise HTTPException(503, f"chưa ghi được kết quả ({type(e).__name__}), hãy gửi lại") from e

        # bước 7: chỉ cập nhật bản sao lịch sử SAU khi đã ghi xong nguồn sự thật
        if m is not None:
            self.stream_ts = max(self.stream_ts or 0, m["event_ts"])
            try:
                self.hist.add(record_of(m), m["card_hash"])
            except Exception:  # noqa: BLE001 – Redis dựng lại được từ PostgreSQL
                HIST_ERR.inc()
        ROUTES.labels(rt).inc()
        STATUS.labels(sc["status"]).inc()
        LAT.observe(time.perf_counter() - t0)
        return {"trans_num": tn, "status": sc["status"], "route": rt, "score": sc.get("score"),
                "model_version": sc.get("model_version"), "config_version": self.rc and self.rc["config_version"],
                "case_id": case_id, "duplicate": False, "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "routing_latency_ms": lat_ms}

    def _write(self, conn, raw, tn, errors, m, feats, sc, rt, t_med, t_high, lat_ms=None, dv=None) -> int:
        if m is None:  # payload lỗi: không lưu dữ liệu thô (có thể chứa thông tin cá nhân), chỉ lưu mã lỗi
            txn_id = conn.execute(
                "INSERT INTO transactions (trans_num, status, validation_errors, data_version) VALUES (%s,'INVALID',%s,%s) "
                "RETURNING id",
                (tn, J({"errors": errors, "fields": sorted(map(str, raw.keys())) if isinstance(raw, dict) else []}),
                 dv)).fetchone()["id"]
        else:
            txn_id = conn.execute(
                "INSERT INTO transactions (trans_num, event_ts, card_hash, card_last4, merchant, category, amt, city_pop, "
                "state, age, distance_km, status, data_version) VALUES (%(trans_num)s,%(event_ts)s,%(card_hash)s,"
                "%(card_last4)s,%(merchant)s,%(category)s,%(amt)s,%(city_pop)s,%(state)s,%(age)s,%(distance_km)s,'VALID',"
                "%(data_version)s) RETURNING id",
                {**m, "data_version": dv}).fetchone()["id"]
        conn.execute(
            "INSERT INTO scores (txn_id, status, score_raw, score, model_version, feature_set_version, features, error, "
            "latency_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (txn_id, sc["status"], sc.get("score_raw"), sc.get("score"), sc.get("model_version"),
             FEATURE_SET_VERSION if feats else None, J(feats) if feats else None, sc.get("error"), lat_ms))
        conn.execute(
            "INSERT INTO routing_decisions (txn_id, route, config_version, t_medium, t_high) VALUES (%s,%s,%s,%s,%s)",
            (txn_id, rt, self.rc["config_version"] if self.rc else None, t_med, t_high))
        return txn_id


def clean_data_version(v: str | None) -> str:
    """Header X-Data-Version của nguồn (FR-08); thiếu hoặc không hợp lệ -> DATA_VERSION trong cấu hình."""
    v = (v or "").strip()
    if not v or len(v) > DATA_VERSION_MAX or not v.isprintable():
        return settings.data_version
    return v


def _same(a, b) -> bool:
    """So một trường của payload gửi lại với bản đã lưu (amt lưu NUMERIC(14,2))."""
    if a is None or b is None:
        return a is b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            return abs(float(a) - float(b)) < 0.006
        except (TypeError, ValueError):
            return False
    return str(a) == str(b)
