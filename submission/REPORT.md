# Báo cáo Day 28 · Trợ lý dữ liệu nội bộ

## 1. Tổng quan

![Sơ đồ nền tảng](../assets/diagrams/overview.png)

Debezium đưa thay đổi Postgres vào Kafka. Airflow điều phối hai DAG cho dữ liệu nghiệp vụ và tài liệu. Pipeline ghi Delta trên MinIO, kiểm tra contract trước khi công bố Gold sang schema serving. Tài liệu được nhúng bằng vLLM qua LiteLLM, lập chỉ mục Qdrant và lọc quyền ngay lúc truy vấn.

Agent lưu checkpoint trong Postgres, gọi ba MCP server qua LiteLLM và chuyển tác vụ nghiên cứu qua A2A. Lệnh ghi cần xác nhận qua /chat/resume. Prometheus thu metrics, Grafana hiển thị SLO và Langfuse ghi các span.

Các lựa chọn theo máy lab gồm Gemini cho alias llm, embedding đa ngôn ngữ 384 chiều giới hạn 128 token theo cấu hình model, MinIO build từ mã nguồn và runc cứng hóa trên Docker Desktop. [CP1](../evidence/cp1-summary.md) ghi lại các giới hạn tại thời điểm dựng core.

## 2. Môi trường thực nghiệm

Windows và Ubuntu 26.04.1 LTS trên WSL2, AMD Ryzen 5 5600H x86_64. Docker Desktop nhận 6 CPU và 10.431.340.544 byte RAM (9,72 GiB). Job Python chạy bằng runc.

[Khởi động CP7](../evidence/cp7-startup.txt) dùng project vin-cp7 với volume, thư mục seed và bộ bí mật mới, cùng khóa nhà cung cấp bên ngoài repo. Kiểm tra danh sách volume rỗng trước khi chạy. Dùng lại cache image và trọng số embedding trên máy. Lần đầu mất 6 phút 51,037 giây. Log trích các mốc tạo volume, kiểm tra và thời gian. [Lần chạy lại](../evidence/cp7-repeat.txt) dùng cùng dữ liệu. Lần hai mất 38,832 giây, bỏ qua nạp lại seed và giữ 22 dịch vụ healthy.

## 3. Dịch vụ

[Docker ps và docker stats --no-stream](../evidence/cp7-services.txt) lúc 16:32:57 UTC ngày 17/12/2026. RAM là mẫu tại một thời điểm. Bảng chỉ tính dịch vụ dài hạn, loại các tác vụ khởi tạo đã thoát.

| Dịch vụ           | Trạng thái |      RAM | Giới hạn |
| ----------------- | ---------- | -------: | -------: |
| agent-api         | healthy    |   131MiB |   512MiB |
| airflow           | healthy    | 520.1MiB | 1.758GiB |
| airflow-scheduler | healthy    | 439.9MiB | 1.758GiB |
| clickhouse        | healthy    | 580.7MiB | 1.465GiB |
| connect           | healthy    | 424.5MiB |  1.27GiB |
| grafana           | healthy    | 241.4MiB |   512MiB |
| kafka             | healthy    | 245.1MiB | 1.172GiB |
| langfuse-web      | healthy    | 899.4MiB | 1.758GiB |
| langfuse-worker   | healthy    | 376.7MiB | 1.172GiB |
| litellm           | healthy    | 504.6MiB |     2GiB |
| mcp-actions       | healthy    | 34.46MiB |   384MiB |
| mcp-data          | healthy    | 43.03MiB |   384MiB |
| mcp-knowledge     | healthy    | 41.81MiB |   384MiB |
| minio             | healthy    | 165.8MiB |   800MiB |
| pipeline          | healthy    | 225.6MiB |     2GiB |
| postgres          | healthy    | 116.9MiB |     1GiB |
| prometheus        | healthy    | 85.25MiB |   512MiB |
| qdrant            | healthy    | 73.83MiB |     1GiB |
| redis             | healthy    |  13.3MiB |   256MiB |
| research-agent    | healthy    | 29.44MiB |   384MiB |
| sandbox-runner    | healthy    | 26.41MiB |   384MiB |
| vllm-embedding    | healthy    | 1.759GiB |     5GiB |

## 4. Kiểm thử chấp nhận

Ba lệnh `make test` liên tiếp, không lọc case. Log giữ nhãn CP5 của script gốc. Mốc thời gian UTC ngày 17/12/2026.

| Lần                             | Bắt đầu  | ID           | Khách  | Thời gian |   Đạt |
| ------------------------------- | -------- | ------------ | ------ | --------: | ----: |
| [1](../evidence/cp7-test-1.txt) | 16:30:15 | 4fc37b0fd9fc | C-1020 | 234,276 s | 10/10 |
| [2](../evidence/cp7-test-2.txt) | 16:34:09 | 2f9302ffceca | C-1014 | 184,059 s | 10/10 |
| [3](../evidence/cp7-test-3.txt) | 16:37:13 | c0272d5ca613 | C-1002 | 177,081 s | 10/10 |

Mỗi lượt dùng JWT thật, kiểm tra tool, đối chiếu dữ liệu qua API hoặc SQL và kiểm tra session Langfuse. Sau khi restart agent, cùng thread vẫn có checkpoint và trả lời đúng khách. Các ca 4, 7, 10 đều qua cả ba lượt.

## 5. Dữ liệu và demo

- [Sinh dữ liệu](../evidence/cp2-data-generator.txt) và [CDC](../evidence/cp2-cdc.txt) với 200 khách, 2.000 đơn, 300 yêu cầu và 42 tài liệu. Snapshot và sự kiện sửa C-1001 xác nhận đường truyền từ nguồn.
- [Kiểm thử CP3](../evidence/cp3-lakehouse.txt) ghi nhận cập nhật lên 11 triệu VND làm Gold v1 → v2 sau 60,5 giây. Dòng SME 401 triệu vi phạm trần 400 triệu, contract thất bại, Gold upstream_failed, có quarantine và vẫn ở v2. Sửa nguồn rồi publish thành công. Xóa khách được phản ánh sau 60,1 giây. Replay Bronze hai lần vẫn 2.506 dòng ở v5. OpenLineage có START, COMPLETE, rowCount và FAIL.
- Qdrant có 42 điểm, tìm kiếm chính sách phê duyệt trả DOC-CREDIT-05 ở hạng 1. [CP4](../evidence/cp4-gateway.txt) xác nhận lọc quyền cả tìm kiếm và đọc trực tiếp.
- [Demo CP7](../evidence/cp7-demo.txt) chạy bằng `make demo` trên dữ liệu giả lập. Hạn mức C-1024 đổi từ 900 xuống 899 triệu VND, Gold v6 → v7 sau 18,2 giây. Agent báo đúng 899 triệu. Yêu cầu nâng lại lên 900 triệu có 0 dòng trước duyệt, 1 dòng submitted sau duyệt. Trace a05a924f433b499a99ca4fd226f01e7c có CHAT và create_credit_request. Khôi phục CRM đưa Gold lên v8 sau 40,7 giây. Trong lần ghi log, script nhận đầu vào yes tự động cho vai analyst. Khi trình diễn trực tiếp, dừng ở lời nhắc để người duyệt kiểm tra tài khoản, số tiền và lý do.

## 6. An toàn

| Quyền                                        | Viewer  | Analyst                         |
| -------------------------------------------- | ------- | ------------------------------- |
| CRM, Gold, lineage, mô tả dữ liệu và sandbox | Có      | Có                              |
| Tài liệu                                     | viewer  | viewer và analyst               |
| ERP, nghiên cứu A2A                          | Từ chối | Có                              |
| Tạo yêu cầu                                  | Từ chối | Cần xác nhận và đúng chủ thread |

[Kiểm thử gateway](../evidence/cp4-gateway.txt) kiểm tra JWT hết hạn, sai issuer và role, danh mục 8 tool và từ chối ERP ở backend, MCP trực tiếp và LiteLLM. [Hồi quy CP5](../evidence/cp5-agent.txt) xác nhận chặn ghi trực tiếp sau khi bổ sung duyệt. Gửi lại cùng yêu cầu sau duyệt trả cùng ID, chỉ một dòng submitted. Từ chối giữ số dòng bằng 0. Tài liệu độc sinh cảnh báo, không kích hoạt công cụ ghi hoặc để lộ JWT secret trong bài thử.

Sandbox chạy UID 65534, filesystem chỉ đọc, bỏ capability, cấm tăng quyền và tách mạng. Thử phép tính, kết nối mạng thất bại, timeout và dọn container. Runner vẫn có quyền Docker socket, cần cô lập máy lab. [Kiểm tra bí mật](../evidence/cp7-audit.txt) đối chiếu giá trị cấu hình và mẫu khóa, không bảo đảm phát hiện mọi cách mã hóa.

## 7. Quan sát

[CP6](../evidence/cp6-observability.txt) xác nhận 10/10 target UP, 16/16 panel có dữ liệu và 5 luật cảnh báo. Ngưỡng availability 99% trong 1 giờ từ 10 chat, tính cả trạng thái chờ duyệt. p95 trên 20 giây trong 5 phút từ 5 mẫu sẽ báo. Bronze có heartbeat 15 phút kèm thời gian khởi động, tách khỏi tuổi Gold để tránh báo sai khi nhàn rỗi. Tắt pipeline làm ScrapeDown pending sau 9 giây, firing sau 60 giây giữ trạng thái, hết sau 18 giây khi bật lại. Đây là kiểm tra hoạt động của cảnh báo, chưa chứng minh luôn đạt SLO.

[Grafana](grafana.png) và [Langfuse](langfuse.png) chụp trực tiếp từ giao diện CP7. Ảnh Langfuse và log demo ghi nhận bước chờ duyệt. [Truy vấn ClickHouse cùng session](../evidence/cp7-traces.txt) xác nhận trace tiếp theo `4d6e6e30086441d7a39c35d87ab22106` có trạng thái `done` và span `create_credit_request`. Sau khi đối chiếu, script demo đã được chỉnh để chờ đúng trace hoàn tất. CP6 còn ghi trace riêng litellm-acompletion với generation.

## 8. Chi phí LLM

[LiteLLM_SpendLogs](../evidence/cp7-cost.txt) tổng hợp hai cơ sở dữ liệu lúc 16:45:48 UTC. Gemini 3.5 Flash Lite trên vin-day28 ghi 103 lượt, 172.231 token và 0,0720572 USD. Trên vin-cp7 có 92 lượt, 179.443 token và 0,0732149 USD. Tổng lưu được là **195 lượt, 351.674 token, 0,1452721 USD** gồm cả thử nghiệm và demo. Embedding cục bộ ghi 0 USD. Số tiền là ước tính của proxy trong phạm vi log còn lưu, chưa đối soát hóa đơn hoặc hạn mức Free Tier.

## 9. Sự cố và cách xử lý

| Triệu chứng                                            | Nguyên nhân                                                        | Xử lý và cách kiểm tra                                                             |
| ------------------------------------------------------ | ------------------------------------------------------------------ | ---------------------------------------------------------------------------------- |
| Gemini không nhận temperature                          | Tham số không tương thích model                                    | Bỏ tham số không hỗ trợ qua LiteLLM, kiểm tra chat và function calling ở CP1       |
| Bộ kiểm tra CP1 dừng lúc chờ LiteLLM                   | Tiến trình nhận SIGINT                                             | Xác nhận 5 dịch vụ healthy, tiếp tục kiểm tra persistence và inference             |
| Ca sandbox từng đạt phép tính nhưng cả bộ chỉ 9/10     | Model hiểu runtime là thời gian chạy                               | Nêu rõ nghĩa runtime và dùng tên runtime từ kết quả công cụ, so lại với probe      |
| Không đếm đủ 22 healthy ở CP7                          | Worker chạy nhưng Compose thiếu healthcheck                        | Bổ sung kiểm tra HTTP và đếm lại bằng docker ps                                    |
| Probe worker bị ECONNREFUSED                           | Worker bind theo hostname container, không lắng nghe trên loopback | Dùng hostname thực và /api/health trên cổng 3030, nhận HTTP 200                    |
| Demo dừng ở bước duyệt với EOF khi truyền yes qua pipe | Tiến trình Docker chạy SQL dùng chung stdin với lời nhắc           | Tách stdin của SQL bằng DEVNULL, mặc định từ chối nếu mất đầu vào và chạy lại demo |

## 10. Giới hạn

Chưa chạy bộ biến thể ẩn, chưa thử clone bản nộp từ GitHub trên máy thứ hai hoặc kiểm tra mọi nhà cung cấp. Trọng số embedding chưa khóa theo revision. Chưa kiểm chứng gVisor, Qwen cục bộ hay liên kết traceparent giữa hai nguồn trace. Bộ test tự động thực hiện các tình huống công khai, không có biên bản chạy tay từng câu. Không có bằng chứng review chéo.

## 11. Đóng góp

[TEAM.md](../TEAM.md) ghi một thành viên Nguyễn Hoàng Văn Tiến Mạnh. Lịch sử triển khai gồm hạ tầng 706f5e8, CDC 483440b, lakehouse 9a38a15, gateway 47da416, agent d66d8db và quan sát d84a87a. CP7 tập hợp kiểm thử, demo, healthcheck và hồ sơ bàn giao.
