---
title: Smart Schedule CT
emoji: 📅
colorFrom: teal
colorTo: indigo
sdk: docker
app_port: 8501
---
# Smart Schedule CT

Ứng dụng lập lịch tuần. Người dùng nhập công việc và sự kiện cố định, xem lịch đề xuất và chọn cách xử lý khi một công việc chưa xếp được.

Link render nhóm: https://smart-schedule-ct-1.onrender.com/
## Cấu trúc thư mục gốc

```text
.
├── apps/
│   └── web/                   # React, TypeScript, Vite và FullCalendar
├── database/
│   └── schema.sql             # Lược đồ MySQL/TiDB Cloud
├── src/
│   ├── backend/               # FastAPI, phiên đăng nhập, đồng bộ DB và lưu trữ
│   ├── conflict_resolver/     # Lập lịch, phân tích xung đột và xem trước phương án
│   ├── schedule_input/        # Nhập CSV/biểu mẫu/OCR ảnh lịch và tạo InputSnapshot
│   ├── schedule_preparation/  # Chuẩn hóa dữ liệu tuần, kiểm tra sức chứa, chia việc
│   ├── scheduling_algorithm/  # Xếp lịch bằng OR-Tools CP-SAT
│   └── user_portal/           # Tài khoản người dùng, lịch sử và đánh giá
├── tests/                     # Kiểm thử nhập liệu, API và tích hợp
├── examples/                  # JSON mẫu cho các lệnh chạy riêng
├── scripts/                   # Công cụ chẩn đoán
├── docs/                      # Hướng dẫn và hợp đồng dữ liệu
├── Dockerfile                 # Đóng gói giao diện React + Python 3.12 + OCR
├── docker-compose.yml         # Chạy dịch vụ web (cổng 8501) và MySQL tùy chọn
├── pyproject.toml             # Khai báo gói Python và nhóm thư viện [ocr]
├── requirements.txt           # Danh sách thư viện Python cốt lõi
└── .env.example               # Mẫu biến môi trường (AI, DB, mật khẩu admin)
```

## Luồng xử lý

1. `schedule_input` kiểm tra dữ liệu đã nhập và xuất `InputSnapshot` dạng JSON.
2. `conflict_resolver/planning.py` nhận snapshot, gọi `schedule_preparation` để chuẩn hóa mốc thời gian và tạo `ConflictContext`.
3. `conflict_resolver/scheduler.py` chuyển ngữ cảnh thành đầu vào của bộ giải CP-SAT. Khi còn việc chưa xếp được, `conflict_resolver/strategies/options.py` thử các điều chỉnh và kiểm tra lại với bộ xếp lịch trước khi tạo bản xem trước.

## Điểm mở rộng

| Khi cần | Bắt đầu từ |
| --- | --- |
| Đổi định dạng CSV | [`schedule_input/infrastructure/io.py`](src/schedule_input/infrastructure/io.py) |
| Thêm mục tiêu tối ưu, chẳng hạn ưu tiên hoàn thành sớm | [`scheduling_algorithm/core_algorithm/criteria.py`](src/scheduling_algorithm/core_algorithm/criteria.py), sau đó đặt trọng số trong `config.objective` khi chạy CLI hoặc trong [`CoreScheduler`](src/conflict_resolver/scheduler.py) khi chạy từ giao diện |
| Thêm phương án xử lý xung đột | [`conflict_resolver/strategies/options.py`](src/conflict_resolver/strategies/options.py) và chỗ gọi phương án trong [`resolver.py`](src/conflict_resolver/resolver.py) |

## Hướng dẫn cài đặt và chạy

Ứng dụng hỗ trợ 3 cách chạy sau; cả 3 cách đều phục vụ cùng một phiên bản giao diện React và API FastAPI tại `/app/` (cổng `8501`).

### Cách 1: Chạy trên GitHub Codespaces

Cài đặt môi trường (Python 3.12 cho OCR + Node 24 cho frontend) và build lần đầu:

```bash
sudo apt-get update && sudo apt-get install -y python3.12-venv libgl1 libglib2.0-0 libgomp1
python3.12 -m venv .venv
.venv/bin/pip install -e ".[ocr]"
npm --prefix apps/web ci && npm --prefix apps/web run build
```

*(Nếu chỉ chạy xếp lịch không dùng OCR trên Python mặc định, có thể bỏ `python3.12-venv` và thay dòng `pip` bằng `.venv/bin/pip install -r requirements.txt`.)*

Khởi động server (nên giữ cổng ở chế độ riêng tư khi forward trên Codespaces):

```bash
.venv/bin/python -m uvicorn backend.web.app:app --host 0.0.0.0 --port 8501
```

*(Ở các lần mở lại cùng Codespace sau, chỉ cần chạy lại đúng lệnh `uvicorn` ở trên nếu không sửa code frontend.)*

### Cách 2: Chạy từ thư mục gốc (Local)

Yêu cầu Python 3.11–3.12 (dùng 3.12 nếu cài `[ocr]`) và Node 24. Ví dụ trên Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ocr]"
npm --prefix apps/web ci
npm --prefix apps/web run build
.\.venv\Scripts\python.exe -m uvicorn backend.web.app:app --host 127.0.0.1 --port 8501
```

*(Nếu không cài OCR, thay dòng `pip` bằng `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.)*

Mở [Smart Schedule CT](http://127.0.0.1:8501/app/). Khi phát triển giao diện, chạy FastAPI ở cổng `8000` và mở terminal thứ hai cho Vite (`http://localhost:5173/app/`):

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.web.app:app --reload --port 8000
npm --prefix apps/web run dev
```

### Cách 3: Chạy bằng Docker (đóng gói sẵn Web + OCR)

Build và chạy ngay bằng 1 dòng lệnh:

```bash
docker build -t smart-schedule . && docker run --rm -p 8501:8501 -v schedule_data:/data smart-schedule
```

*(Nếu có file `.env` cấu hình AI hoặc MySQL/TiDB Cloud, thêm `--env-file .env` trước `-p 8501:8501`.)*

Hoặc dùng Docker Compose:

```bash
docker compose up --build web
```

Sau khi khởi động, mở [Smart Schedule CT](http://127.0.0.1:8501/app/).

---

### Tài khoản & Lưu trữ mặc định

- Người dùng đăng nhập hoặc đăng ký tại `/app/`. Quản trị viên vào `/app/admin` với tài khoản `admin` (nên đặt biến môi trường `SCHEDULE_ADMIN_PASSWORD` trước lần khởi động đầu tiên; khi chạy qua HTTPS đặt `SCHEDULE_SECURE_COOKIE=true`).
- Mặc định hệ thống dùng SQLite trong `.data/portal.db` (khi chạy trực tiếp) hoặc `/data/portal.db` trong volume `schedule_data` (khi chạy Docker). Nếu chuyển dữ liệu từ bản cũ, xem [hướng dẫn chuyển dữ liệu](docs/api-v1.md#chuyển-dữ-liệu-từ-streamlit).

Chi tiết thêm xem tại [API React](docs/api-v1.md), [nhập liệu](docs/input.md), [bộ xếp lịch](docs/solver.md) và [hợp đồng xử lý xung đột](docs/conflict-contract.md).
