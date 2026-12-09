# FraudLens – Nhóm 10, Chủ đề 5

```
Nguồn giao dịch ──► API (làn nhanh) ──► Scorer (XGBoost) ─┐
   (simulator)        │  bỏ định danh, kiểm tra,           │ timeout + ngắt mạch
                      │  lịch sử thẻ (Redis), feature,      │
                      │  phân luồng fail-safe               ▼
                      └──► PostgreSQL: 1 transaction ghi giao dịch, điểm, phân luồng, hồ sơ, outbox, audit
                                 │
       LLM worker (làn chậm) ◄───┘ outbox ──► BM25 playbook ──► LLM ──► kiểm tra bằng code ──► brief / brief mẫu
       Dashboard React ──► chỉ gọi API          Giám sát: PSI + chất lượng trên nhãn trễ ──► Prometheus/Grafana
```

## Cài đặt qua Docker Desktop và trình duyệt

1. Cài **Docker Desktop**, mở lên và chờ báo *Engine running*. Không cần cài Python hay Node.js.
2. Tải bộ dữ liệu Kaggle `kartik2112/fraud-detection`, đặt `fraudTrain.csv` và `fraudTest.csv` vào thư mục `data\`.
3. **Nháy đúp `start.bat`**, hoặc chạy `.\start.ps1` trong PowerShell. Script tự làm các việc sau:
   - tạo `.env` với `HMAC_KEY` ngẫu nhiên; sinh `SOURCE_API_KEY` và mật khẩu PostgreSQL, Redis, Grafana nếu còn thiếu
     hoặc đang là giá trị mẫu;
   - build image;
   - huấn luyện model trong Docker nếu registry chưa có, tự chọn `--sample-cards` theo RAM máy; lần đầu mất 15–30 phút;
   - đồng bộ mật khẩu PostgreSQL với `.env`, khởi động mọi dịch vụ và mở http://localhost:3000.

   Tùy chọn: `start.bat -Monitoring` để thêm Grafana, `start.bat -SampleCards 0.3`, `start.bat -Stop` để tắt.
4. Cấp tài khoản Admin đầu tiên. Đây là ứng dụng nội bộ nên **không có tự đăng ký**, mọi tài khoản do Admin cấp:
   `docker compose exec api python -m fraudlens.tools.admin create-user admin admin`. Lệnh in ra mật khẩu sinh ngẫu
   nhiên; dùng nó để đăng nhập ở http://localhost:3000. Mọi bước còn lại làm trên giao diện.

| Trang | Chức năng | Người dùng |
| --- | --- | --- |
| **Dashboard** | KPI: giao dịch, HIGH/MEDIUM đang mở, tỉ lệ gắn cờ, p95 độ trễ, recall trên nhãn trễ. Biểu đồ lưu lượng theo luồng, xem trực tiếp 60 phút hoặc theo thời gian luồng; phân bố điểm rủi ro; **giao dịch bị gắn cờ**, mở rộng để xem tín hiệu, yếu tố ảnh hưởng, hành vi thẻ; rule trigger; tổng quan an toàn gồm dịch vụ và drift; audit trail | mọi người |
| **Giao dịch** | toàn bộ giao dịch: tìm theo mã, 4 số cuối thẻ hoặc merchant; lọc theo luồng, dữ liệu lỗi, loại merchant, điểm; sắp xếp; phân trang; xuất CSV. Bấm một dòng để mở panel chi tiết: đồng hồ điểm, feature, yếu tố ảnh hưởng, link hồ sơ | mọi người |
| **Xử lý thủ công** | bên trái là hàng đợi HIGH → MEDIUM → UNSCORED, kèm tab Chuyển cấp và Đã đóng; bên phải là hồ sơ: Case Brief, điểm và giải thích, hành vi thẻ, lịch sử thao tác. Khung **Quyết định** gồm gian lận, hợp lệ, điều tra, chuyển cấp, ghi nhận định, soạn lại brief; hồ sơ của payload lỗi có thêm lựa chọn lỗi dữ liệu. Đóng xong tự sang hồ sơ kế tiếp | Analyst, Risk Lead |
| **Simulator** | `tools.simulator`: nút chạy nhanh hoặc tùy chỉnh; tiến độ, tốc độ, độ trễ, phân luồng trực tiếp; nút **Dừng**; tự chạy tiếp từ offset lần trước; số nhãn trễ đã gửi và còn nợ lần sau; T-FAIL-01 và lịch sử các lần chạy | Risk Lead, Admin |
| **Model** | `ml.approve`: số đo val_B, release gate, nút *Duyệt và kích hoạt*; gate chặn thì phải nhập lý do override. Scorer và API **tự nạp model mới trong khoảng 2 giây** | Risk Lead |
| **Cài đặt → Hệ thống** | checklist cài đặt, trạng thái dịch vụ; nút *Nạp lịch sử*, *Dựng lại Redis*, *Kiểm tra audit*, *Offline = online*, *Truy vết toàn bộ*, *Kiểm tra LLM*, *Soạn lại brief*, *Chấm brief*; truy vết một giao dịch; job gần đây | Admin, một số nút cho Risk Lead |
| **Cài đặt → Người dùng / Audit trail / Tài khoản / Giao diện** | quản lý tài khoản và vai trò; nhật ký audit có tìm kiếm và kiểm tra chuỗi băm; đổi mật khẩu; chế độ sáng / tối | theo vai trò |

Giao diện viết bằng React + Vite theo phong cách shadcn/ui, dùng Tailwind CSS, Radix UI, framer-motion, recharts và
lucide-react.

Thứ tự lần đầu: **Model → Duyệt** → **Cài đặt → Hệ thống → Nạp lịch sử** → **Simulator → Chạy thử** →
**Dashboard / Xử lý thủ công**. Bước duyệt cần tài khoản Risk Lead: Admin tạo ở Cài đặt → Người dùng hoặc tự đổi
vai trò của mình.

Phát triển giao diện không cần Docker: `cd frontend; npm install; npm run dev`, rồi mở http://localhost:5173.
Giao diện gọi API ở cổng 8000.

Tài khoản: mật khẩu băm bằng PBKDF2-SHA256; phiên đăng nhập lưu băm SHA-256 của token, trong bảng `app_users` và
`app_sessions`. Không có tự đăng ký và không có token tĩnh: Admin cấp tài khoản ở **Cài đặt → Người dùng** hoặc bằng
lệnh `create-user <tên> <analyst|risk_lead|admin> [--name "Họ tên"] [--password ...]`. Việc chạy lâu là **job nền**
trong tiến trình API, trạng thái lưu ở bảng `ops_jobs`.

Đổi LLM vẫn sửa `.env` rồi chạy lại `start.bat` để worker đọc lại cấu hình. Các lệnh dòng lệnh ở mục 4 vẫn dùng được
như cũ. Kiểm thử tải lớn nên chạy simulator bằng Python trên máy, vì simulator trên web chạy chung tiến trình với API.

Khóa và cổng: `.env` giữ `SOURCE_API_KEY` và mật khẩu của PostgreSQL, Redis, Grafana. API không khởi động khi
`SOURCE_API_KEY` là khóa mẫu `dev-source-key` hoặc ngắn hơn 32 ký tự. Cổng 8000, 8001, 5432, 6379, 9090, 3001 chỉ mở
trên chính máy này; máy khác trong mạng chỉ vào được giao diện web ở cổng 3000.

## 1. Thư mục

| Thư mục / file | Thành phần trong báo cáo |
| --- | --- |
| `fraudlens\common\pii.py` | Bảo vệ số thẻ bằng HMAC, bỏ thông tin định danh |
| `fraudlens\common\validation.py` | Kiểm tra dữ liệu đầu vào, FR-01 |
| `fraudlens\common\features.py` | **Một hàm tính feature** dùng chung cho huấn luyện và chạy thật |
| `fraudlens\common\routing.py` | Phân luồng fail-safe |
| `fraudlens\common\db.py` | PostgreSQL + audit có chuỗi băm |
| `fraudlens\common\registry.py` | Model registry + cấu hình ngưỡng có phiên bản |
| `fraudlens\ml\` | Huấn luyện XGBoost, hiệu chỉnh Platt, chọn ngưỡng theo năng lực review, duyệt, chạy test một lần |
| `fraudlens\scorer\app.py` | Scorer – tiến trình riêng |
| `fraudlens\api\` | API: làn nhanh, Redis, gọi Scorer có ngắt mạch, endpoint cho dashboard; `accounts.py` đăng nhập, cấp tài khoản; `ops.py` job nền như simulator và nạp lịch sử, trạng thái hệ thống, duyệt model |
| `start.ps1`, `start.bat` | Cài đặt, huấn luyện trong Docker và khởi động bằng một lệnh |
| `fraudlens\worker\` | LLM worker: outbox, BM25, gọi LLM, kiểm tra brief, brief mẫu |
| `fraudlens\monitor\` | Giám sát PSI và chất lượng trên nhãn trễ |
| `fraudlens\tools\` | Simulator, nạp lịch sử, lệnh quản trị: truy vết, kiểm tra audit, kiểm tra LLM |
| `frontend\` | Giao diện web React: đăng nhập, tổng quan, hàng đợi, hồ sơ, simulator, model, hệ thống, người dùng |
| `db\schema.sql` | Lược đồ cơ sở dữ liệu – nguồn duy nhất, chạy lại được; API áp dụng lại mỗi lần khởi động |
| `db\backup.sh`, `db\sync-password.sh` | Sao lưu PostgreSQL mỗi giờ; đồng bộ mật khẩu PostgreSQL với `.env` |
| `kb\playbook.md` | Playbook bản nháp, thay khi có playbook chính thức |
| `tests\` | Kiểm thử không cần cơ sở dữ liệu |

## 2. Yêu cầu máy tính

| | Tối thiểu | Khuyến nghị |
| --- | --- | --- |
| Hệ điều hành | Windows 10 bản 22H2 hoặc Windows 11, 64-bit | Windows 11 |
| CPU | 4 nhân | 6–8 nhân |
| RAM | 8 GB, huấn luyện với `--sample-cards 0.5` | 16 GB, huấn luyện toàn bộ dữ liệu |
| Đĩa trống | 10 GB | 15 GB |
| GPU | không cần | không cần |

Giới hạn bộ nhớ của các container: PostgreSQL 768 MB, Redis 512 MB, API 1 GB, Scorer 512 MB, worker và monitor mỗi
cái 384 MB, backup 256 MB, giao diện khoảng 50 MB. Bật thêm Prometheus và Grafana tốn thêm khoảng 0,8 GB.
Máy 8 GB nên đóng bớt trình duyệt và ứng dụng khác khi chạy.

> Trong cách chạy từng bước dưới đây, huấn luyện chạy **ngoài Docker** bằng Python trên máy để dùng hết CPU và RAM;
> các dịch vụ chạy **trong Docker**. Lệnh `python ...` chạy trên máy, lệnh `docker compose ...` điều khiển container;
> tất cả gõ trong cùng một cửa sổ PowerShell.

## 3. Cài phần mềm một lần

1. **Python 3.11**, bản 3.10–3.13 đều được: tải bản *Windows installer (64-bit)* ở python.org.
   Ở màn hình đầu của bộ cài, **tích ô "Add python.exe to PATH"** rồi chọn *Install Now*.
2. **Docker Desktop**: tải ở docker.com, cài với tùy chọn mặc định là WSL 2, khởi động lại máy nếu được yêu cầu.
   Mở Docker Desktop, chờ góc dưới bên trái báo **Engine running**. Vào *Settings → Resources*, cho Docker dùng ít nhất 4 GB RAM.
3. **Node.js**: không cần, vì giao diện React được build bên trong Docker.

Kiểm tra: mở PowerShell bằng Start → gõ `PowerShell` → Enter, rồi chạy

```powershell
python --version
docker --version
docker compose version
```

Cả ba phải in ra số phiên bản. Nếu `python` mở Microsoft Store, nghĩa là chưa tích "Add to PATH" – cài lại Python.

## 4. Chạy toàn bộ pipeline, từng bước

Ví dụ dưới đây giả sử dự án nằm ở `C:\Users\PC\GitHub\fraudlens`. Thay bằng đường dẫn thật.

### Bước 0 – Mở PowerShell tại thư mục dự án và đặt dữ liệu

```powershell
cd C:\Users\PC\GitHub\fraudlens
dir
```

Lệnh `dir` phải liệt kê `README.md`, `docker-compose.yml`, `requirements.txt` và các thư mục `fraudlens`, `frontend`, `data`...

Tải bộ *Credit Card Transactions Fraud Detection*, còn gọi là Sparkov, trên Kaggle: `kartik2112/fraud-detection`.
Giải nén và đặt hai file đúng vị trí dưới đây, không để trong thư mục con:

```
C:\Users\PC\GitHub\fraudlens\data\fraudTrain.csv
C:\Users\PC\GitHub\fraudlens\data\fraudTest.csv
```

> **Mọi lệnh từ đây trở đi chạy trong PowerShell đang đứng ở thư mục dự án.** Mở cửa sổ mới thì phải `cd` lại
> và kích hoạt lại môi trường Python ở bước 1.

### Bước 1 – Môi trường Python

Chỉ làm một lần:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

Nếu báo *"running scripts is disabled on this system"*, chạy lệnh sau, gõ `Y`, rồi kích hoạt lại:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.venv\Scripts\Activate.ps1
```

Kích hoạt thành công thì đầu dòng lệnh có **`(.venv)`**. Cài thư viện, mất 3–5 phút:

```powershell
pip install -r requirements.txt
```

Mỗi lần mở PowerShell mới: `cd C:\Users\PC\GitHub\fraudlens` rồi `.venv\Scripts\Activate.ps1`.

### Bước 2 – File cấu hình `.env`

Chỉ làm một lần:

```powershell
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```

Trong Notepad, điền chuỗi vừa in ra sau `HMAC_KEY=`. Chạy lại lệnh `python -c ...` để lấy một chuỗi mới cho từng
dòng `SOURCE_API_KEY=`, `POSTGRES_PASSWORD=`, `REDIS_PASSWORD=` và `GRAFANA_ADMIN_PASSWORD=`, rồi lưu bằng Ctrl+S và
đóng. Thiếu mật khẩu thì `docker compose` báo lỗi; `SOURCE_API_KEY` ngắn hơn 32 ký tự thì API không khởi động.

**Không đổi `HMAC_KEY` sau khi đã nạp dữ liệu**, vì lịch sử thẻ được gom theo mã băm. Lỡ đổi thì xem mục 6.

### Bước 3 – Kiểm thử nhanh, không cần cơ sở dữ liệu

```powershell
pytest -q
```

Dòng cuối phải là `... passed`, không có `failed`. Các test kiểm tra: feature không dùng dữ liệu tương lai,
offline = online, phân luồng an toàn khi lỗi, validator, ranh giới PII, kiểm tra brief, ngắt mạch,
model lưu ra và Scorer nạp lại cho cùng điểm.

### Bước 4 – Huấn luyện model

```powershell
# máy 16 GB: toàn bộ dữ liệu; mốc so sánh luật viết tay và Logistic Regression chạy mặc định
python -m fraudlens.ml.train

# máy 8 GB hoặc muốn thử nhanh: 50% số thẻ; hết RAM thì giảm xuống 0.3
python -m fraudlens.ml.train --sample-cards 0.5
```

Lần đầu chương trình đọc CSV, tối thiểu hóa dữ liệu, tính feature cho khoảng 1,85 triệu giao dịch rồi lưu cache vào
`data\cache\`; lần sau chỉ mất vài giây. Ước lượng trên laptop 4 nhân: 10–20 phút chuẩn bị dữ liệu lần đầu,
3–10 phút huấn luyện. Trong lúc chạy máy có thể chậm, đừng đóng cửa sổ.

Kết quả in ra Recall@1%, PR-AUC trên val_A và val_B, số đo phân luồng trên val_B và **tên phiên bản** dạng
`xgb-fs-v1-20261028...-abcd1234`. Model được ghi vào `registry\<phiên bản>\` nhưng **chưa được dùng** cho tới khi Risk Lead duyệt.

Tùy chọn hữu ích:

| Tùy chọn | Ý nghĩa |
| --- | --- |
| `--review-frac 0.01` | Ngân sách review 1%, theo benchmark đề bài |
| `--capacity-per-day 900` | Năng lực review tính bằng số hồ sơ mỗi ngày thay cho phần trăm; xem mục 5.4 báo cáo |
| `--high-precision 0.8` | Precision tối thiểu của nhóm HIGH |
| `--n-jobs 4` | Số luồng CPU khi huấn luyện |
| `--monotone` | Ràng buộc đơn điệu: điểm không giảm khi `amt_ratio_30d`, `amt_zscore_30d`, `n_txn_1h`, `n_txn_24h` tăng |
| `--no-baselines` | Bỏ mốc so sánh: nhanh hơn, nhưng release gate ở bước 5 sẽ chặn phiên bản này |

Trên val_B, `manifest.json` ghi đủ bộ số đo trong `metrics.val_b_report`: Recall/Precision/FP/bỏ sót @1%, PR-AUC,
confusion matrix và F1 tại `t_medium`/`t_high`, Brier/ECE/bảng reliability, khoảng tin cậy bootstrap của recall@1%,
recall theo slice kèm CI 95%. Các slice gồm thẻ ít lịch sử, online/offline, đêm/ngày, khoảng số tiền và bang. Hai mốc
so sánh có cùng bộ số đo trong `metrics.baselines_val_b_report`, với ngưỡng cũng chọn trên val_A. Behavioral test nằm
ở `behavior`: invariance khi đổi mã giao dịch hoặc tên merchant; directional khi số tiền ×3 hoặc thêm 5 giao dịch
trong 1 giờ; MFT yêu cầu giao dịch "rõ ràng" phải vào MEDIUM/HIGH.

### Bước 5 – Risk Lead duyệt ngưỡng và kích hoạt model

```powershell
python -m fraudlens.ml.approve --list
python -m fraudlens.ml.approve --version <phiên bản vừa in ra> --by "Ten Risk Lead"
```

Trước khi duyệt, **release gate** ở `fraudlens\ml\gates.py` tự kiểm tra trên val_B và **từ chối** nếu có một trong
các điều sau:

- recall@1% không vượt baseline luật và LR;
- `workload_ratio` > 1,2;
- recall của slice trọng yếu < 0,6. Slice trọng yếu gồm thẻ ít lịch sử, online và đêm; slice có dưới 20 ca gian lận
  chỉ báo cáo, không chặn;
- behavioral test không đạt. Với directional, tối đa 5% giao dịch đang bị gắn cờ được phép bị nhiễu đẩy xuống LOW;
- chưa chạy baseline.

`--list` hiện kết quả gate của từng phiên bản. Risk Lead vẫn duyệt được bằng `--override "lý do"`; lý do và danh sách
vi phạm lưu trong `routing_config.json`. Đổi ngưỡng gate: `--max-workload`, `--slice-floor`.

Lệnh này ghi người duyệt vào `routing_config.json` và tạo `registry\ACTIVE`; trên web thì bấm *Duyệt và kích hoạt* ở
trang **Model**. Scorer và API tự phát hiện `ACTIVE` đổi và nạp lại trong khoảng 2 giây, nên duyệt trước hay sau khi
khởi động Docker đều được. Khi chưa có model được duyệt, Scorer trả 503 và API từ chối dùng cấu hình chưa duyệt: mọi
giao dịch thành UNSCORED, đúng nguyên tắc an toàn khi lỗi.

### Bước 6 – Khởi động hệ thống

Mở Docker Desktop, chờ **Engine running**, rồi:

```powershell
docker compose up -d --build
docker compose ps
```

Lần build đầu mất 5–15 phút. `docker compose ps` phải thấy `postgres`, `redis`, `scorer`, `api`, `worker`, `monitor`,
`backup`, `frontend` ở trạng thái `running`; postgres và redis kèm `healthy`.

Kiểm tra bằng trình duyệt: http://localhost:8000/health và http://localhost:8001/health phải trả về JSON có `"ok"`.
Service nào không chạy thì xem log, ví dụ `docker compose logs api --tail 50`.

Đổi `POSTGRES_PASSWORD` khi PostgreSQL đã có dữ liệu thì khởi động bằng `.\start.ps1` thay cho lệnh trên. Mật khẩu
trong `.env` chỉ được áp dụng lúc tạo cơ sở dữ liệu lần đầu; script đồng bộ lại mật khẩu trước khi các dịch vụ kết nối.

### Bước 7 – Nạp lịch sử 30 ngày trước thời điểm phát lại

Simulator phát lại `fraudTest.csv`, bắt đầu từ 21/06/2020. Để feature của những giao dịch đầu tiên đúng, nạp 30 ngày
cuối của `fraudTrain.csv` làm lịch sử. Lệnh chạy bằng Python trên máy và kết nối vào PostgreSQL, Redis trong Docker:

```powershell
python -m fraudlens.tools.seed_history --csv data/fraudTrain.csv --days 30
```

Kết quả đúng: nạp khoảng 84 nghìn giao dịch và dựng Redis với số bản ghi tương đương.

> Nếu trước đây bạn dùng bản cũ và thấy dòng "nạp 1,296,675 giao dịch" do lỗi lọc ngày với pandas 3, xóa phần thừa bằng:
> `docker compose exec postgres psql -U fraudlens -d fraudlens -c "DELETE FROM transactions WHERE status='SEED' AND event_ts < (SELECT max(event_ts) FROM transactions WHERE status='SEED') - 30*86400;"`

### Bước 8 – Phát lại giao dịch

```powershell
# chạy thử: 2.000 giao dịch, 20 giao dịch/giây, 2% payload lỗi, nhãn trễ 7 ngày; khoảng 2 phút
python -m fraudlens.tools.simulator --limit 2000 --tps 20

# chạy tiếp phần sau của file; khoảng 7 phút
python -m fraudlens.tools.simulator --offset 2000 --limit 20000 --tps 50
```

Cuối mỗi lần chạy, simulator in độ trễ p50/p95/p99, số giao dịch theo luồng và số payload lỗi đã tiêm.
Kết quả đúng: số giao dịch UNSCORED bằng số lỗi tiêm vào trừ lỗi `duplicate`, vì bản gửi trùng nhận lại kết quả cũ;
không có giao dịch lỗi nào thành LOW.

**Nhãn trễ.** Nhãn `is_fraud` chỉ được gửi khi luồng đã đi qua thời điểm giao dịch + 7 ngày. Một lần chạy 2.000 giao
dịch chỉ phủ chưa tới 1 ngày của bộ dữ liệu, nên phần lớn nhãn do các **lần chạy sau** gửi: mỗi lần chạy tính lại từ
file CSV những nhãn còn nợ của các dòng trước `--offset` và in dòng "Nhãn trễ: đã gửi … còn … chưa tới hạn"; phát hết
file thì gửi nốt. Recall trên nhãn trễ vì vậy chỉ có sau khi đã phát lại hơn 7 ngày dữ liệu, tức khoảng 19.000 giao
dịch. Nhãn đã gửi thì không bị ghi đè: gửi lại nhãn khác cho cùng giao dịch chỉ để lại dòng audit `LABEL_CONFLICT`.

Dữ liệu đã phát lại bằng bản cũ thì gửi bù nhãn một lần, vì bản đó bỏ mất nhãn chưa tới hạn:

```powershell
python -m fraudlens.tools.simulator --offset <offset chạy tiếp> --limit 2000 --label-backfill
```

Trên web: bật "Gửi bù nhãn cũ" ở khung Tùy chỉnh của trang Simulator.

### Bước 9 – Làm việc trên dashboard

Mở http://localhost:3000 và **đăng nhập** bằng tài khoản được cấp: Fraud Analyst, Risk Lead hoặc Admin. Admin tạo
tài khoản, đổi vai trò, khóa hoặc đặt lại mật khẩu ở **Cài đặt → Người dùng**; mỗi người tự đổi mật khẩu ở
**Cài đặt → Tài khoản**. Xem danh sách tài khoản từ dòng lệnh: `python -m fraudlens.tools.admin list-users`.

Hàng đợi xếp HIGH → MEDIUM → UNSCORED, trong mỗi mức theo điểm rồi số tiền. Mở hồ sơ để xem giao dịch, điểm, ngưỡng,
yếu tố ảnh hưởng, Case Brief; ghi nhận định, điều tra thêm, chuyển cấp hoặc đóng. Đóng hồ sơ bắt buộc có nhận định.

- Hồ sơ **đã chuyển cấp** thuộc về Risk Lead cho tới khi đóng: chuyên viên chỉ còn ghi thêm nhận định, không đổi trạng
  thái hay đóng được, kể cả khi Risk Lead đã chuyển nó sang "Đang điều tra".
- Hồ sơ của **payload lỗi** không có số tiền hay thẻ để xem, nên có thêm nút "Lỗi dữ liệu – không kết luận được",
  ứng với `CLOSED_INVALID`, để không phải ép chọn gian lận hay hợp lệ.

### Bước 10 – Bật LLM soạn Case Brief

Không cấu hình LLM thì worker dùng **brief dạng mẫu**, mọi bước khác vẫn chạy đủ. Hồ sơ **UNSCORED luôn dùng brief
mẫu** vì không có điểm để giải thích; đây là thiết kế, không phải lỗi. Code gọi được mọi nhà cung cấp có API tương
thích OpenAI, nên đổi LLM chỉ cần sửa vài dòng trong `.env`. Mặc định là **Qwen chạy trên máy bằng Ollama**, tức
Cách A. Muốn dùng nhà cung cấp khác thì chọn **một** trong các cách còn lại.

**Cách A – Qwen chạy trên máy bằng Ollama.** Mặc định; miễn phí, không giới hạn lượt gọi, dữ liệu không rời máy.

1. Tải và cài Ollama for Windows ở ollama.com; cài xong Ollama tự chạy nền.
2. `ollama pull qwen2.5:7b`: tải khoảng 4,7 GB, cần khoảng 6 GB RAM trống. Máy 8 GB RAM dùng `qwen2.5:3b`: nhanh gấp
   đôi nhưng brief hay bị bộ kiểm tra loại hơn.
3. Trong `.env`, đây đã là mặc định của `.env.example`:
   ```
   LLM_BASE_URL=http://host.docker.internal:11434/v1
   LLM_API_KEY=ollama
   LLM_MODEL=qwen2.5:7b
   LLM_TIMEOUT_S=180
   LLM_MIN_INTERVAL_S=0
   ```
   `LLM_API_KEY` chỉ cần khác rỗng; để trống là tắt LLM. Lệnh kiểm tra chạy trên máy, ngoài Docker, tự đổi
   `host.docker.internal` thành `localhost`, không phải sửa `.env`. Chạy trên CPU nên mỗi brief mất cỡ nửa phút đến
   một phút. Việc này không ảnh hưởng chấm điểm hay phân luồng vì brief soạn ở làn chậm; brief chỉ hiện ra muộn hơn.
   Dùng `qwen3:4b` hay `qwen3:8b` cũng được: khối `<think>…</think>` model trả kèm được tự bỏ trước khi kiểm tra brief.
4. Máy chỉ có GPU tích hợp như AMD Radeon 7xxM hay Intel Arc: Ollama mặc định bỏ qua GPU này và chạy CPU, `ollama ps`
   ghi `100% CPU`. Bật bằng `setx OLLAMA_IGPU_ENABLE 1`, thoát Ollama ở khay hệ thống rồi mở lại; `ollama ps` phải ghi
   `100% GPU`. Đo trên Ryzen 7 8845HS với Radeon 780M: khoảng 47 giây mỗi brief thay vì 93 giây, và không chiếm CPU
   của API.

**Cách B – Qwen trên Alibaba Cloud Model Studio.** Chạy trên cloud, nhanh; trả phí sau hạn mức miễn phí cho tài khoản mới.

1. Đăng ký Alibaba Cloud, mở **Model Studio** ở vùng Singapore, tạo API key.
2. Trong `.env`:
   ```
   LLM_BASE_URL=https://dashscope-intl.aliyuncs.com/compatible-mode/v1
   LLM_API_KEY=<key Model Studio, dạng sk-...>
   LLM_MODEL=qwen-plus
   LLM_TIMEOUT_S=20
   LLM_MIN_INTERVAL_S=1
   ```
   `qwen-flash` rẻ và nhanh hơn, `qwen-max` viết tốt hơn nhưng đắt và chậm hơn. Key gắn với vùng: key tạo ở vùng
   Bắc Kinh thì dùng `https://dashscope.aliyuncs.com/compatible-mode/v1`; sai vùng sẽ báo lỗi 401. Khi gọi DashScope,
   code tự gửi `enable_thinking=false`, vì Qwen3 bắt buộc tắt chế độ suy nghĩ khi không streaming.

**Cách C – Groq.** Chạy trên cloud, miễn phí có giới hạn theo ngày, chất lượng tốt hơn.

1. Đăng ký ở console.groq.com, tạo API key, xem hạn mức ở trang Limits.
2. Trong `.env`:
   ```
   LLM_BASE_URL=https://api.groq.com/openai/v1
   LLM_API_KEY=<key Groq>
   LLM_MODEL=openai/gpt-oss-120b
   LLM_TIMEOUT_S=20
   LLM_MIN_INTERVAL_S=20
   ```

**Cách D – Gemini Flash-Lite trên Google AI Studio.**

1. Tạo API key ở Google AI Studio.
2. Trong `.env`:
   ```
   LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
   LLM_API_KEY=<key Gemini>
   LLM_MODEL=gemini-3.5-flash-lite
   LLM_TIMEOUT_S=20
   LLM_MIN_INTERVAL_S=4
   ```
   Lỗi 404 nghĩa là key không được dùng tên model đó – xem tên đúng bằng lệnh `list-models` bên dưới.

**Sau khi sửa `.env`, với mọi cách:**

```powershell
python -m fraudlens.tools.admin list-models --all     # tên model mà key và nhà cung cấp này cho dùng, lọc theo họ của LLM_MODEL
python -m fraudlens.tools.admin test-llm              # phải in "OK"
python -m fraudlens.tools.admin test-brief            # soạn thử 1 brief, phải ra "brief_source": "llm"
docker compose up -d --force-recreate worker          # worker đọc lại .env
python -m fraudlens.tools.admin regen-briefs          # soạn lại brief cho hồ sơ MEDIUM/HIGH đang mở
docker compose logs worker -f                         # thấy "brief llm" là được; Ctrl+C để thoát
```

Ý nghĩa lỗi của `test-llm`: `HTTP 400/401/403` sai key · `HTTP 404` sai tên model · `HTTP 429` hết hạn mức, đợi rồi
thử lại · `ConnectError` sai `LLM_BASE_URL` hoặc Ollama chưa chạy · `ReadTimeout` model chạy quá chậm: tăng
`LLM_TIMEOUT_S` hoặc dùng model nhỏ hơn. Nếu `test-brief` ra `fallback`, mục `guardrail.rejections` ghi lý do brief bị
bộ kiểm tra loại; dashboard cũng hiện lý do này dưới brief.

### Bước 11 – Giám sát

```powershell
docker compose --profile monitoring up -d
```

- Grafana: http://localhost:3001, đăng nhập `admin` với mật khẩu `GRAFANA_ADMIN_PASSWORD` trong `.env`. Vào
  *Dashboards → FraudLens* để xem độ trễ p50/p95, giao dịch theo luồng, trạng thái chấm điểm, PSI theo feature,
  hồ sơ đang mở, brief theo nguồn, precision/recall trên nhãn trễ.
- Prometheus: http://localhost:9090.
- Service `monitor` tính PSI và chất lượng trên nhãn trễ mỗi 5 phút, ghi vào bảng `monitor_metrics`. PSI so 1 ngày gần
  nhất với lúc huấn luyện; 0,1 là cảnh báo, 0,2 là phải hành động. Tính ngay một lần:
  ```powershell
  docker compose exec monitor python -m fraudlens.monitor.main --once
  ```
- Ngoài PSI của feature, monitor theo dõi:
  - PSI của **phân bố điểm**;
  - tỉ lệ HIGH/MEDIUM so với kỳ vọng trên val_B: lệch 1,5 lần là WARN, 2 lần là ALERT;
  - tỉ lệ UNSCORED và INVALID trên `MONITOR_RATE_WINDOW` quyết định gần nhất: 3% là WARN, 10% là ALERT;
  - recall MEDIUM+HIGH và recall@năng lực review trên nhãn trễ, **chỉ khi có ít nhất `MIN_LABEL_FRAUDS` ca gian lận**;
    ít hơn thì ghi `labels_insufficient`.
- Mỗi cảnh báo có **người chịu trách nhiệm và việc cần làm**, khai báo ở `ALERT_PLAYBOOK` trong
  `fraudlens\monitor\main.py`. Hai thông tin này ghi vào cột `owner`, `action` của `monitor_metrics` và trả về ở
  `/v1/stats`; với cơ sở dữ liệu cũ, monitor tự thêm hai cột này.

### Bước 12 – Kiểm thử các tình huống lỗi

Các tình huống dưới đây chứng minh các yêu cầu chất lượng.

| Tình huống | Lệnh | Kết quả đúng |
| --- | --- | --- |
| Dữ liệu lỗi | simulator mặc định tiêm 2% payload lỗi | Hồ sơ UNSCORED, không có giao dịch lỗi nào thành LOW |
| Giá trị cực lớn | gửi giao dịch có `city_pop` là `"infinity"`, `"1e400"` hoặc `1e30` | Mã lỗi `BAD_TYPE:city_pop` hoặc `OUT_OF_RANGE:city_pop`, hồ sơ UNSCORED; API không trả lỗi 500 |
| Scorer chết | `docker compose stop scorer` rồi `python -m fraudlens.tools.simulator --offset 25000 --limit 200 --fault-rate 0` | Giao dịch thành UNSCORED, API vẫn trả lời nhanh nhờ ngắt mạch. Khôi phục: `docker compose start scorer` |
| LLM lỗi | đặt `LLM_API_KEY` sai, `docker compose up -d --force-recreate worker` | Brief dạng mẫu; điểm và phân luồng không đổi |
| Worker chết giữa chừng | `docker compose kill worker`, đợi một lúc, `docker compose start worker` | Không mất hồ sơ: job quay lại hàng đợi sau `JOB_STALE_S` giây |
| Redis mất dữ liệu | `docker compose exec redis redis-cli FLUSHALL` rồi `python -m fraudlens.tools.admin rebuild-redis` | Lịch sử thẻ dựng lại từ PostgreSQL |
| PostgreSQL dừng | `docker compose stop postgres` rồi chạy simulator vài giao dịch | API trả HTTP 503, không có kết quả nào bị trả mà không lưu. Khôi phục: `docker compose start postgres` |
| Truy vết | `python -m fraudlens.tools.admin trace <trans_num>`, lấy mã trên dashboard | Đủ chuỗi: giao dịch → điểm, model → ngưỡng → hồ sơ → brief → thao tác → audit |
| Kiểm tra audit | `python -m fraudlens.tools.admin verify-audit` | Chuỗi băm hợp lệ; sửa trực tiếp bảng audit bị trigger chặn |
| Dữ liệu "cùng schema, khác nghĩa" | gửi giao dịch có category lạ, `dob` sau ngày giao dịch, hoặc thời gian lệch xa luồng | Mã lỗi `UNKNOWN:category`, `OUT_OF_RANGE:dob`, `STALE:event_ts`/`FUTURE:event_ts` → hồ sơ UNSCORED, đếm ở `api_validation_errors_total` |
| Lệch feature offline/online | `python -m fraudlens.tools.admin check-parity 20000` | `KHỚP`; nếu lệch, in số giao dịch lệch theo từng feature |

Ba tình huống lỗi dịch vụ chạy và tự kiểm được bằng một lệnh khi stack đang chạy: Scorer tắt, LLM timeout, tăng tải.
Kết quả ghi vào `chaos_report.json`, thoát mã 1 nếu có kiểm tra không đạt. Công cụ luôn bật lại scorer và worker khi xong:

```powershell
python -m fraudlens.tools.chaos                 # cả 3 kịch bản; hoặc: python -m fraudlens.tools.chaos scorer llm
```

Giao dịch hợp lệ bị UNSCORED trong lúc dịch vụ lỗi, kể cả do các kiểm thử trên, chấm lại được bằng lệnh dưới. Ra LOW
thì hồ sơ đóng thành `CLOSED_RESCORED`, đứng tên Risk Lead chạy lệnh; ra MEDIUM/HIGH thì hồ sơ vẫn mở và được soạn
brief mới. Trên web, Risk Lead dùng nút **Chấm lại hồ sơ bị lỡ** ở trang Xử lý thủ công:

```powershell
python -m fraudlens.tools.admin rescore-unscored --by risklead --dry-run   # chấm thử, không ghi gì
python -m fraudlens.tools.admin rescore-unscored --by risklead
```

### Bước 13 – Kiểm thử tải ở cao điểm Mức 2: 200 giao dịch/giây

1. `notepad .env`, đổi `API_WORKERS=2` thành `API_WORKERS=4`, lưu.
2. Chạy:
   ```powershell
   docker compose up -d api
   python -m fraudlens.tools.simulator --offset 30000 --limit 20000 --tps 200 --threads 16 --fault-rate 0
   ```

Sau khi chạy tải, kiểm tra feature lịch sử online có khớp offline không, vì giao dịch cùng thẻ nếu bị xử lý song song
sẽ làm `n_txn_1h`/`n_txn_24h` bị đếm thiếu: `python -m fraudlens.tools.admin check-parity 20000`. API khóa theo thẻ
trong Redis, cấu hình bằng `CARD_LOCK_TTL_S` và `CARD_LOCK_WAIT_S`, thời gian chờ đo ở `api_card_lock_wait_seconds`.
Simulator gửi giao dịch cùng thẻ qua cùng một luồng, nên kết quả phải là `KHỚP`.

So sánh số giao dịch/giây thực tế và p95 in ra với yêu cầu p95 ≤ 500 ms. Simulator chạy cùng máy nên cũng chiếm CPU;
kết quả trên laptop là mức sàn. Với nhiều tiến trình API, số đo Prometheus của API được tính riêng theo từng tiến trình.

### Bước 14 – Chạy test set một lần, chỉ khi đã chốt model

```powershell
python -m fraudlens.ml.final_test --version <phiên bản ACTIVE>
```

Ghi `registry\<phiên bản>\test_results.json` và tạo `TEST_RUN.lock`; chạy lại sẽ bị từ chối.
Test **luôn là toàn bộ `fraudTest.csv`**, kể cả khi model huấn luyện với `--sample-cards`. Mốc luật và LR chạy trên
**cùng test set**, ngưỡng của mốc chọn trên val_A; K tính đúng chính sách lúc chọn ngưỡng, theo `--capacity-per-day`
hoặc `--review-frac`. Kết quả gồm bảng `comparison` với recall/precision/FP/bỏ sót @1% kèm CI 95%, PR-AUC, F1,
workload; và chi tiết confusion matrix, Brier/ECE, slice cho model và từng mốc.

### Bước 15 – Đánh giá LLM và giá trị sản phẩm

```powershell
python -m fraudlens.tools.admin eval-briefs 200 --export briefs_eval.csv   # tỉ lệ nhận định có căn cứ, mục tiêu ≥ 90%
python -m fraudlens.tools.admin product-metrics                            # thời gian xử lý, tỉ lệ brief hữu ích, kết luận của chuyên viên so với nhãn trễ
```

- `eval-briefs` chấm từng nhận định summary và risk_signals của brief đã lưu: có trường căn cứ hợp lệ, mọi con số có
  trong dữ liệu, không trái dữ liệu, ví dụ nói "merchant mới" khi `is_new_merchant_30d = 0`, và không có cụm từ cấm.
  File CSV có cột `human_grounded` để người chấm đối chiếu với rubric tự động.
- Độ phủ truy xuất playbook, tức mỗi tín hiệu kéo đúng mục PB vào top-k, được kiểm trong `pytest`.
- Dashboard ghi mỗi lần mở hồ sơ thành thao tác `VIEW` và có nút "Hữu ích / Không hữu ích" dưới brief.
  `product-metrics` tính thời gian từ lần mở đầu tiên tới lúc đóng, chia theo loại brief chuyên viên thấy khi mở:
  llm, fallback hoặc chưa có.
- Muốn so sánh có và không có brief sạch hơn: đặt `BRIEF_HOLDOUT_FRAC=0.2` trong `.env`. Khi đó 20% hồ sơ, chọn cố định
  theo mã hồ sơ, không hiển thị brief; `product-metrics` báo thêm `handling_time_by_arm`.

## 5. Đổi model, đổi ngưỡng, quay lui

```powershell
python -m fraudlens.ml.train ...                                  # tạo phiên bản mới
python -m fraudlens.ml.approve --version <mới> --by "Risk Lead"   # dùng <cũ> để quay lui; trên web dùng trang Model
```

Scorer và API tự nạp model và ngưỡng mới trong khoảng 2 giây, không cần `docker compose restart scorer api`. Danh sách
category hợp lệ được nạp lại cùng lúc theo model mới.

API kiểm tra phiên bản model mà Scorer trả về phải khớp với cấu hình ngưỡng đã duyệt; nếu lệch, giao dịch thành UNSCORED.

## 6. Tắt, bật lại, làm lại từ đầu

| Muốn | Lệnh |
| --- | --- |
| Tắt hệ thống, giữ dữ liệu | `docker compose down` |
| Bật lại lần sau | Mở Docker Desktop → PowerShell: `cd <thư mục dự án>`, `.venv\Scripts\Activate.ps1`, `docker compose up -d` |
| Đổi mật khẩu PostgreSQL | Sửa `POSTGRES_PASSWORD` trong `.env` rồi chạy `.\start.ps1` |
| Xóa sạch dữ liệu và làm lại, ví dụ sau khi đổi `HMAC_KEY` | `docker compose down -v`, `docker compose up -d --build`, rồi làm lại từ bước 7 |
| Áp dụng code mới sau khi chép đè file | `docker compose up -d --build` |

## 7. Sự cố thường gặp trên Windows

| Hiện tượng | Nguyên nhân / cách xử lý |
| --- | --- |
| `python` mở Microsoft Store | Chưa tích "Add python.exe to PATH" khi cài – cài lại Python |
| `running scripts is disabled` khi kích hoạt `.venv` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `ModuleNotFoundError: fraudlens` | Không đứng ở thư mục dự án hoặc chưa kích hoạt `.venv` |
| `docker: error during connect` | Docker Desktop chưa mở hoặc chưa báo *Engine running* |
| `port is already allocated` ở cổng 5432, 6379, 8000 hoặc 3000 | Máy đã có PostgreSQL, Redis hoặc ứng dụng khác dùng cổng đó: tắt trong `services.msc`, hoặc đổi cổng trong `docker-compose.yml` |
| `docker compose` báo `đặt POSTGRES_PASSWORD trong .env` | `.env` thiếu mật khẩu hạ tầng: chạy `.\start.ps1` để script tự sinh, hoặc điền theo bước 2 |
| API thoát ngay, log báo `SOURCE_API_KEY` | Khóa nguồn là khóa mẫu `dev-source-key` hoặc ngắn hơn 32 ký tự: đặt chuỗi ngẫu nhiên trong `.env`, hoặc chạy `.\start.ps1` |
| Dịch vụ báo `password authentication failed` | Đã đổi `POSTGRES_PASSWORD` mà chưa đồng bộ vào cơ sở dữ liệu: chạy `.\start.ps1` |
| `HMAC_KEY chưa đặt` | Chưa tạo `.env` hoặc khóa ngắn hơn 16 ký tự |
| `FileNotFoundError ... fraudTrain.csv` | CSV không nằm đúng `data\fraudTrain.csv` / `data\fraudTest.csv` |
| Huấn luyện hết RAM / máy treo | Dùng `--sample-cards 0.3` hoặc `0.5`; đóng bớt ứng dụng |
| Scorer khởi động lại liên tục | Chưa có `registry\ACTIVE` – làm bước 4 và 5 trước khi `docker compose up` |
| Mọi giao dịch đều UNSCORED | Xem `docker compose logs api` và `docker compose logs scorer`: chưa duyệt ngưỡng, Scorer chưa chạy, hoặc model khác cấu hình |
| Brief luôn là dạng mẫu | Chạy `python -m fraudlens.tools.admin test-llm` và `test-brief` theo bước 10; xem `docker compose logs worker` |
| Không đăng nhập được / quên mật khẩu | Admin đặt lại mật khẩu ở Cài đặt → Người dùng; chưa có tài khoản nào thì chạy `create-user` ở mục 0 |

## 8. Hạn chế

- Đăng nhập bằng tài khoản nội bộ lưu trong PostgreSQL; chưa nối SSO/LDAP của công ty. Muốn nối thì chỉ cần thay
  `fraudlens\api\auth.py`.
- Chuỗi băm audit dùng SHA-256 không có khóa bí mật và chưa neo hash cuối ra ngoài cơ sở dữ liệu; ứng dụng kết nối
  bằng tài khoản chủ sở hữu cơ sở dữ liệu. Người có quyền vào cơ sở dữ liệu vì vậy có thể viết lại cả chuỗi mà
  `verify-audit` vẫn báo hợp lệ. Bản vận hành thật cần tài khoản riêng chỉ được INSERT/SELECT, băm bằng HMAC có khóa
  và định kỳ xuất hash cuối ra ngoài.
- Cảnh báo giám sát chỉ hiện trên dashboard và Grafana, chưa gửi đi email hay kênh chat nào.

## 9. Tái lập kết quả

Các lệnh dưới đây tạo lại số liệu trong báo cáo, từ một máy chưa có gì.

**1. Lấy mã nguồn và dữ liệu**

```powershell
git clone https://github.com/gwncmh/FraudsLen.git
cd FraudsLen
```

Đặt hai file CSV của Kaggle vào `data\`, rồi làm bước 1 và 2 ở mục 4 để tạo môi trường Python và file `.env`.
Kiểm tra đúng bộ dữ liệu bằng `Get-FileHash data\*.csv`:

| File | SHA-256 |
| --- | --- |
| `fraudTrain.csv` | `fd7139200dbfcbed0b6742bbe05a4f1abce532c4fef20918228a651647a3e75d` |
| `fraudTest.csv` | `12d553ab19440c752d2531ee1af44bb64f12cc3d3839f1649f19e81c230545f0` |

**2. Huấn luyện, duyệt và chạy test set**

```powershell
python -m fraudlens.ml.train                                              # toàn bộ dữ liệu, tham số mặc định
python -m fraudlens.ml.approve --version <phiên bản> --by "Ten Risk Lead"
python -m fraudlens.ml.final_test --version <phiên bản>                   # mỗi phiên bản chỉ chạy được một lần
```

**3. Đo độ trễ và thử lỗi dịch vụ.** Cần Docker Desktop đang chạy.

```powershell
docker compose up -d --build
python -m fraudlens.tools.seed_history --csv data/fraudTrain.csv --days 30
python -m fraudlens.tools.simulator --limit 5000 --tps 20                 # ghi replay_report.json
python -m fraudlens.tools.chaos                                           # ghi chaos_report.json
```

**4. Kiểm thử, chất lượng brief và báo cáo**

```powershell
pytest -q
python -m fraudlens.tools.admin eval-briefs --import briefs_eval.csv      # tính lại từ file người đã chấm
python -m fraudlens.tools.admin report --version <phiên bản> --replay replay_report.json --db
```

Lệnh cuối ghi bảng số liệu và biểu đồ vào `reports\<phiên bản>\`.

**Kết quả nhóm đã đo** với model `xgb-fs-v1-20261113141541-923b3273`:

| Chỉ số | Kết quả | Lấy từ |
| --- | --- | --- |
| Recall@1% trên test | 98,6%; luật 46,5%, Logistic Regression 79,9%, Decision Tree 84,6% | `final_test` |
| PR-AUC trên test | 0,970 | `final_test` |
| Độ trễ p95 phía server, 20 giao dịch/giây | 69 ms | `simulator` |
| Thông lượng khi đặt tải 200 giao dịch/giây | trung vị 3 lần đo: 172 giao dịch/giây, dao động 159–199; p95 trung vị 159 ms, dao động 81–199. Cấu hình `API_WORKERS=4`, tạm dừng `worker`; `load_report.json` chỉ lưu lần đo cuối | `chaos load --load-threads 32` |
| Nhận định trong brief có căn cứ, theo người chấm | 457/459 = 99,6%, brief của Gemini 3.5 Flash-Lite | `eval-briefs` |
| Kiểm thử tự động | 248 đạt, 2 bỏ qua | `pytest` |

Seed đã cố định: 42 khi huấn luyện, 7 ở simulator. Kết quả model có thể lệch nhẹ nếu khác phiên bản thư viện hoặc
số luồng CPU; nhóm dùng XGBoost 3.1.3, scikit-learn 1.9.1 và pandas 3.1. Độ trễ và thông lượng phụ thuộc vào máy.
