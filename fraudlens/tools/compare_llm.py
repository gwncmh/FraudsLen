"""So sánh hai LLM soạn Case Brief trong điều kiện có kiểm soát: CÙNG hồ sơ, CÙNG prompt (PROMPT_VERSION hiện tại),
CÙNG đoạn playbook truy xuất, CÙNG guardrail – chỉ khác model. Không ghi gì vào CSDL.

Đầu ra (thư mục --out):
  compare_blind.csv   nhận định của brief do LLM soạn (đã qua guardrail – đúng thứ chuyên viên thấy), XÁO TRỘN và
                      che tên model (cột source = m1/m2) để người chấm không bị ảnh hưởng. Cùng định dạng với
                      `admin eval-briefs --export`: người chấm điền cột human_grounded (1/0), rồi
                      `admin eval-briefs --import compare_blind.csv --rescore` -> by_source cho tỉ lệ có căn cứ từng model.
  compare_key.json    m1/m2 ứng với model nào (người chấm KHÔNG mở file này trước khi chấm xong).
  compare_report.json theo model: tỉ lệ qua guardrail lần đầu / sau sinh lại / rơi về brief mẫu, lý do bị loại,
                      độ trễ (trung vị, p95), token, và kết quả rubric máy trên brief đã nhận.
  compare_raw.jsonl   mọi brief, kèm DATA đã gửi cho LLM (để xem lại từng ca).

Chạy trong container api (có CSDL, Scorer, playbook). Model 1 = cấu hình LLM_* hiện tại (mặc định Qwen qua Ollama);
model 2 = cấu hình truyền qua biến môi trường CMP2_BASE_URL / CMP2_API_KEY / CMP2_MODEL:

  python -m fraudlens.tools.compare_llm --n 40 --seed 7 --out /tmp/cmp
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import statistics
import time
from collections import Counter
from pathlib import Path

import httpx

from fraudlens.common.config import settings
from fraudlens.common.db import close_pool, tx
from fraudlens.worker.brief import PROMPT_VERSION, BriefWriter, build_data
from fraudlens.worker.evaluate import EXPORT_COLUMNS, data_text, evaluate_briefs
from fraudlens.worker.llm import LLMClient, local_base, strip_think
from fraudlens.worker.main import CASE_SQL, explain

# Hồ sơ MEDIUM/HIGH đã chấm điểm; lấy mẫu phân tầng theo route, thứ tự giả ngẫu nhiên theo seed (tái lập được).
PICK_SQL = """
SELECT c.id FROM cases c JOIN scores s ON s.txn_id = c.txn_id
WHERE c.route = %s AND s.status = 'SCORED'
ORDER BY md5(c.id::text || %s) LIMIT %s
"""


class ModelClient(LLMClient):
    """LLMClient với base/key/model riêng (LLMClient gốc đọc key từ settings lúc gọi)."""

    def __init__(self, base: str, key: str, model: str):
        super().__init__()
        self.base, self.key, self.model = local_base(base.rstrip("/")), key, model
        self.enabled = bool(key)
        self.dashscope = "dashscope" in self.base

    def _call(self, system: str, user: str) -> tuple[str, int]:
        self._throttle()
        body = {"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.dashscope:
            body["enable_thinking"] = False
        r = self.http.post(f"{self.base}/chat/completions", headers={"Authorization": f"Bearer {self.key}"}, json=body)
        r.raise_for_status()
        d = r.json()
        return strip_think(d["choices"][0]["message"]["content"]), int((d.get("usage") or {}).get("total_tokens") or 0)


def pick_cases(n: int, seed: int) -> list[dict]:
    half = n // 2
    with tx() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        ids = [r["id"] for r in conn.execute(PICK_SQL, ("HIGH", str(seed), n - half)).fetchall()]
        ids += [r["id"] for r in conn.execute(PICK_SQL, ("MEDIUM", str(seed), half)).fetchall()]
        return [dict(conn.execute(CASE_SQL, (i,)).fetchone()) for i in ids]


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def summarize(rows: list[dict]) -> dict:
    answered = [r for r in rows if not any(str(e).startswith("LLM_UNAVAILABLE")
                                           for x in r["guardrail"]["rejections"] for e in x)]
    first = sum(r["brief_source"] == "llm" and not r["guardrail"]["rejections"] for r in answered)
    final = sum(r["brief_source"] == "llm" for r in answered)
    reasons = Counter(str(e).split(":")[0] if not str(e).startswith("CLAIM_") else str(e).split(":")[0] + ":" + str(e).split(":")[1]
                      for r in answered for x in r["guardrail"]["rejections"] for e in x)
    lat = [r["latency_ms"] / 1000 for r in answered]
    acc = [r for r in answered if r["brief_source"] == "llm"]
    auto = evaluate_briefs([{"brief_id": r["brief_id"], "case_id": r["case_id"], "source": "llm", "brief": r["brief"],
                             "data": r["data"]} for r in acc]) if acc else None
    n = len(answered)
    return {
        "cases": len(rows), "llm_answered": n, "llm_unavailable": len(rows) - n,
        "first_try_pass": first, "first_try_pass_rate": first / n if n else None,
        "final_pass": final, "final_pass_rate": final / n if n else None, "fallback": n - final,
        "rejection_reasons": dict(reasons.most_common()),
        "latency_s": {"median": statistics.median(lat) if lat else None, "p95": pct(lat, 0.95), "max": max(lat, default=None)},
        "tokens_median": statistics.median([r["tokens"] for r in answered]) if answered else None,
        "accepted_claims": auto["n_claims"] if auto else 0,
        "accepted_claims_per_brief": auto["n_claims"] / len(acc) if acc else None,
        "auto_grounded_rate_accepted": auto["grounded_rate"] if auto else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40, help="số hồ sơ (một nửa HIGH, một nửa MEDIUM)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="/tmp/cmp")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    models = {"m1": ModelClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model),
              "m2": ModelClient(os.environ.get("CMP2_BASE_URL", ""), os.environ.get("CMP2_API_KEY", ""),
                                os.environ.get("CMP2_MODEL", ""))}
    for k, c in models.items():
        if not c.enabled or not c.model:
            raise SystemExit(f"{k}: thiếu cấu hình LLM (base/key/model)")
    cases = pick_cases(a.n, a.seed)
    print(f"{len(cases)} hồ sơ; prompt {PROMPT_VERSION}; m1 = {models['m1'].model}, m2 = {models['m2'].model}", flush=True)

    http = httpx.Client(timeout=5)
    writers = {}
    for k, c in models.items():
        w = BriefWriter()
        w.llm = c
        writers[k] = w
    rows: list[dict] = []
    with open(out / "compare_raw.jsonl", "w", encoding="utf-8") as raw:
        for i, case in enumerate(cases, 1):
            factors = explain(http, case["features"])  # một lần cho cả hai model: cùng DATA
            data = build_data(case, factors)
            order = list(models)
            random.Random(f"{a.seed}-{case['id']}").shuffle(order)  # xen kẽ thứ tự gọi, tránh lệch do tải máy
            for k in order:
                res = writers[k].write(case, factors)
                r = {"label": k, "model": models[k].model, "case_id": case["id"], "route": case["route"],
                     "brief_id": f"c{case['id']}-{k}", "data": data, **res}
                rows.append(r)
                raw.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
                raw.flush()
                print(f"[{i}/{len(cases)}] case {case['id']} {k}: {res['brief_source']} "
                      f"attempts={res['guardrail']['attempts']} {res['latency_ms'] / 1000:.1f}s", flush=True)

    # CSV chấm mù: chỉ brief LLM đã nhận, xáo trộn dòng
    claims, data_by = [], {}
    for r in rows:
        if r["brief_source"] != "llm":
            continue
        rep = evaluate_briefs([{"brief_id": r["brief_id"], "case_id": r["case_id"], "source": r["label"],
                                "brief": r["brief"], "data": r["data"]}])
        claims += rep["claims"]
        data_by[r["brief_id"]] = r["data"]
    random.Random(a.seed).shuffle(claims)
    with open(out / "compare_blind.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(EXPORT_COLUMNS)
        for c in claims:
            w.writerow([c["brief_id"], c["case_id"], c["source"], c["kind"], c["text"],
                        ";".join(map(str, c["evidence"] or [])), data_text(data_by[c["brief_id"]]), "", "",
                        int(c["auto_grounded"]), ";".join(c["auto_errors"])])

    (out / "compare_key.json").write_text(json.dumps({k: c.model for k, c in models.items()}, indent=2), encoding="utf-8")
    report = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "prompt_version": PROMPT_VERSION,
              "kb_version": settings.kb_version, "retrieval_k": settings.retrieval_k, "llm_retries": settings.llm_retries,
              "seed": a.seed, "case_ids": [c["id"] for c in cases],
              "routes": dict(Counter(c["route"] for c in cases)),
              "models": {k: {"model": c.model, **summarize([r for r in rows if r["label"] == k])} for k, c in models.items()},
              "blind_csv_claims": len(claims)}
    (out / "compare_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["models"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    finally:
        close_pool()
