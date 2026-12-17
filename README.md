# Day 28 · Trợ lý dữ liệu nội bộ

Trợ lý tiếng Việt đọc CRM, đơn ERP, doanh thu Gold và chính sách. Agent lưu hội thoại trong Postgres và chờ analyst duyệt trước khi ghi yêu cầu tín dụng.

![Kiến trúc](assets/diagrams/overview.png)

## Khởi động trong 8 lệnh Bash

Dùng Linux x86_64 hoặc Ubuntu trên WSL2, Docker Engine với Compose v2 hỗ trợ `env_file.required`, Docker socket mặc định, Git, Make, curl, jq, openssl và Python 3.11+ có venv. Xem [chuẩn bị máy](guides/00-SETUP-LAPTOP.md). Cần mạng để tải image, model Hugging Face và gọi nhà cung cấp hỗ trợ tool calling. Dành khoảng 10 GiB RAM và 4 GiB swap cho Docker, để trống các cổng bên dưới. Trên WSL lưu khóa trong HOME Linux.

```bash
git clone https://github.com/nhvtmanh/K5-Track2-DAY28-Manh03717-Capstone-Lab.git
cd K5-Track2-DAY28-Manh03717-Capstone-Lab
install -d -m 700 ~/.config/capstone-lab
touch ~/.config/capstone-lab/.llm.env
chmod 600 ~/.config/capstone-lab/.llm.env
nano ~/.config/capstone-lab/.llm.env
make up
make test
```

Trong bước 6 điền hai dòng `LLM_MODEL=gemini/gemini-3.5-flash-lite` và `LLM_API_KEY=<khóa cá nhân>`, thay phần trong ngoặc bằng giá trị thật. Có thể đổi sang `openai/<model>`, `anthropic/<model>` hoặc `openrouter/<provider>/<model>` cùng khóa tương ứng. Sau khi đổi chạy lại `make up`. Các lệnh test và demo gọi LLM thật, có thể tính phí.

`make up` tự sinh mật khẩu trong `~/.config/capstone-lab/.env` và cấp virtual key riêng cho dịch vụ. Giữ thư mục này cùng vòng đời volume. `make status` hiển thị 22 dịch vụ chạy lâu dài và tác vụ khởi tạo đã thoát. `make stop` giữ dữ liệu. Chỉ chạy trên máy lab tin cậy vì runner dùng Docker socket.

## Cổng trên 127.0.0.1

| Cổng                  | Dịch vụ                                                           | Truy cập                                     |
| --------------------- | ----------------------------------------------------------------- | -------------------------------------------- |
| 28101                 | Agent API                                                         | POST /auth/login với analyst hoặc viewer     |
| 28102                 | Airflow                                                           | admin, AIRFLOW_UI_PASSWORD                   |
| 28103 / 28104         | MinIO API / Console                                               | Kho Delta và sự kiện                         |
| 28105                 | [Grafana](http://127.0.0.1:28105/d/day28-platform/platform)       | admin, GRAFANA_ADMIN_PASSWORD                |
| 28106                 | Prometheus                                                        | /targets và /alerts                          |
| 28107                 | Qdrant                                                            | API key                                      |
| 28108                 | LiteLLM                                                           | Virtual key                                  |
| 28109                 | [Langfuse](http://127.0.0.1:28109/project/vin-day28-agent/traces) | admin@lab.local, LANGFUSE_INIT_USER_PASSWORD |
| 28111                 | Research agent                                                    | A2A                                          |
| 28112 / 28113 / 28114 | MCP data / knowledge / actions                                    | JWT                                          |
| 28115                 | Kafka Connect                                                     | /connectors/vin-postgres/status              |
| 28116                 | Pipeline                                                          | /facts/{id} với PIPELINE_TOKEN               |

## Kiểm chứng và demo

Chạy `make demo` khi Gold đã xuất bản. Script chọn khách mẫu, đổi hạn mức CRM, đợi Gold tăng phiên bản, hỏi agent rồi dừng để duyệt. Nhập `yes` để ghi một yêu cầu mẫu và lấy ID trace Langfuse. Giá trị khác sẽ từ chối. Script khôi phục hạn mức CRM và đợi Gold cập nhật lại. Yêu cầu đã duyệt được giữ trong ERP để kiểm chứng. Chạy riêng với bộ test để tránh thay đổi dữ liệu giữa các phép đo.

Xem [báo cáo](submission/REPORT.md), [minh chứng](evidence/), [checkpoint](guides/PHASES.md) và [10 ca kiểm thử](tests/ACCEPTANCE.md). Các lệnh `make verify-cp3`, `make verify-cp4` và `make verify-cp6` dùng dữ liệu lab thật. CP3 cố tình tạo lỗi contract, CP6 tạm ngừng pipeline để thử cảnh báo.

## Thành viên

| Thành viên                 | MSSV        | Phụ trách                                                       |
| -------------------------- | ----------- | --------------------------------------------------------------- |
| Nguyễn Hoàng Văn Tiến Mạnh | 2A202603717 | Hạ tầng, dữ liệu, gateway, agent, quan sát, tích hợp và báo cáo |

Chi tiết trong [TEAM.md](TEAM.md).
