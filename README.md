# AI PR Mentor & Viva Coach

Reusable **GitHub Action** tích hợp LLM (Google Gemini / Groq) dành riêng cho các nhóm đồ án Công nghệ thông tin: tự động đọc `git diff` mỗi khi có Pull Request, quét lộ khóa bí mật, đánh giá **Bug/Bảo mật – Hiệu năng – Clean Code**, gợi ý **Test Case** và hỗ trợ tập dượt **Vấn đáp đồ án (`/viva`)** ngay trên code vừa viết.

## Điểm nổi bật về Kiến trúc Kỹ thuật

1. **Privacy & Security Pre-Scanner (`diff_filter.py`):**
   - Trước khi gửi code lên API bên thứ ba, bộ quét tĩnh tự động phát hiện mật khẩu trong `ConnectionStrings`, `API Key`, `GitHub Token`... và **tự động che thành `<REDACTED_SECRET>`** ngay trên runner.
   - Hỗ trợ file `.aiignore` ở từng repo đồ án để cấm gửi các file nhạy cảm ra ngoài.
2. **Token Budgeter & Smart Diff Filter:**
   - Tự động loại bỏ file rác không cần review: `package-lock.json`, `packages.lock.json`, `bin/`, `obj/`, `*.Designer.cs` (EF Core Migration), trọng số mô hình AI (`.pt`, `.onnx`, `.h5`) và file nhị phân.
   - Giới hạn ký tự trên từng file và tổng ngân sách token của cả PR.
3. **Advisory Mode & Anti-Spam (`github_client.py`):**
   - Chỉ góp ý, không tự ý sửa code hay merge nhánh của nhóm.
   - Khi sinh viên push thêm commit sửa lỗi vào cùng một PR, bot **tự cập nhật lại comment tổng hợp cũ** thay vì spam nhiều comment mới.
4. **Sẵn sàng mở rộng đa lệnh (`pull_request` + `issue_comment`):**
   - Tự động review khi mở/cập nhật PR.
   - Gõ `/viva` trong khung bình luận PR để bot đóng vai giảng viên hỏi xoáy 3 câu vấn đáp sát sườn phần code vừa sửa.

---

## Cấu trúc Thư mục

```text
ai-pr-mentor/
├── action.yml                    # Định nghĩa Reusable Composite GitHub Action
├── requirements.txt              # Thư viện gọn nhẹ (httpx, python-dotenv, pytest)
├── src/ai_mentor/
│   ├── diff_filter.py            # Tách diff, lọc file rác, che secret & bắt lỗi tĩnh
│   ├── reviewer.py               # System Prompts (Review & Viva) + Gemini/Groq client
│   ├── github_client.py          # Đọc event GitHub Actions & đăng/cập nhật comment PR
│   └── cli.py                    # CLI chạy được cả trên GitHub Actions lẫn Local
├── samples/                      # Diff mẫu thực tế (ASP.NET Core & Python OpenCV)
├── examples/ai-pr-mentor.yml     # File workflow mẫu để gắn sang repo đồ án khác
└── tests/test_ai_mentor.py       # Bộ kiểm thử đơn vị (pytest)
```

---

## 1. Chạy thử ngay trên máy cá nhân (Local CLI)

```powershell
# 1. Cài đặt thư viện
pip install -r requirements.txt

# 2. Chạy bộ Unit Test kiểm chứng lọc diff & che mật khẩu
$env:PYTHONPATH="src"
pytest -v

# 3. (Tùy chọn) Tạo file .env và điền GEMINI_API_KEY miễn phí từ https://aistudio.google.com/apikey
Copy-Item .env.example .env

# 4. Chạy thử review bản diff mẫu của dự án ASP.NET Core (ShopdecorBee)
python -m ai_mentor.cli --diff-file samples/shopdecor_csharp.diff --title "Thêm API tìm kiếm sản phẩm"

# 5. Chạy thử chế độ giảng viên hỏi vấn đáp (/viva) trên bản diff Python OpenCV
python -m ai_mentor.cli --diff-file samples/vnst_cv_python.diff --mode viva --title "Tách biên Canny cho ảnh đầu vào"
```

---

## 2. Đưa lên GitHub và gắn vào `ShopdecorBee` / `VNST_CV_PROJECT` (3 phút)

### Bước 1: Push repo này lên GitHub cá nhân của bạn
Tạo một repository công khai tên là `ai-pr-mentor` trên tài khoản GitHub `trong1309`, sau đó chạy:

```powershell
git init
git add .
git commit -m "feat: initial AI PR Mentor reusable GitHub Action"
git branch -M main
git remote add origin https://github.com/trong1309/ai-pr-mentor.git
git push -u origin main
```

### Bước 2: Cài Secret khóa API ở repo đồ án (`ShopdecorBee` hoặc `VNST_CV_PROJECT`)
1. Vào repo đồ án trên GitHub -> **Settings** -> **Secrets and variables** -> **Actions**.
2. Bấm **New repository secret**:
   - Name: `GEMINI_API_KEY` (hoặc `GROQ_API_KEY`)
   - Secret: Dán khóa API của bạn vào.

### Bước 3: Thêm 1 file workflow duy nhất vào repo đồ án
Copy file `examples/ai-pr-mentor.yml` vào đường dẫn `.github/workflows/ai-pr-mentor.yml` của repo `ShopdecorBee` (hoặc `VNST_CV_PROJECT`). Từ lúc đó:
- Cứ tạo Pull Request mới -> Bot tự nhảy vào review code.
- Gõ `/viva` trong bình luận PR -> Bot đặt 3 câu hỏi bảo vệ đồ án dựa đúng trên phần code bạn vừa viết!

### Tùy biến riêng cho từng đồ án (Không bắt buộc)
Bạn có thể đặt thêm file `.ai-mentor.md` ở thư mục gốc của từng đồ án (ví dụ ghi: *"Dự án dùng ASP.NET Core 8, Entity Framework Core, kiến trúc Repository Pattern, chú ý kiểm tra async/await và DTO validation"*) để Bot review bám sát quy ước riêng của nhóm.
