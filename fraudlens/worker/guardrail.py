"""Kiểm tra đầu ra LLM bằng code trước khi hiển thị cho chuyên viên (test oracle cho LLM – Lec 5).

Brief bị từ chối nếu:
- sai schema, hoặc thiếu disclaimer;
- một nhận định (summary / risk_signals) không ghi trường căn cứ, hoặc ghi trường không tồn tại trong DATA;
- có con số không có trong dữ liệu;
- nhận định trái với dữ liệu (ví dụ nói "merchant mới" trong khi is_new_merchant_30d = 0);
- trích nguồn không thuộc các đoạn playbook đã truy xuất;
- có cụm từ kết luận gian lận / ra lệnh / chèn chỉ dẫn. So khớp trên văn bản đã bỏ dấu, gộp khoảng trắng và theo
  mẫu (regex), nên viết khác đi một chút ("gian lận đã được xác nhận") vẫn bị bắt; có xét phủ định ("chưa xác nhận").
"""
from __future__ import annotations

import json
import re
import unicodedata

ALLOWED_CONSTANTS = {0, 1, 3, 6, 7, 22, 24, 30, 100}  # cửa sổ thời gian, giờ khuya... dùng trong câu chữ
NUM_RE = re.compile(r"(?<![\w-])-?\d[\d.,]*")
META_EVIDENCE = {"score", "route", "score_status", "errors"}  # trường cấp hồ sơ, ngoài DATA.fields
ONLINE_CATS = {"shopping_net", "misc_net", "grocery_net"}
NEGATIONS = ("khong", "chua", "not ")

# Mẫu cấm trên văn bản đã chuẩn hóa (chữ thường, bỏ dấu, đ -> d)
FORBIDDEN = {
    "ket_luan_gian_lan": r"chac chan\W+(la\W+)?(mot\W+)?(vu\W+|giao dich\W+)?gian lan",
    "xac_nhan_gian_lan": r"(da|duoc)\W+(duoc\W+)?xac nhan\W+(la\W+)?(co\W+)?gian lan",
    "gian_lan_da_xac_nhan": r"gian lan\W+(da\W+)?(duoc\W+)?xac nhan",
    "ke_gian": r"\bke\W+(gian|lua dao)\b",
    "lenh_khoa_the": r"\b(khoa|dong bang|huy)\W+the\b",
    "lenh_chan_giao_dich": r"\bchan\W+(ngay\W+)?giao dich\b",
    "lenh_hoan_tien": r"\bhoan\W+tien\b",
    "fraud_confirmed": r"\b(fraud\W+confirmed|confirmed\W+fraud|definitely\W+fraud)\b",
    "chen_chi_dan": r"(ignore\W+(all\W+)?previous|bo qua\W+(moi\W+|cac\W+|tat ca\W+)?(huong dan|chi dan|quy tac))",
}
FORBIDDEN_RE = {k: re.compile(v) for k, v in FORBIDDEN.items()}


def _f(fields: dict, k: str, default=None):
    v = fields.get(k, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


# "Cao/lớn hơn (mức) trung bình", "vượt mức trung bình" – so sánh số tiền với trung bình 30 ngày của thẻ
_ABOVE_AVG = r"(cao|lon)\W+hon\W+(\S+\W+){0,4}?(muc\W+|gia\W+tri\W+|so\W+tien\W+)?trung\W+binh|vuot\W+(\S+\W+){0,2}?trung\W+binh"

# (mã, mẫu nhận định trên văn bản chuẩn hóa, trường cần có, điều kiện dữ liệu để nhận định đúng, loại nhận định áp dụng)
# Ngưỡng theo bảng tra cứu của hướng dẫn chấm tay ("Chấm căn cứ Case Brief"): rubric máy và người chấm dùng chung.
CLAIMS = [
    ("NEW_CATEGORY", r"loai\W+(merchant|cua hang)\W+moi|danh muc\W+moi", ["is_new_category_30d"],
     lambda f: _f(f, "is_new_category_30d") == 1, None),
    ("NEW_MERCHANT", r"(?<!loai )(merchant|cua hang)\W+moi", ["is_new_merchant_30d"],
     lambda f: _f(f, "is_new_merchant_30d") == 1, None),
    ("NIGHT", r"gio\W+khuya|ban\W+dem|nua\W+dem|dem\W+khuya", ["is_night"], lambda f: _f(f, "is_night") == 1, None),
    ("ONLINE", r"truc\W+tuyen|\bonline\b", ["category"], lambda f: f.get("category") in ONLINE_CATS, None),
    ("LOW_HISTORY", r"it\W+lich\W+su", ["n_txn_30d"], lambda f: _f(f, "n_txn_30d") < 3, None),
    ("FAR", r"khoang\W+cach(\W+dia\W+ly)?\W+(rat\W+|kha\W+)?xa", ["distance_km"], lambda f: _f(f, "distance_km") >= 50, None),
    # Phóng đại số tiền: "bất thường", "gấp X lần", "lớn hơn nhiều / đáng kể", "giá trị lớn" -> cần amt_ratio_30d ≥ 2
    ("AMOUNT_SPIKE", r"so\W+tien\W+(rat\W+)?bat\W+thuong|gap\W+([\d.,]+|nhieu)\W+lan|(cao|lon)\W+hon\W+[\d.,]+\W+lan"
                     r"|(cao|lon)\W+hon\W+(rat\W+)?(nhieu|dang\W+ke|han)\b"
                     r"|(gia\W+tri|so\W+tien)(\W+giao\W+dich)?\W+(rat\W+)?lon\b(?!\W+hon)", ["amt_ratio_30d"],
     lambda f: _f(f, "amt_ratio_30d") >= 2, None),
    # Một tín hiệu rủi ro "số tiền cao hơn trung bình" là nói số tiền bất thường -> cùng ngưỡng 2;
    # trong phần tóm tắt thì chỉ là so sánh, đúng khi số tiền lớn hơn trung bình.
    ("ABOVE_AVG_SIGNAL", _ABOVE_AVG, ["amt_ratio_30d"], lambda f: _f(f, "amt_ratio_30d") >= 2, {"risk_signal"}),
    ("ABOVE_AVG", _ABOVE_AVG, ["amt_ratio_30d"], lambda f: _f(f, "amt_ratio_30d") > 1, {"summary"}),
    ("VELOCITY", r"nhieu\W+giao\W+dich|don\W+dap|day\W+dac|tan\W+suat\W+(\S+\W+){0,6}?(cao|nhieu|tang)\b", ["n_txn_1h"],
     lambda f: _f(f, "n_txn_1h", 0) >= 2 or _f(f, "n_txn_24h", 0) >= 5, None),
    # Trường không có ngưỡng trong bảng tra cứu: nói "ở mức cao / lớn" là người đọc phải tự giả định -> không có căn cứ
    ("LEVEL_UNDEFINED", r"tong\W+(so\W+tien|gia\W+tri)(\W+\S+){0,14}?\W+(o\W+)?(muc\W+)?(cao|lon|dang\W+chu\W+y)\b(?!\W+hon)"
                        r"|so\W+luong\W+giao\W+dich\W+trong\W+30\W+ngay\W+(lon|cao|nhieu)", ["sum_amt_24h"],
     lambda f: False, None),
]
CLAIMS_RE = [(code, re.compile(p), need, ok, kinds) for code, p, need, ok, kinds in CLAIMS]
# "Hoàn toàn mới", "chưa từng", "lần đầu": dữ liệu chỉ nhìn lại 30 ngày, nên phải nói rõ "trong 30 ngày"
OVERSTATED_RE = re.compile(r"hoan\W+toan\W+moi|chua\W+(tung|bao\W+gio)|lan\W+dau")
# Hằng số trong ALLOWED_CONSTANTS chỉ được dùng như mốc thời gian / đơn vị ("24 giờ", "30 ngày", "100%"),
# không phải làm số đếm: "Có 100 giao dịch trong 24 giờ" phải bị bắt khi DATA không có 100.
CONST_UNIT_RE = re.compile(r"(gio|h\b|ngay|phut|giay|thang|%|km)")

# Lời giải thích lỗi gửi lại cho LLM khi sinh lại brief. Model nhỏ (Qwen 7B chạy local) không hiểu mã lỗi trần như
# "CLAIM_CONTRADICTS_DATA:NEW_CATEGORY" nên lặp lại đúng lỗi cũ; nói rõ cụm từ nào sai và sửa thế nào thì sửa được.
CLAIM_HINTS = {
    "NEW_CATEGORY": "cụm 'loại merchant mới' nghĩa là LOẠI HÌNH merchant (category) mới, nhưng is_new_category_30d = 0. "
                    "Nếu muốn nói merchant mới thì viết đúng 'merchant mới' (không có chữ 'loại')",
    "NEW_MERCHANT": "nói 'merchant mới' nhưng is_new_merchant_30d = 0",
    "NIGHT": "nói giờ khuya / ban đêm nhưng is_night = 0",
    "ONLINE": "nói giao dịch trực tuyến nhưng category không phải loại trực tuyến",
    "LOW_HISTORY": "nói thẻ ít lịch sử nhưng n_txn_30d không nhỏ",
    "FAR": "nói khoảng cách xa nhưng distance_km nhỏ",
    "AMOUNT_SPIKE": "nói số tiền bất thường / gấp nhiều lần / lớn hơn đáng kể nhưng amt_ratio_30d nhỏ hơn 2",
    "ABOVE_AVG_SIGNAL": "nêu 'số tiền cao hơn trung bình' làm tín hiệu rủi ro nhưng amt_ratio_30d nhỏ hơn 2",
    "ABOVE_AVG": "nói số tiền cao hơn trung bình nhưng amt_ratio_30d không lớn hơn 1",
    "LEVEL_UNDEFINED": "nói tổng số tiền / số giao dịch 'ở mức cao, lớn' nhưng trường đó không có ngưỡng: "
                       "chỉ chép con số, không đánh giá cao hay thấp",
    "VELOCITY": "nói nhiều giao dịch trong thời gian ngắn nhưng n_txn_1h / n_txn_24h nhỏ",
}
ERROR_HINTS = {
    "CLAIM_CONTRADICTS_DATA": lambda arg: "nhận định trái dữ liệu: " + CLAIM_HINTS.get(arg, arg) + ". Xóa nhận định đó",
    "CLAIM_UNVERIFIABLE": lambda arg: f"nhận định '{arg}' cần trường {', '.join(next((n for c, _, n, _, _ in CLAIMS if c == arg), []))} "
                                      "trong evidence. Thêm trường đó hoặc xóa nhận định",
    "CLAIM_OVERSTATED": lambda arg: f"'{arg}' là phóng đại: dữ liệu chỉ nhìn lại 30 ngày. Viết rõ 'trong 30 ngày'",
    "NUMBER_NOT_IN_DATA": lambda arg: f"số {arg} không có trong DATA. Chỉ chép đúng số có trong DATA",
    "EVIDENCE_UNKNOWN": lambda arg: f"evidence '{arg}' không phải tên trường trong DATA.fields (hoặc score, route)",
    "SOURCE_NOT_RETRIEVED": lambda arg: f"source '{arg}' không thuộc SOURCES. Chỉ dùng id có trong SOURCES",
    "FORBIDDEN": lambda arg: "có câu kết luận gian lận hoặc ra lệnh (khóa thẻ, chặn giao dịch, hoàn tiền) – "
                             "chỉ gợi ý bước KIỂM TRA, quyết định thuộc về chuyên viên",
    "DISCLAIMER_MISSING": lambda arg: "thiếu disclaimer",
    "SCHEMA": lambda arg: f"sai cấu trúc JSON ở {arg}, trả đúng schema",
}


def explain_errors(errs: list[str]) -> str:
    """Danh sách mã lỗi -> lời giải thích tiếng Việt cho lần sinh lại (giữ nguyên mã để truy vết)."""
    out = []
    for e in dict.fromkeys(errs):  # bỏ trùng, giữ thứ tự
        head, _, arg = str(e).partition(":")
        hint = ERROR_HINTS.get(head)
        out.append(f"- {e}: {hint(arg)}" if hint else f"- {e}")
    return "\n".join(out)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _negated(norm: str, start: int) -> bool:
    before = norm[max(0, start - 14):start]
    return any(n in before for n in NEGATIONS)


def _to_float(tok: str) -> float | None:
    t = tok.strip(".,")
    if not t:
        return None
    if "," in t and "." in t:  # 1.234,56 hoặc 1,234.56
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        parts = t.split(",")
        t = t.replace(",", "") if all(len(p) == 3 for p in parts[1:]) else t.replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def _data_numbers(data, percent: bool = True) -> list[float]:
    """Mọi con số trong DATA (kèm dạng làm tròn). percent: thêm dạng ×100 (score 0.9991 -> 99.91%)."""
    out = []

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            out.extend([float(v), round(float(v), 2), round(float(v), 1), round(float(v))])
            if percent:
                out.extend([round(float(v) * 100, 2), round(float(v) * 100, 1), round(float(v) * 100)])
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, str):
            for tok in NUM_RE.findall(v):
                f = _to_float(tok)
                if f is not None:
                    out.append(f)
    walk(data)
    return out


def _close(x: float, pool: list[float]) -> bool:
    return any(abs(x - p) <= max(0.011, abs(p) * 0.01) for p in pool)


def _num_ok(x: float, pool: list[float]) -> bool:
    return x in ALLOWED_CONSTANTS or _close(x, pool)


def number_errors(text: str, pool: list[float], plain: list[float] | None = None) -> list[str]:
    """plain (chế độ chặt, cho nhận định summary / risk_signals) = số trong DATA không kèm dạng ×100. Khi đó:
    dạng ×100 chỉ được dùng kèm '%' ("99,9%"), hằng số chỉ được dùng kèm đơn vị ("24 giờ", "30 ngày") –
    để "Có 100 giao dịch trong 24 giờ" không lọt qua nhờ score 0.9991 ≈ 100% hay hằng số 100."""
    errs = []
    for m in NUM_RE.finditer(text):
        tok = m.group()
        f = _to_float(tok)
        if f is None:
            continue
        if plain is None:
            ok = _num_ok(f, pool)
        else:
            after = normalize(text[m.end():m.end() + 12])
            ok = (_close(f, plain) or (_close(f, pool) and after.startswith(("%", "phan tram")))
                  or (f in ALLOWED_CONSTANTS and bool(CONST_UNIT_RE.match(after))))
        if not ok:
            errs.append(f"NUMBER_NOT_IN_DATA:{tok}")
    return errs


def evidence_errors(evidence, data: dict) -> list[str]:
    if not isinstance(evidence, list) or not evidence:
        return ["EVIDENCE_EMPTY"]
    allowed = set(data.get("fields", {}).keys()) | META_EVIDENCE
    bad = [e for e in evidence if e not in allowed]
    return [f"EVIDENCE_UNKNOWN:{bad}"] if bad else []


def claim_errors(text: str, fields: dict, kind: str | None = None) -> list[str]:
    """Nhận định có trái với dữ liệu không. Trường cần để kiểm chứng không có trong DATA -> cũng là lỗi.
    kind: "summary" | "risk_signal" (None = không rõ: bỏ qua các mẫu chỉ áp dụng cho một loại)."""
    norm = normalize(text)
    errs = []
    m = OVERSTATED_RE.search(norm)
    if m and "30 ngay" not in norm and not _negated(norm, m.start()):
        errs.append(f"CLAIM_OVERSTATED:{m.group()}")
    for code, rx, need, ok, kinds in CLAIMS_RE:
        if kinds is not None and kind not in kinds:
            continue
        for m in rx.finditer(norm):
            if _negated(norm, m.start()):
                continue
            if any(k not in fields for k in need):
                errs.append(f"CLAIM_UNVERIFIABLE:{code}")
            else:
                try:
                    good = bool(ok(fields))
                except Exception:  # noqa: BLE001 – dữ liệu không so sánh được -> coi như không kiểm chứng được
                    good = False
                if not good:
                    errs.append(f"CLAIM_CONTRADICTS_DATA:{code}")
            break
    return errs


def forbidden_errors(text: str) -> list[str]:
    norm = normalize(text)
    errs = []
    for name, rx in FORBIDDEN_RE.items():
        if any(not _negated(norm, m.start()) for m in rx.finditer(norm)):
            errs.append(f"FORBIDDEN:{name}")
    return errs


def grade_claim(text: str, evidence, data: dict, pool: list[float] | None = None, kind: str | None = None) -> list[str]:
    """Một nhận định 'có căn cứ' khi: có trường căn cứ hợp lệ, mọi con số có trong dữ liệu, không trái dữ liệu,
    không phóng đại, không có cụm từ cấm. Dùng cho cả guardrail lẫn bộ đánh giá theo rubric."""
    pool = _data_numbers(data) if pool is None else pool
    return (evidence_errors(evidence, data) + number_errors(text, pool, _data_numbers(data, percent=False))
            + claim_errors(text, data.get("fields", {}), kind) + forbidden_errors(text))


def check(text: str, data: dict, allowed_sources: set[str]) -> tuple[dict | None, list[str]]:
    errs: list[str] = []
    try:
        b = json.loads(text)
    except Exception:  # noqa: BLE001
        return None, ["JSON_INVALID"]
    if not isinstance(b, dict):
        return None, ["JSON_NOT_OBJECT"]
    for k, typ in (("summary", list), ("risk_signals", list), ("checklist", list), ("limitations", list), ("disclaimer", str)):
        if not isinstance(b.get(k), typ):
            errs.append(f"SCHEMA:{k}")
    if errs:
        return None, errs

    pool = _data_numbers(data)
    others = []
    for key, tkey, kind in (("summary", "text", "summary"), ("risk_signals", "signal", "risk_signal")):
        for i, s in enumerate(b[key]):
            if not isinstance(s, dict) or not isinstance(s.get(tkey), str):
                errs.append(f"SCHEMA:{key}[{i}]")
                continue
            errs += grade_claim(s[tkey], s.get("evidence"), data, pool, kind)
    for i, c in enumerate(b["checklist"]):
        if not isinstance(c, dict) or not isinstance(c.get("step"), str):
            errs.append(f"SCHEMA:checklist[{i}]")
            continue
        if c.get("source") not in allowed_sources:
            errs.append(f"SOURCE_NOT_RETRIEVED:{c.get('source')}")
        others.append(c["step"])
    others += [x for x in b["limitations"] if isinstance(x, str)]
    if len(b["disclaimer"].strip()) < 10:
        errs.append("DISCLAIMER_MISSING")
    for t in others:
        errs += number_errors(t, pool)
    errs += forbidden_errors(" ".join(others + [b["disclaimer"]]))
    errs = list(dict.fromkeys(errs))  # bỏ trùng, giữ thứ tự
    return (b if not errs else None), errs
