# YouTool

Phần mềm tự vận hành kênh YouTube. Bạn đặt mục tiêu, AI lập chiến dịch, viết kịch bản, dựng video, lồng tiếng nhiều ngôn ngữ, đăng theo lịch và báo cáo mỗi ngày.

## Cài lên máy chủ

Cần một máy chủ Linux có Docker. Nên có ít nhất 4 CPU, 8 GB RAM và 50 GB ổ đĩa, vì cảnh 3D dựng bằng CPU.

```bash
cp .env.example .env      # mở ra và đặt YOUTOOL_PASSWORD
docker compose up -d --build
```

Mở `http://ĐỊA-CHỈ-MÁY-CHỦ:8080`. Máy khởi động lại thì phần mềm tự chạy tiếp việc đang dở.

Nếu mở ra internet, hãy đặt sau HTTPS (Caddy, Nginx hoặc Cloudflare Tunnel) rồi điền `YOUTOOL_PUBLIC_URL`. Qua HTTP thường, mật khẩu và mã MCP đi trên mạng không được mã hóa.

## Chạy trên Windows, không cần Docker

Cần Python 3.12 trở lên và ffmpeg trong PATH. Blender không bắt buộc, thiếu thì cảnh 3D được thay bằng cảnh chữ.

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:PYTHONUTF8 = "1"; $env:YOUTOOL_PASSWORD = "mật-khẩu-của-bạn"
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

Mở http://localhost:8080. Cách này để xem và thử, còn chạy 24/7 nên dùng Docker trên máy chủ.

## Thử trước, không cần key

Mục **Kết nối**, chọn bộ não **Chạy thử, không cần key**. Thêm một mục tiêu rồi bấm **Bắt đầu tự vận hành**. Phần mềm dựng một Shorts mẫu với tiếng thử và không đăng lên YouTube.

## Kết nối thật

### 1. YouTube (đăng nhập một lần)

1. Tạo kênh tại youtube.com nếu chưa có. API của Google không tạo được kênh mới.
2. Vào console.cloud.google.com, tạo project, bật **YouTube Data API v3**.
3. Trong **Google Auth Platform**, chọn đối tượng **External**, điền tên ứng dụng và email.
4. Chuyển trạng thái sang **In production**. Nếu để **Testing**, quyền đăng nhập hết hạn sau 7 ngày và kênh sẽ dừng.
5. Tạo **OAuth client** loại **Web application**. Thêm đường dẫn chuyển hướng đúng như trang **Kết nối** hiển thị.
6. Dán Client ID và Client Secret vào trang **Kết nối**, bấm **Kết nối kênh**. Google sẽ cảnh báo ứng dụng chưa xác minh, vì đó là ứng dụng của chính bạn. Chọn **Advanced** để đi tiếp và tích đủ các quyền.
7. Nếu vào bằng địa chỉ IP, trang cuối sẽ không mở được. Hãy chép địa chỉ trên thanh trình duyệt và dán vào ô hiện ra.

Muốn có ảnh bìa riêng và video dài hơn 15 phút, hãy xác minh số điện thoại tại youtube.com/verify.

### 2. Bộ não AI

| Lựa chọn | Khi nào dùng |
|---|---|
| Claude API key | Khuyên dùng khi chạy 24/7. Có hạn mức tiền mỗi ngày |
| Gói Claude | Dùng Claude Code đã đăng nhập trên máy chủ, tính vào hạn mức của gói |
| API key dịch vụ khác | Mọi dịch vụ có giao diện kiểu OpenAI. Nhớ đổi tên model. Không tự tìm nguồn trên web |
| AI bên ngoài qua MCP | Claude Code, Cursor hoặc AI khác tự viết và điều khiển |

Để dùng gói Claude, đăng nhập một lần bằng `docker compose exec youtool claude`. Anthropic nêu rằng hạn mức của gói được tính cho cách dùng cá nhân thông thường, và sản phẩm phục vụ người khác phải dùng API key. Chỉ dùng cách này cho kênh của chính bạn. Xem https://code.claude.com/docs/en/legal-and-compliance

### 3. Giọng đọc

Nhập ElevenLabs API key, bấm **Chọn giọng cho từng ngôn ngữ**. Eleven v4, v3 và Flash v2.5 có tiếng Việt. Multilingual v2 thì không.

### 4. Hình ảnh

Phần mềm tự vẽ cảnh chữ, biểu đồ, và cảnh 3D bằng Blender. Clip AI đi qua fal.ai và mặc định đang tắt vì tính tiền theo clip. Nhạc nền: chép file `.mp3` bạn có quyền dùng vào thư mục `music` trong ổ dữ liệu.

**Unity:** chưa có sẵn, vì Unity cần giấy phép và thường cần GPU. Bạn có thể chạy Unity trên một máy khác và nối qua ô **Máy dựng riêng**. Máy đó nhận `POST` JSON gồm `objects`, `width`, `height`, `fps`, `frames`, `heading` và trả về một file MP4.

## Nhiều quốc gia

- **Ngôn ngữ có kênh riêng:** kết nối thêm kênh và chọn ngôn ngữ cho nó. Video được dựng lại hoàn toàn và tự đăng.
- **Ngôn ngữ không có kênh riêng:** kênh chính tự có tiêu đề, mô tả và phụ đề đã dịch. File lồng tiếng được tạo sẵn, nhưng bạn phải tự thêm trong YouTube Studio, mục Languages. API của YouTube chưa có chức năng này.
- **Shorts không có kênh riêng:** chỉ dịch tiêu đề và mô tả.

## Điều khiển bằng MCP

Trang **Kết nối** có sẵn lệnh cho Claude Code. AI bên ngoài có thể xem số liệu, đặt mục tiêu, viết kịch bản, thêm và hủy video, tạm dừng, viết báo cáo. AI không thể xem khóa, tăng hạn mức chi tiêu hay tự bật lại khi bạn đã tạm dừng.

## Cách phần mềm giữ an toàn cho kênh

- Mỗi kịch bản được chấm lại. Bản không đạt được viết lại một lần, nếu vẫn không đạt thì giữ lại chờ bạn xem.
- Hết hạn mức ngày thì việc tự dời sang hôm sau.
- Mất kết nối khi đang tải lên thì tải tiếp phần còn lại, không đăng hai lần.
- Sau khi nghỉ lâu, video được giãn ra chứ không đăng dồn.
- Bật **Chờ tôi duyệt trước khi đăng** nếu muốn xem từng video.

YouTube tắt kiếm tiền với nội dung sản xuất hàng loạt theo khuôn mẫu (https://support.google.com/youtube/answer/1311392). Phần mềm giảm rủi ro này nhưng không loại bỏ được. Hãy giữ nhịp đăng vừa phải và xem lại những video đầu tiên.

## Dữ liệu

Tất cả nằm trong ổ `youtool-data`. Khóa và quyền đăng nhập được mã hóa bằng `secret.key` cùng ổ, nên hãy giữ kín bản sao lưu. Số liệu YouTube tự xóa sau 30 ngày.

## Kiểm thử

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -n 4 tests
```

Cần có ffmpeg và phông Noto. Google và ElevenLabs được giả lập, không cần key.
