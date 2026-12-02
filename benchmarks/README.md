# Benchmark CP-SAT và MILP

Benchmark so sánh bộ giải CP-SAT trong Smart Schedule CT với mô hình MILP dùng SCIP. Phạm vi là **lần xếp lịch tuần ban đầu**, với mục tiêu tối đa tổng điểm ưu tiên. Các lượt giải xung đột, API và thời gian nhập liệu nằm ngoài phép đo.

## Chạy benchmark

Từ thư mục gốc, dùng Python 3.11 trở lên và cài dự án. MILP dùng SCIP có sẵn trong gói OR-Tools ở môi trường hỗ trợ. Dùng cùng phiên bản OR-Tools cho cả hai bộ giải.

```bash
python -m pip install -e .
python -m benchmarks.run --out benchmark-results
```

Mặc định chạy 12 ca, mỗi ca 3 lần cho mỗi bộ giải, với giới hạn 3 giây giải mỗi lần. Hai bộ giải chạy tuần tự, một luồng, đổi thứ tự giữa các lần đo. Mỗi bộ giải có một lượt làm nóng được loại khỏi kết quả. Dùng máy rảnh và giữ cấu hình cố định khi so sánh các lần đo.

```bash
# Kiểm tra nhanh hai ca
python -m benchmarks.run --out /tmp/schedule-smoke --case greedy-trap --case minute-grid

# Lượt đo với ngân sách cao hơn
python -m benchmarks.run --out benchmark-15s --seconds 15 --repeats 5

# Chạy lại chính xác đầu vào của một báo cáo đã lưu
python -m benchmarks.run --inputs benchmark-results/inputs.json --out benchmark-replay
```

## Đầu vào

| Nhóm ca | Số việc mỗi ca | Đặc điểm |
| --- | --- | --- |
| Kiểm chứng kết quả | 2, 2, 2 | Bẫy first-fit, chia phiên và buffer cạnh sự kiện, lưới 1 phút và mốc hiện tại |
| Lịch còn chỗ | 8, 16, 24 | Có các khoảng trống dài, xen bữa trưa cố định |
| Lịch phân mảnh | 8, 16, 24 | Nhiều sự kiện cố định tạo các khoảng trống ngắn |
| Lịch quá tải | 8, 16, 24 | Nhiều việc dài, khung hoạt động ngắn và hạn cạnh tranh |

Các ca tải dùng seed cố định và được tạo trong `cases.py`. Mỗi mức 8, 16, 24 việc lần lượt có 2, 4, 6 ngày hoạt động. Đầu vào đầy đủ được lưu trong `inputs.json` để tái lập hoặc sửa thử.

## Hai mô hình dùng chung gì?

Hai bộ giải dùng cùng các việc, trọng số phân cấp, hạn chót, lưới phút, thời điểm hiện tại, khoảng rảnh, giới hạn độ dài phiên và thời gian đệm. Việc được chọn phải xếp đủ toàn bộ thời lượng. Bản benchmark gọi hàm `solve()` đang dùng trong dự án với mục tiêu `max_priority`. Cả hai bắt đầu từ mô hình chưa có lịch gợi ý. Luồng web thực tế còn có bước tạo gợi ý bằng first-fit và lọc trước các việc hiển nhiên không vừa.

MILP dùng biến nhị phân để chọn việc và khung giờ cho từng phiên, biến nguyên cho thời gian bắt đầu và thời lượng. Các ràng buộc thứ tự ngăn hai phiên hoặc buffer chồng nhau. Sau mỗi lượt, benchmark kiểm tra lại lịch và tính lại **điểm ưu tiên gốc từ các việc được xếp**. Nếu hai bộ giải báo các nghiệm tối ưu có điểm khác nhau, lượt benchmark dừng để kiểm tra mô hình.

## Đọc kết quả

| Tệp | Nội dung |
| --- | --- |
| `runs.csv` | Mỗi lượt chạy, trạng thái, thời gian, điểm ưu tiên, số việc bắt buộc và độ phủ theo số việc/phút |
| `summary.csv` | Trung vị theo ca và bộ giải, số lượt có nghiệm, số lượt chứng minh tối ưu và số lượt chưa kết luận |
| `comparison.csv` | So từng cặp lần chạy, số lượt mỗi bên đạt điểm cao hơn và tỷ số thời gian khi hai bên đạt cùng điểm |
| `inputs.json`, `metadata.json` | Đầu vào, hệ điều hành, phiên bản và thiết lập để tái lập lượt đo |

- `wall_seconds` đo từ lúc gọi bộ giải, gồm dựng mô hình, giải và đọc nghiệm. Cả hai dùng cùng cách đo. `solve_seconds` đo giai đoạn giải, dùng số đo nội bộ của CP-SAT và thời gian của lời gọi SCIP.
- `median_equal_score_speedup_milp_over_cp_sat` là trung vị của thời gian MILP chia thời gian CP-SAT trong các cặp có cùng điểm. Giá trị lớn hơn 1 nghiêng về CP-SAT. Ô trống nghĩa là chưa có cặp cùng điểm. Cột `equal_score` cho biết số cặp của phép so sánh này. Dùng thêm `both_optimal` và `median_both_optimal_speedup_milp_over_cp_sat` để xem riêng các cặp mà cả hai đã chứng minh tối ưu.
- `gap_to_best_observed` đo khoảng cách đến điểm tốt nhất quan sát được trong cùng ca. Điểm đó được chứng minh tối ưu khi có trạng thái `OPTIMAL`. Nếu chất lượng khác nhau ở cùng ngân sách thời gian, báo cáo cả điểm và độ phủ trước khi diễn giải tốc độ.
- Đọc kết quả theo từng nhóm tải và số lượng việc. Ba ca kiểm chứng có mô hình rất nhỏ nên thời gian của chúng chủ yếu dùng để kiểm tra cách chạy. Kết quả tốc độ phụ thuộc ca thử, cấu hình phần cứng, cách dựng MILP và phiên bản bộ giải.

Tài liệu API [OR-Tools CP-SAT](https://developers.google.com/optimization/cp/cp_solver) và [OR-Tools MIP/SCIP](https://developers.google.com/optimization/mip/mip_example).
