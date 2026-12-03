"""Tiêm lỗi dịch vụ lên hệ thống đang chạy bằng Docker Compose và tự kiểm kết quả (bổ sung cho lỗi đầu vào của simulator).

  python -m fraudlens.tools.chaos                       # chạy cả 3 kịch bản, ghi chaos_report.json
  python -m fraudlens.tools.chaos scorer llm            # chỉ chạy một số kịch bản
  python -m fraudlens.tools.chaos load --load-tps 200 --load-limit 20000 --load-threads 16

Chạy trên máy host (cần docker compose, PostgreSQL ở cổng 5432 và API ở cổng 8000 như .env.example). Mỗi kịch bản phát
lại một đoạn fraudTest.csv tiếp nối dữ liệu đã có trong DB (giống "chạy tiếp" của simulator) rồi kiểm:

  scorer  Scorer tắt: mọi giao dịch thành UNSCORED (không giao dịch nào thành LOW), API vẫn trả lời, p95 phía server
          <= 500 ms nhờ ngắt mạch; bật lại Scorer thì giao dịch được chấm điểm trở lại.
  llm     LLM timeout: worker tạm thay bằng bản trỏ LLM tới địa chỉ không trả lời (LLM_TIMEOUT_S ngắn). Hồ sơ MEDIUM/HIGH
          mới vẫn có brief (dạng mẫu), điểm và phân luồng không bị ảnh hưởng. Kết thúc thì bật lại worker thật.
  load    Tăng tải: phát lại ở tốc độ cao, p95 phía server <= 500 ms, không lỗi HTTP, T-FAIL-01 đạt.

Khi Scorer đang chạy, mọi kịch bản còn đòi >= 95% giao dịch hợp lệ được chấm điểm.

Kịch bản luôn trả hệ thống về trạng thái cũ (bật lại scorer/worker) kể cả khi lỗi hoặc bấm Ctrl+C.
Lưu ý: giao dịch phát lại là dữ liệu thật trong DB của stack đang chạy; hồ sơ tạo ra trong kịch bản llm có brief dạng
mẫu – bấm "Soạn lại brief" nếu cần. Muốn tách biệt, chạy trên một compose project riêng (--project, --api).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pandas as pd

from fraudlens.common.config import settings
from fraudlens.common.db import close_pool, tx
from fraudlens.tools import simulator

P95_TARGET_MS = 500.0
MIN_SCORED = 0.95  # tỉ lệ giao dịch hợp lệ phải được chấm điểm khi Scorer đang chạy
SCENARIOS = ("scorer", "llm", "load")
CHAOS_WORKER = "fraudlens-chaos-worker"
# địa chỉ không định tuyến được: kết nối treo tới khi hết LLM_TIMEOUT_S -> đúng tình huống "LLM timeout"
BLACKHOLE_LLM = "http://10.255.255.1:11434/v1"


class Ctx:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self.compose = (["docker", "compose"] + (["-p", a.project] if a.project else [])
                        + [x for f in a.compose_file for x in ("-f", f)])
        self.offset: int | None = a.offset

    def dc(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        cmd = self.compose + list(args)
        print("  $", " ".join(cmd))
        return subprocess.run(cmd, check=check, capture_output=True, text=True)

    def replay(self, limit: int, tps: float, threads: int = 4, fault_rate: float = 0.0) -> dict:
        if self.offset is None:
            self.offset = next_offset(self.a.csv)
            print(f"  offset bắt đầu = {self.offset:,} (sau giao dịch mới nhất đã có trong DB)")
        rep = simulator.replay({"csv": self.a.csv, "api": self.a.api, "limit": limit, "offset": self.offset, "tps": tps,
                                "threads": threads, "fault_rate": fault_rate, "seed": self.a.seed})
        self.offset = rep["next_offset"]
        srv = rep["latency_server_ms"]
        print(f"  đã gửi {rep['sent']:,} GD, luồng {rep['routes']}, lỗi {rep['errors']}, "
              f"p95 server {srv.get('p95', float('nan')):.1f} ms")
        return rep


def next_offset(csv: str) -> int:
    """Số dòng của file có thời gian <= giao dịch VALID mới nhất trong DB (như "chạy tiếp" trên trang Simulator)."""
    with tx() as conn:
        last = conn.execute("SELECT max(event_ts) AS t FROM transactions WHERE status = 'VALID'").fetchone()["t"]
    if last is None:
        return 0
    times = simulator.epoch_s(pd.read_csv(csv, usecols=["trans_date_trans_time"])["trans_date_trans_time"])
    return int((times <= int(last)).sum())


def check(name: str, ok: bool, detail) -> dict:
    print(f"  [{'ĐẠT' if ok else 'KHÔNG ĐẠT'}] {name}: {detail}")
    return {"check": name, "passed": bool(ok), "detail": detail}


def http_error_counts(rep: dict) -> dict[str, int]:
    """Lỗi thật khi gọi API (HTTP != 200, mất kết nối); bỏ các payload lỗi do simulator cố ý tiêm."""
    return {e: n for e, n in rep["errors"].items() if not e.startswith("fault:")}


def http_errors(rep: dict) -> int:
    return sum(http_error_counts(rep).values())


def p95(rep: dict) -> float | None:
    return rep["latency_server_ms"].get("p95")


def p95_check(rep: dict) -> dict:
    v = p95(rep)
    return check("p95 phía server <= 500 ms", v is not None and v <= P95_TARGET_MS, None if v is None else round(v, 1))


def scored_check(rep: dict, name: str = "giao dịch hợp lệ được chấm điểm") -> dict:
    """Bỏ payload lỗi do simulator tiêm ra khỏi cả tử và mẫu. Giao dịch hợp lệ lỗi HTTP tính là chưa được chấm."""
    faults = [(rt, n) for by_route in rep["faults_by_route"].values() for rt, n in by_route.items()]
    valid = rep["sent"] - sum(n for _, n in faults)
    scored = (sum(n for rt, n in rep["routes"].items() if rt != "UNSCORED")
              - sum(n for rt, n in faults if rt not in ("UNSCORED", "NO_RESPONSE")))
    return check(f"{name} >= {MIN_SCORED:.0%}", valid > 0 and scored / valid >= MIN_SCORED, f"{scored}/{valid}")


def wait_http(url: str, timeout_s: float) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return False


# ------------------------------------------------------------------ kịch bản
def scenario_scorer(c: Ctx) -> dict:
    checks = []
    c.dc("stop", "scorer")
    try:
        rep = c.replay(c.a.scorer_limit, c.a.scorer_tps)
    finally:
        c.dc("start", "scorer")
    routes = rep["routes"]
    checks.append(check("không giao dịch nào thành LOW khi Scorer tắt", routes.get("LOW", 0) == 0, routes))
    checks.append(check("mọi giao dịch thành UNSCORED", routes.get("UNSCORED", 0) == rep["sent"],
                        f"{routes.get('UNSCORED', 0)}/{rep['sent']}"))
    checks.append(check("API vẫn trả lời (không lỗi HTTP)", http_errors(rep) == 0, http_error_counts(rep)))
    checks.append(p95_check(rep))

    # khôi phục: Scorer sống lại, ngắt mạch mở lại sau BREAKER_OPEN_S
    up = wait_http(f"{c.a.scorer_url.rstrip('/')}/health", 60)
    time.sleep(settings.breaker_open_s + 1)
    rec = c.replay(c.a.recovery_limit, c.a.scorer_tps)
    checks.append(check("bật lại Scorer: /health trả lời", up, "ok" if up else "không lên"))
    checks.append(scored_check(rec, "bật lại Scorer: giao dịch được chấm điểm trở lại"))
    return {"replay": rep, "recovery": rec, "checks": checks}


def scenario_llm(c: Ctx) -> dict:
    checks = []
    with tx() as conn:
        pending = conn.execute("SELECT count(*) AS n FROM brief_jobs WHERE status IN ('PENDING','RUNNING')").fetchone()["n"]
        t0 = conn.execute("SELECT now() AS t").fetchone()["t"]
    if pending and not c.a.force:
        return {"skipped": f"còn {pending} job brief chưa xong – worker tạm sẽ soạn brief mẫu cho cả các hồ sơ đó. "
                           "Đợi hàng đợi trống hoặc chạy lại với --force", "checks": []}
    c.dc("stop", "worker")
    subprocess.run(["docker", "rm", "-f", CHAOS_WORKER], capture_output=True)  # còn sót từ lần chạy bị ngắt
    try:
        c.dc("run", "-d", "--no-deps", "--name", CHAOS_WORKER,
             "-e", f"LLM_BASE_URL={BLACKHOLE_LLM}", "-e", "LLM_API_KEY=chaos-test",
             "-e", f"LLM_TIMEOUT_S={c.a.llm_timeout_s}", "-e", "LLM_TRANSIENT_RETRIES=0", "-e", "LLM_RETRIES=0",
             "worker")
        rows = []
        rep = c.replay(c.a.llm_limit, c.a.llm_tps)
        # đợi worker tạm soạn xong brief cho các hồ sơ vừa tạo
        sql = ("SELECT c.id, c.route, s.status AS score_status, j.status AS job_status, "
               "(SELECT b.brief_source FROM briefs b WHERE b.case_id = c.id ORDER BY b.id DESC LIMIT 1) AS brief_source, "
               "(SELECT b.latency_ms FROM briefs b WHERE b.case_id = c.id ORDER BY b.id DESC LIMIT 1) AS brief_ms "
               "FROM cases c JOIN scores s ON s.txn_id = c.txn_id "
               "JOIN LATERAL (SELECT status FROM brief_jobs WHERE case_id = c.id ORDER BY id DESC LIMIT 1) j ON true "
               "WHERE c.created_at >= %s AND c.route IN ('MEDIUM','HIGH')")
        end = time.monotonic() + c.a.llm_wait_s
        while True:
            with tx() as conn:
                rows = conn.execute(sql, (t0,)).fetchall()
            if all(r["job_status"] in ("DONE", "FAILED") for r in rows) or time.monotonic() > end:
                break
            time.sleep(2)
    finally:
        subprocess.run(["docker", "rm", "-f", CHAOS_WORKER], capture_output=True)
        c.dc("start", "worker")

    n = len(rows)
    checks.append(check("có hồ sơ MEDIUM/HIGH mới để thử", n > 0,
                        n if n else "không có – tăng --llm-limit"))
    done = [r for r in rows if r["job_status"] == "DONE"]
    checks.append(check("mọi hồ sơ vẫn có brief khi LLM timeout", n > 0 and len(done) == n, f"{len(done)}/{n}"))
    checks.append(check("brief là dạng mẫu (fallback)", n > 0 and all(r["brief_source"] == "fallback" for r in done),
                        sorted({r["brief_source"] for r in done})))
    checks.append(check("điểm không bị ảnh hưởng (hồ sơ MEDIUM/HIGH đều SCORED)",
                        all(r["score_status"] == "SCORED" for r in rows), sorted({r["score_status"] for r in rows})))
    checks.append(check("API vẫn trả lời (không lỗi HTTP)", http_errors(rep) == 0, http_error_counts(rep)))
    checks.append(scored_check(rep))
    checks.append(p95_check(rep))
    ms = sorted(r["brief_ms"] for r in done if r["brief_ms"] is not None)
    return {"replay": rep, "cases": n, "brief_latency_ms": {"n": len(ms), "max": ms[-1] if ms else None},
            "checks": checks}


def scenario_load(c: Ctx) -> dict:
    print("  gợi ý: tải cao nên đặt API_WORKERS=4 trong .env rồi `docker compose up -d api` (README bước 13)")
    rep = c.replay(c.a.load_limit, c.a.load_tps, c.a.load_threads, c.a.load_fault_rate)
    checks = [p95_check(rep), scored_check(rep),
              check("không lỗi HTTP", http_errors(rep) == 0, http_error_counts(rep)),
              check("T-FAIL-01: payload lỗi không thành LOW", rep["t_fail_01"]["passed"], rep["t_fail_01"])]
    # số đo, không phải kiểm tra đạt/không đạt: simulator chạy cùng máy nên cũng chiếm CPU
    print(f"  [SỐ ĐO] thông lượng thực tế {rep['throughput_tps'] or 0:.1f} GD/giây (tốc độ gửi đặt {c.a.load_tps:g})")
    return {"replay": rep, "checks": checks}


RUNNERS = {"scorer": scenario_scorer, "llm": scenario_llm, "load": scenario_load}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="*", help=f"một hoặc nhiều trong {', '.join(SCENARIOS)} (mặc định: tất cả)")
    ap.add_argument("--csv", default="data/fraudTest.csv")
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--scorer-url", default="http://localhost:8001")
    ap.add_argument("--project", default=None, help="tên compose project (docker compose -p)")
    ap.add_argument("--compose-file", action="append", default=[], help="file compose (docker compose -f), lặp được")
    ap.add_argument("--offset", type=int, default=None, help="mặc định: tiếp nối giao dịch mới nhất trong DB")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scorer-limit", type=int, default=200)
    ap.add_argument("--scorer-tps", type=float, default=20)
    ap.add_argument("--recovery-limit", type=int, default=100)
    ap.add_argument("--llm-limit", type=int, default=1500, help="cần đủ dài để có vài hồ sơ MEDIUM/HIGH (~1%%)")
    ap.add_argument("--llm-tps", type=float, default=50)
    ap.add_argument("--llm-timeout-s", type=float, default=3)
    ap.add_argument("--llm-wait-s", type=float, default=180, help="thời gian tối đa đợi worker soạn xong brief")
    ap.add_argument("--load-limit", type=int, default=5000)
    ap.add_argument("--load-tps", type=float, default=200)
    ap.add_argument("--load-threads", type=int, default=16)
    ap.add_argument("--load-fault-rate", type=float, default=0.02)
    ap.add_argument("--force", action="store_true", help="kịch bản llm: chạy cả khi hàng đợi brief chưa trống")
    ap.add_argument("--report", default="chaos_report.json")
    a = ap.parse_args()
    bad = [x for x in a.scenarios if x not in SCENARIOS]
    if bad:
        ap.error(f"kịch bản không có: {bad}; chọn trong {SCENARIOS}")

    try:
        run(a)
    finally:
        close_pool()


def run(a: argparse.Namespace) -> None:
    c = Ctx(a)
    out = {"run_at": datetime.now(timezone.utc).isoformat(), "data_version": simulator.data_version_of(a.csv),
           "scenarios": {}}
    for name in a.scenarios or SCENARIOS:
        print(f"\n== {name}")
        t = time.perf_counter()
        try:
            res = RUNNERS[name](c)
        except subprocess.CalledProcessError as e:
            res = {"error": f"{' '.join(e.cmd)}: {e.stderr.strip()[-500:]}", "checks": []}
            print("  LỖI:", res["error"])
        res["duration_s"] = round(time.perf_counter() - t, 1)
        res["passed"] = "error" not in res and "skipped" not in res and all(x["passed"] for x in res["checks"])
        if "skipped" in res:
            print("  BỎ QUA:", res["skipped"])
        out["scenarios"][name] = res
    out["passed"] = all(s["passed"] for s in out["scenarios"].values())
    out["next_offset"] = c.offset

    print("\n== Tóm tắt")
    for name, s in out["scenarios"].items():
        print(f"  {name:7s} {'ĐẠT' if s['passed'] else 'KHÔNG ĐẠT'}")
    if a.report:
        Path(a.report).write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"Đã ghi {a.report}")
    if c.offset is not None:
        print(f"Simulator chạy tiếp với --offset {c.offset}")
    if not out["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
