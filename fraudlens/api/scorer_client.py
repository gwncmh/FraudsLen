"""Gọi Scorer với timeout, hạn chót cứng và ngắt mạch. Mọi lỗi trả về trạng thái SCORING_FAILED (không bao giờ đoán điểm)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

import httpx

from fraudlens.common.breaker import CircuitBreaker
from fraudlens.common.config import settings

# Số lần gọi Scorer chạy đồng thời tối đa. Lần gọi quá hạn chót vẫn chạy nốt trong luồng của pool (vd. đang treo ở DNS)
# nhưng request của API đã trả về; ngắt mạch mở sau vài lần lỗi nên số luồng treo có giới hạn.
POOL_SIZE = 16


class ScorerClient:
    def __init__(self, base_url: str | None = None):
        self.base = (base_url or settings.scorer_url).rstrip("/")
        self.http = httpx.Client(timeout=httpx.Timeout(settings.scorer_timeout_s, connect=settings.scorer_timeout_s),
                                 limits=httpx.Limits(max_connections=POOL_SIZE))
        self.breaker = CircuitBreaker(settings.breaker_fail_threshold, settings.breaker_open_s)
        self.deadline_s = settings.scorer_deadline_s
        self.pool = ThreadPoolExecutor(POOL_SIZE, thread_name_prefix="scorer-call")

    def _post(self, features: dict) -> dict:
        r = self.http.post(f"{self.base}/score", json={"features": features})
        r.raise_for_status()
        return r.json()

    def score(self, features: dict, expected_model: str | None) -> dict:
        if not self.breaker.allow():
            return {"status": "SCORING_FAILED", "error": "CIRCUIT_OPEN"}
        fut = self.pool.submit(self._post, features)
        try:
            # timeout của httpx không gồm phân giải DNS -> chặn cả lần gọi bằng hạn chót cứng
            d = fut.result(timeout=self.deadline_s)
        except FutureTimeout:
            fut.cancel()  # chưa chạy (pool đầy) thì bỏ luôn; đang chạy thì để nó tự kết thúc
            self.breaker.failure()
            return {"status": "SCORING_FAILED", "error": "DEADLINE_EXCEEDED"}
        except Exception as e:  # noqa: BLE001 – timeout, kết nối, HTTP 5xx...
            self.breaker.failure()
            return {"status": "SCORING_FAILED", "error": type(e).__name__}
        if expected_model and d.get("model_version") != expected_model:
            # model đang chạy không khớp ngưỡng đã duyệt -> không dùng điểm này
            self.breaker.failure()
            return {"status": "SCORING_FAILED", "error": f"MODEL_MISMATCH:{d.get('model_version')}"}
        try:
            out = {"status": "SCORED", "score": d["score"], "score_raw": d["score_raw"], "model_version": d["model_version"]}
        except (KeyError, TypeError) as e:
            self.breaker.failure()
            return {"status": "SCORING_FAILED", "error": type(e).__name__}
        self.breaker.success()
        return out
