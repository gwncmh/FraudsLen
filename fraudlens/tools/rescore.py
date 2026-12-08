"""Chấm lại các giao dịch HỢP LỆ từng bị UNSCORED vì lỗi dịch vụ (Scorer chậm/tắt, Redis lỗi).

  python -m fraudlens.tools.admin rescore-unscored --by <tên Risk Lead> --dry-run   # chấm thử, không ghi gì
  python -m fraudlens.tools.admin rescore-unscored --by <tên Risk Lead>

Trên web: nút "Chấm lại hồ sơ bị lỡ" ở trang Xử lý thủ công (Risk Lead).

- Feature tính lại từ PostgreSQL đúng tại thời điểm giao dịch (cùng hàm compute() với làn nhanh), model và ngưỡng ACTIVE.
- MEDIUM/HIGH: hồ sơ vẫn mở, đổi luồng và xếp hàng soạn brief mới.
- LOW: hồ sơ chỉ tồn tại vì lỗi dịch vụ nên đóng thành CLOSED_RESCORED, đứng tên Risk Lead chạy lệnh (T-HUM-01). Trạng thái
  này không phải kết luận gian lận/hợp lệ.
- Bỏ qua payload lỗi (INVALID) và hồ sơ đã có người xử lý. Quyết định cũ còn nguyên trong audit (ROUTED và RESCORED).
- Mỗi giao dịch là một transaction riêng: dừng giữa chừng thì chạy lại, phần đã xong không làm lại.
"""
from __future__ import annotations

from collections import Counter

import httpx

from fraudlens.common.config import settings
from fraudlens.common.db import J, audit, tx
from fraudlens.common.features import FEATURE_SET_VERSION, WINDOW_S, compute
from fraudlens.common.registry import load_active_routing
from fraudlens.common.routing import LOW, UNSCORED, route

NOTE = "Chấm lại sau lỗi dịch vụ: điểm dưới ngưỡng MEDIUM"
WHERE = ("t.status = 'VALID' AND s.status IN ('SCORING_FAILED','HISTORY_UNAVAILABLE') AND c.status = 'OPEN' "
         "AND NOT EXISTS (SELECT 1 FROM case_actions x WHERE x.case_id = c.id AND x.action <> 'VIEW')")
FROM = "FROM cases c JOIN transactions t ON t.id = c.txn_id JOIN scores s ON s.txn_id = t.id"


def _score(http: httpx.Client, features: dict, model_version: str) -> dict:
    """Lỗi Scorer thì dừng cả lệnh: không có điểm thì không đổi gì."""
    r = http.post(f"{settings.scorer_url.rstrip('/')}/score", json={"features": features})
    r.raise_for_status()
    d = r.json()
    if d["model_version"] != model_version:
        raise RuntimeError(f"Scorer đang chạy model {d['model_version']}, khác model ACTIVE {model_version}")
    return d


def rescore_one(conn, http: httpx.Client, rc: dict, case_id: int, user: dict, dry_run: bool) -> str | None:
    """Trả về luồng mới; None nếu hồ sơ không còn đủ điều kiện (vừa có người xử lý) hoặc điểm không dùng được."""
    t = conn.execute(f"SELECT t.*, s.status AS score_status, s.error AS score_error {FROM} WHERE c.id = %s AND {WHERE} "
                     "FOR UPDATE OF c", (case_id,)).fetchone()
    if not t:
        return None
    hist = conn.execute("SELECT event_ts, trans_num, amt, category, merchant FROM transactions WHERE card_hash = %s "
                        "AND status IN ('VALID','SEED') AND event_ts BETWEEN %s AND %s ORDER BY event_ts, trans_num",
                        (t["card_hash"], t["event_ts"] - WINDOW_S, t["event_ts"])).fetchall()
    feats = compute(t, [(h["event_ts"], h["trans_num"], h["amt"], h["category"], h["merchant"]) for h in hist])
    sc = _score(http, feats, rc["model_version"])
    rt = route("SCORED", sc["score"], rc["t_medium"], rc["t_high"])
    if rt == UNSCORED:
        return None
    if dry_run:
        return rt

    # latency_ms giữ nguyên: đó là độ trễ thật của làn nhanh lúc nhận giao dịch
    conn.execute("UPDATE scores SET status = 'SCORED', score_raw = %s, score = %s, model_version = %s, "
                 "feature_set_version = %s, features = %s, error = NULL WHERE txn_id = %s",
                 (sc["score_raw"], sc["score"], rc["model_version"], FEATURE_SET_VERSION, J(feats), t["id"]))
    conn.execute("UPDATE routing_decisions SET route = %s, config_version = %s, t_medium = %s, t_high = %s WHERE txn_id = %s",
                 (rt, rc["config_version"], rc["t_medium"], rc["t_high"], t["id"]))
    conn.execute("UPDATE cases SET route = %s, status = %s, updated_at = now() WHERE id = %s",
                 (rt, "CLOSED_RESCORED" if rt == LOW else "OPEN", case_id))
    # job đang chờ là của hồ sơ UNSCORED cũ: không cần soạn nữa
    conn.execute("UPDATE brief_jobs SET status = 'DONE', last_error = 'RESCORED' WHERE case_id = %s AND status = 'PENDING'",
                 (case_id,))
    actor = f"user:{user['username']}"
    audit(conn, "transaction", t["trans_num"], "RESCORED", actor, {
        "txn_id": t["id"], "case_id": case_id, "route": rt, "score": sc["score"], "model_version": rc["model_version"],
        "config_version": rc["config_version"],
        "before": {"route": UNSCORED, "score_status": t["score_status"], "error": t["score_error"]}})
    if rt == LOW:
        conn.execute("INSERT INTO case_actions (case_id, actor, role, action, note) VALUES (%s,%s,%s,'CLOSE_RESCORED',%s)",
                     (case_id, user["username"], user["role"], NOTE))
        audit(conn, "case", str(case_id), "CLOSE_RESCORED", actor, {"role": user["role"], "note": NOTE, "bulk": True})
    else:
        conn.execute("INSERT INTO brief_jobs (case_id) VALUES (%s)", (case_id,))
    return rt


def pending_count(conn) -> int:
    return conn.execute(f"SELECT count(*) AS n {FROM} WHERE {WHERE}").fetchone()["n"]


def rescore_unscored(by: str, dry_run: bool = False, progress=None, should_stop=None) -> dict:
    rc = load_active_routing()
    with tx() as conn:
        user = conn.execute("SELECT username, role FROM app_users WHERE username = %s AND active", (by,)).fetchone()
        if not user or user["role"] != "risk_lead":
            raise SystemExit(f"'{by}' không phải tài khoản Risk Lead đang hoạt động (xem: admin list-users)")
        ids = [r["id"] for r in conn.execute(f"SELECT c.id {FROM} WHERE {WHERE} ORDER BY c.id").fetchall()]
    print(f"{len(ids):,} hồ sơ cần chấm lại" + (" (chấm thử, không ghi gì)" if dry_run else ""))
    routes: Counter = Counter()
    with httpx.Client(timeout=10.0) as http:
        for i, cid in enumerate(ids, 1):
            if should_stop and should_stop():
                break
            try:
                with tx() as conn:
                    routes[rescore_one(conn, http, rc, cid, user, dry_run) or "SKIPPED"] += 1
            except httpx.HTTPError as e:
                raise SystemExit(f"Scorer lỗi ({type(e).__name__}) ở hồ sơ {cid}, đã xong {i - 1:,}/{len(ids):,}. "
                                 "Kiểm tra `docker compose ps scorer` rồi chạy lại lệnh này") from None
            if progress:
                progress({"done": i, "total": len(ids), "routes": dict(routes)})
            if i % 200 == 0:
                print(f"  {i:,}/{len(ids):,}  {dict(routes)}", flush=True)
    return {"total": len(ids), "dry_run": dry_run, "routes": dict(routes)}
