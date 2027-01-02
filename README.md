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

Cần Python 3.12 trở lên. Các phần còn lại cài từ trang **Bắt đầu** trên web.

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:PYTHONUTF8 = "1"; $env:YOUTOOL_PASSWORD = "mật-khẩu-của-bạn"
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

Muốn YouTool chạy ẩn và tự bật mỗi khi bạn vào Windows:

```powershell
.venv\Scripts\python youtool.py --autostart on    # đổi on thành off để tắt
.venv\Scripts\python youtool.py                   # chạy ẩn ngay bây giờ, log ở data\youtool.log
```

Mở http://localhost:8080 và làm theo trang **Bắt đầu**. Cách này để xem và thử, còn chạy 24/7 nên dùng Docker trên máy chủ.

## Trang Bắt đầu

Sáu bước, mỗi bước tự đánh dấu khi xong: chuẩn bị máy, bộ não AI, giọng đọc, kênh YouTube, mục tiêu, cách đăng. Trên Windows, ffmpeg, Chrome và Blender cài được bằng một nút (qua winget), và đăng nhập gói Claude hoặc ChatGPT cũng mở từ trang này. Bước cuối chọn **Tôi xem và duyệt** hoặc **AI tự đăng hết**.

## Đội ngũ: Lead, các vai và skill

Mỗi lần YouTool gọi AI là một vai làm đúng việc của mình: Lead, Chiến lược, Nghiên cứu, Biên kịch, Kiểm duyệt, Họa sĩ, Editor, SEO, Bản địa hóa, Phân tích số liệu. Trang **Đội ngũ** cho thấy ai đang làm gì và đã dùng bao nhiêu token hôm nay. Bấm vào một người để sửa mô tả công việc, chọn model riêng và viết skill.

**Skill** là hướng dẫn bằng chữ mà vai đó đọc trước khi làm việc. Bạn tự viết, thêm từ file `.md` (đọc được `name` và `description` của `SKILL.md`), nhờ Lead viết nháp, hoặc nhắn trong chat. Mỗi skill tối đa 8.000 ký tự, các skill đang bật của một vai tối đa 16.000, vì AI đọc lại chúng mỗi lần làm việc. Skill không thay được các nguyên tắc an toàn của YouTool.

**Ai duyệt việc gì** chỉnh được trên trang Đội ngũ. Ban đầu bạn (CEO) duyệt chiến lược và truyện tranh trước khi dựng; Lead duyệt kế hoạch, ý tưởng, kịch bản và video trước khi đăng. Ai đang bật chế độ chờ duyệt từ bản cũ thì vẫn tự duyệt video. Lead trình bạn khi thấy rủi ro pháp lý, ảnh hưởng thương hiệu hoặc trái ý bạn. Trả lại kèm lý do thì bản sau làm theo lý do đó.

Lead chỉ xem bản tóm tắt nên tốn ít token. Editor và SEO cho nghỉ được nếu muốn tiết kiệm. Chế độ MCP không có Lead, vì AI nằm ngoài YouTool.

## Cốt truyện của phim nhân vật 3D

Trước khi viết từng cảnh, AI nghĩ 8 ý tưởng và chấm chúng, chọn một, rồi dựng cốt truyện: ai muốn gì, bị gì chặn, từng bước ngoặt, chi tiết cài trước và lựa chọn ở cao trào. Viết xong có một lượt đọc thử khắt khe; dưới 80 điểm thì viết lại một lần. Cách viết lấy từ bộ hướng dẫn [story-skills](https://github.com/danjdewhurst/story-skills) của Daniel Dewhurst (giấy phép MIT), có sẵn trong `app/story_skills`, dùng được với mọi AI bạn chọn.

Không thích truyện thì mở video và bấm **Viết truyện khác**, hoặc nhắn trong chat. Bản cũ giữ tới khi có bản mới.

## Nhân vật bản đẹp cho phim

Mô hình trong game đã được giảm cho nhẹ nên lên phim không nét. Ở **Dự án > Nhân vật**, nút **Làm bản đẹp** nhờ Meshy làm một bản chi tiết riêng cho phim, dựa trên bốn hình chụp mô hình của game. File của game chỉ được đọc. Mỗi nhân vật tốn khoảng 35 credit Meshy và chỉ được đặt khi bạn bấm. Lúc nào cũng đổi lại bản của game được.

## Xem truyện tranh trước khi dựng

Viết xong kịch bản, YouTool vẽ cả video thành truyện tranh: mỗi cảnh một khung, đúng thứ tự, có lời thoại. Cảnh có nhân vật 3D được chụp bằng Unity, mỗi cảnh một hình; cảnh khác cho thấy thẻ chữ, tư liệu hoặc mô tả hình sẽ tạo. Lúc này chưa đọc lời bằng ElevenLabs và chưa dựng phim.

Mở video để xem truyện. Bấm vào khung để phóng to và sửa lời, hoặc bấm **Nhờ AI sửa truyện**; chỉ khung đã đổi được vẽ lại. Bấm **Dựng video** thì YouTool mới dựng. Video đã dựng rồi cũng vẽ được truyện và dựng lại từ đó.

Không muốn bước này thì vào Cài đặt > Đăng video và báo cáo, chọn **Không cần** ở dòng *Truyện tranh, trước khi dựng*.

## Xem và sửa video trước khi đăng

Ở trang **Video**, bấm vào tên video: xem video, sửa tiêu đề, mô tả, thẻ, giờ đăng, chọn một trong ba ảnh bìa, sửa chữ và lời đọc từng cảnh. Chỉ cảnh đã sửa được đọc và dựng lại. Sửa kịch bản thì video cần duyệt lại nếu bạn chọn duyệt tay, và các bản dịch được làm lại nếu sửa bản gốc.

## Các trang

- **Tổng quan**: việc cần bạn, video kế tiếp, chọn ai duyệt video trước khi đăng, số liệu và mục tiêu.
- **Đội ngũ**: các vai AI, skill, việc chờ bạn duyệt, ai duyệt việc gì.
- **Video**: video cần xem, sắp đăng và đã đăng. Yêu cầu thêm một video ở đây.
- **Lịch đăng**: lịch tháng của video đã đăng và sắp đăng. Bấm vào video để xem hoặc đổi giờ.
- **Dự án**: mỗi sản phẩm một dự án, và nội dung chung của kênh. Mục tiêu, lịch đăng và chiến lược nằm trong từng dự án.
- **Kết quả**: biểu đồ, số liệu từng video và báo cáo hằng ngày.
- **Cài đặt**: kênh, bộ não AI, dựng video (Unity, Blender, ảnh AI, mô hình 3D, giọng đọc), chế độ đăng, hạn mức, nhật ký, MCP và mật khẩu.

Đầu mỗi trang hiện AI đang làm gì, ở dự án nào, đã tới bước nào và dự án nào đang kẹt hoặc chờ bạn. Bấm **Dừng dự án này** để dừng ngay tại đó: AI dừng sau bước đang làm, phần đã xong được giữ, bật lại thì làm tiếp. Video đang tải lên YouTube thì luôn được tải cho xong. Trong từng dự án có việc kế tiếp, việc bị lỗi kèm lý do và giờ tự thử lại.

## Dự án

Mỗi sản phẩm (ví dụ một game) là một dự án, gồm mô tả, khán giả, liên kết, logo, ảnh chụp, clip, mục tiêu, lịch đăng và chiến lược riêng. Nhiều dự án có thể chung một kênh, hoặc mỗi dự án một kênh.

- Mở dự án là một khung làm việc: cột chính để ra lệnh cho AI, bên phải là Kế hoạch, Tư liệu, Kiến thức, Video và Thiết lập. Mỗi dự án có cuộc trò chuyện riêng.
- Kế hoạch chia thành các phase nhỏ, mỗi phase có các bước video (YouTool tự làm và đăng) và bước nghiên cứu, quyết định (AI làm, kết quả lưu vào Kiến thức). Không có bước nào giao cho bạn: chỗ cần chọn thì AI tự chọn và ghi lại đã chọn gì. Phase này xong thì phase sau tự chạy, xong hết thì AI lập tiếp theo mục tiêu.
- Việc bị lỗi tự làm lại sau 6 giờ, tối đa 3 lần, không cần bấm gì. Chỉ video có thể đã đăng dở trên YouTube mới chờ bạn xem, để không đăng trùng. Đăng nhập, key và tiền vẫn là việc của bạn.
- Kiến thức là những gì AI đọc trước khi lập kế hoạch và viết kịch bản: bạn gõ, thêm từ file .txt, .md, hoặc bảo AI ghi nhớ.
- AI chỉ nói về sản phẩm theo mô tả bạn ghi, và dùng ảnh, clip thật của dự án làm hình cho video. Ghi chú từng file, kèm giây (`0:40 đánh trùm`), để AI chọn đúng đoạn. Clip ngang được đặt vừa khung dọc của Shorts.
- Logo hiện ở góc video và ảnh bìa. Liên kết tự thêm vào mô tả video.
- **Thư mục trên máy** (Dự án > Tư liệu): chọn thư mục của sản phẩm, ví dụ project Unity, thay cho thêm từng file. AI đọc tài liệu (MD, TXT, PDF, DOCX, XLSX, CSV) và bảng dữ liệu rồi ghi vào Kiến thức, tự lấy ảnh, clip, logo đẹp, chụp hình từng mô hình 3D (FBX, OBJ, GLB, GLTF, cần Blender) để biết đó là gì. Mô hình dùng được làm cảnh 3D xoay trong video. Thư mục được xem lại mỗi 30 phút.
  - **Phim 3D**: khi AI đã nhận ra nhân vật của dự án, và máy có Blender, video của dự án là truyện ngắn do chính các nhân vật đó diễn (bơi, đi, vẫy tay, nhìn nhau, nhảy) trong bối cảnh 3D. Nhân vật không cần có xương: YouTool tự uốn lưới, vẽ miệng và mí mắt. Nhân vật tự nói lời thoại, miệng mở theo âm thanh và chữ; mỗi nhân vật được chọn một giọng ElevenLabs hợp tuổi và giới tính rồi giữ nguyên, thiếu giọng thì đổi độ cao của giọng người kể. YouTool dựng trong project Unity của riêng nó. Đổi kiểu ở Dự án > Cài đặt > Kiểu video.
  - YouTool chỉ đọc, không sửa hay xóa gì trong thư mục đó, và không nhận cả ổ đĩa, thư mục người dùng hay thư mục hệ thống.
  - Bỏ qua Library, Backend, thư mục ẩn, file có tên giống khóa hay mật khẩu; chuỗi giống khóa trong nội dung được che trước khi gửi cho AI. Việc che dựa vào mẫu nên không thay được việc cất khóa ở nơi khác.
  - Nội dung đọc được gửi tới bộ não AI đã chọn. Với API key, việc đọc dùng tối đa một nửa hạn mức mỗi ngày, chưa xong thì mai đọc tiếp. Với gói, việc đọc tạm nghỉ khi gói Claude sắp hết lượt.
- **Nhân vật**: xem khuôn mặt từng nhân vật, kéo mắt và miệng về đúng chỗ, nghe thử và chọn giọng.
- **Quay thử**: cho nhân vật diễn một cảnh ngắn để xem giọng, miệng và chuyển động. Cảnh thử không bao giờ được đăng, và quay được cả khi YouTool đang tạm dừng.
- Các dự án chung kênh được xếp giờ đăng cách nhau ít nhất 3 giờ. Ngôn ngữ đặt theo kênh.
- Tạm dừng thì dự án không viết thêm và không đăng. Kết thúc thì hủy các video chưa đăng; mở lại được.
- File nằm trong `data/projects/`. Giới hạn: logo 20 MB, ảnh 40 MB, clip 4 GB.

## Chat để ra lệnh

Nút **Chat với AI** có ở mọi trang. Nhắn bằng lời thường để thêm video, sửa kịch bản, đổi tiêu đề, giờ đăng, mục tiêu, lịch, tạm dừng, chạy tiếp hoặc hỏi tình hình. Mỗi lệnh hiện kết quả thật bên dưới câu trả lời. Duyệt đăng, hủy video, cho AI đọc thêm thư mục, chuyển sang công khai và tắt duyệt tay cần bạn bấm **Xác nhận**. Chat không đổi được khóa API và hạn mức chi tiêu. Mỗi tin nhắn tính vào hạn mức AI trong ngày, và chat vẫn dùng được khi hệ thống đang tạm dừng.

Mỗi tin chỉ gửi cho AI phần kiến thức, tư liệu và kế hoạch liên quan tới câu hỏi. Phần còn lại AI tự tra khi cần, nên dự án lớn không làm mỗi tin tốn thêm nhiều.

Dưới ô nhắn có ba nút:

- **Bộ não đang dùng:** hiện dịch vụ và model, bấm để đổi ngay. Lựa chọn này áp dụng cho mọi việc của YouTool. Dưới mỗi câu trả lời có ghi model đã trả lời.
- **@:** nhắc tới dự án, video, nhân vật, tư liệu hoặc kênh để AI biết bạn nói về cái nào. Nhắc một dự án ở chat chung thì AI làm việc trong dự án đó.
- **Kẹp giấy:** gửi ảnh, clip, PDF, Word, Excel và tệp chữ, tối đa 8 tệp một tin. Cũng có thể dán ảnh hoặc kéo tệp vào. Bảo AI lưu thì tệp vào Tư liệu của dự án.

## Làm ngay

Bấm **⚡ Làm ngay** ở một bước, một video, hoặc nhắn "làm ngay" trong chat thì việc đó chạy trước mọi việc khác. Giờ đăng và việc chờ duyệt giữ nguyên. Dự án đang rảnh mà còn việc thì YouTool tự làm tiếp, mỗi dự án làm sẵn tối đa 5 video chờ đăng. Muốn video dài thì nói số phút, ví dụ "mục tiêu 18 phút", tối đa 30 phút.

## Thử trước, không cần key

**Cài đặt › Bộ não AI**, chọn bộ não **Chạy thử, không cần key**. Thêm một mục tiêu rồi bấm **Bắt đầu chạy**. Phần mềm dựng một Shorts mẫu với tiếng thử và không đăng lên YouTube.

## Kết nối thật

### 1. YouTube

**Cách chính: profile Chrome đã đăng nhập sẵn, không qua API.** Máy chạy YouTool cần có Google Chrome và màn hình.

1. Ở **Cài đặt › Kênh YouTube**, bấm **Mở Chrome để đăng nhập**. Một cửa sổ Chrome riêng mở ra trên máy đang chạy YouTool.
2. Đăng nhập Google như bình thường, vào tới trang YouTube Studio của kênh, rồi đóng cửa sổ. Gmail có một kênh thì YouTool tự nhận, có nhiều kênh thì bạn bấm **Giao cho AI** ở kênh muốn dùng.
3. Bấm **Đăng thử 1 video riêng tư** để kiểm tra trước khi giao cho AI (cần ffmpeg).

- YouTool dùng thư mục profile riêng `data/chrome/`, không dùng profile hằng ngày của bạn: từ bản 136, Chrome không cho điều khiển profile mặc định. Thư mục này chứa phiên đăng nhập, hãy giữ kín.
- Một Gmail nhiều kênh dùng chung một lần đăng nhập. Trước mỗi lần đăng, YouTool chuyển sang kênh cần đăng và hỏi lại Studio đang ở kênh nào. Sai kênh thì dừng, không đăng.
- Mỗi kênh có mục tiêu, chủ đề, lịch, chiến dịch và báo cáo riêng. Có từ hai kênh thì chọn kênh đang xem ở đầu trang. Muốn một kênh chỉ đăng bản dịch của kênh khác thì chọn **Đăng bản dịch của…** ở trang **Kết nối**.
- Hạn mức mỗi ngày dùng chung cho mọi kênh, nên thêm kênh thì có thể cần tăng hạn mức.
- Tới giờ đăng, cửa sổ Chrome tự mở, điền thông tin và đăng. Đừng bấm vào cửa sổ đó.
- Google hỏi xác minh hoặc hết phiên thì YouTool dừng và báo bạn tự làm. YouTool không vượt captcha và không che giấu việc tự động.
- Nếu một lần đăng dừng giữa chừng, video được giữ lại để bạn xem bản nháp trong Studio. YouTool không tự đăng lại để tránh đăng trùng.
- Số liệu lấy từ trang YouTube Studio, gồm lượt hiện, CTR và thời gian xem trong YouTube Analytics. Số nào không đọc được thì để trống, không đoán. AI đọc các số này trước khi lập kế hoạch và viết kịch bản. Kết nối qua API thì chưa có CTR và thời gian xem. Lượt xem kênh là tổng của các video đọc được. Phụ đề rời và tiêu đề đã dịch chưa được đưa lên theo cách này.
- Docker và máy chủ không màn hình chưa dùng được cách này.
- **Rủi ro:** điều khoản YouTube không cho truy cập tự động khi chưa được YouTube đồng ý bằng văn bản. Kênh có thể bị hạn chế. Bạn tự quyết định.
- YouTube đổi giao diện Studio thì sửa bảng `S` ở đầu `app/studio.py`.

**Cách khác: API chính thức.**

**Người dùng** chỉ cần bấm **Đăng nhập bằng Google** ở **Cài đặt › Kênh YouTube**, chọn tài khoản và đồng ý đủ các quyền. Tài khoản phải có sẵn kênh, vì API của Google không tạo được kênh mới.

**Người cài YouTool** làm bước này một lần để nút đó hoạt động:

1. Vào console.cloud.google.com, tạo project, bật **YouTube Data API v3**.
2. Trong **Google Auth Platform**, chọn đối tượng **External**, điền tên ứng dụng và email.
3. Chuyển trạng thái sang **In production**. Nếu để **Testing**, quyền đăng nhập hết hạn sau 7 ngày và kênh sẽ dừng.
4. Trong **Clients**, tạo client loại **Desktop app** và tải file JSON. Nếu chạy sau tên miền HTTPS thì chọn loại **Web application** và thêm đường dẫn `https://TÊN-MIỀN/oauth/callback`.
5. Ở **Cài đặt › Kênh YouTube**, mở **Thiết lập ứng dụng Google** và chọn file đó. File này không được đưa lên GitHub.

Khi chưa được Google xác minh, người dùng sẽ thấy cảnh báo và phải bấm **Advanced** để đi tiếp, tối đa 100 người. Xác minh cần tên miền, trang chủ, chính sách quyền riêng tư và video minh họa: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification

Nếu mở trang quản lý bằng địa chỉ IP từ máy khác, Google không tự quay về được. Hãy chép địa chỉ trên thanh trình duyệt và dán vào ô hiện ra.

Muốn có ảnh bìa riêng và video dài hơn 15 phút, hãy xác minh số điện thoại tại youtube.com/verify.

### 2. Bộ não AI

| Lựa chọn | Đăng nhập | Ghi chú |
|---|---|---|
| Claude Agent | Gói Claude hoặc Claude API key | Claude Agent SDK, tìm được nguồn trên web |
| Codex | Gói ChatGPT hoặc OpenAI API key | Chạy Codex không giao diện, tìm được nguồn trên web |
| Claude API | Claude API key | Gọi thẳng API |
| OpenAI API | API key | OpenAI hoặc mọi dịch vụ có giao diện kiểu OpenAI. Nhớ đổi tên model. Không tự tìm nguồn trên web |
| MCP | Không cần | Claude Code, Codex, Cursor hoặc AI khác tự viết và điều khiển |

Claude Agent và Codex được cài sẵn cùng `requirements.txt`. Dùng API key thì dán vào **Cài đặt › Bộ não AI**. Dùng gói thì đăng nhập một lần trên máy chạy YouTool:

```powershell
.venv\Scripts\python -m app.login claude
.venv\Scripts\python -m app.login codex
```

```bash
docker compose exec youtool /venv/bin/python -m app.login claude
docker compose exec youtool /venv/bin/python -m app.login codex --device-auth
```

`--device-auth` cần được bật trong phần bảo mật của ChatGPT. Sau đó bấm **Lưu và kiểm tra kết nối**.

Khi chạy 24/7 nên dùng API key, có hạn mức tiền mỗi ngày. Với gói, YouTool không tự giới hạn: dùng tới khi nhà cung cấp báo hết lượt rồi đợi giờ mở lại, và không dùng sang phần tính tiền thêm của gói Claude. **Cài đặt › Tài khoản** cho thấy email và gói đang đăng nhập:

- **Claude:** hạn mức của gói tính cho cách dùng cá nhân thông thường, và sản phẩm phục vụ người khác phải dùng API key. Xem https://code.claude.com/docs/en/legal-and-compliance
- **ChatGPT:** OpenAI khuyên dùng API key cho việc tự động, chỉ dùng đăng nhập gói trên máy riêng đáng tin. Xem https://learn.chatgpt.com/docs/auth/ci-cd-auth

**Mỗi bộ não một cấu hình:** cách đăng nhập, model, độ kỹ và tìm trên web lưu riêng cho từng bộ não, đổi qua lại không mất. Ô **Model** liệt kê model mà chính dịch vụ báo là dùng được, có ô tìm. Với dịch vụ kiểu OpenAI thì gõ được cả tên không có trong danh sách.

**Nhiều tài khoản:** bộ não AI, ElevenLabs, ảnh AI, Meshy, Hyper3D và fal.ai đều thêm được nhiều tài khoản, tất cả ở **Cài đặt › Tài khoản**. Gói Claude và ChatGPT thì bấm **Đăng nhập thêm tài khoản**, trang đăng nhập chính thức mở ra và email hiện trong danh sách. Các dịch vụ còn lại chỉ cho phần mềm ngoài dùng API key, nên thêm bằng key.

- API key trả phí: key đầu hết tiền hoặc không dùng được nữa thì YouTool chuyển sang key kế tiếp. Chỉ bị giới hạn tốc độ thì YouTool chờ, không chuyển.
- Gói Claude, ChatGPT và gói miễn phí: bạn tự chọn gói đang dùng. Hết lượt thì YouTool đợi tới giờ mở lại, vì OpenAI cấm lách giới hạn và tài khoản có thể bị khóa.
- **Bộ não dự phòng:** chọn một API key để dùng khi bộ não chính hết lượt.
- Hạn mức mỗi ngày tính chung cho mọi API key, không tính lượt của gói.

### 3. Giọng đọc

Nhập ElevenLabs API key, bấm **Chọn giọng cho từng ngôn ngữ**. Eleven v4, v3 và Flash v2.5 có tiếng Việt. Multilingual v2 thì không.

### 4. Hình ảnh

Phần mềm tự vẽ cảnh chữ, biểu đồ, và cảnh 3D bằng Unity hoặc Blender. Clip AI đi qua fal.ai và mặc định đang tắt vì tính tiền theo clip. Nhạc nền: chép file `.mp3` bạn có quyền dùng vào thư mục `music` trong ổ dữ liệu.

Tất cả nằm trong **Cài đặt > Dựng video**, mỗi công cụ một ô: Unity, Blender, Ảnh AI, Meshy, Hyper3D, ElevenLabs, fal.ai.

**Ảnh AI:** nhập địa chỉ API, model và key của dịch vụ có API kiểu OpenAI (`POST {địa chỉ}/images/generations`), kết quả nhận được ở dạng `text/event-stream` hoặc JSON. Bấm **Lưu và tạo thử 1 ảnh** để xem kết quả ngay. Ảnh được phóng chậm thành cảnh nền.

**Hyper3D qua MCP:** trong ô Hyper3D, bấm **Đăng nhập Hyper3D**. Trang của Hyper3D mở ra để bạn đăng nhập, chọn workspace trả phí và đồng ý, rồi tự quay lại YouTool. Không cần API key, không cần khởi động lại. Phải mở YouTool bằng `localhost` trên máy đang chạy nó, hoặc qua HTTPS với `YOUTOOL_PUBLIC_URL`. Hiện YouTool mới đăng nhập và đọc danh sách công cụ, chưa tạo mô hình qua đường này.

**Mô hình 3D AI:** chọn Meshy hoặc Hyper3D (Rodin), nhập key và model. AI mô tả một vật thể, dịch vụ tạo mô hình, Unity hoặc Blender dựng thành cảnh xoay. Lỗi hoặc hết hạn mức ngày thì cảnh đó thành cảnh chữ. Mô hình đã trả tiền được giữ trong `data/models` và không đặt lại khi khởi động lại.

**Unity:** nếu máy chạy YouTool có Unity Editor từ 2021.3, YouTool ưu tiên dùng nó cho cảnh 3D và nền động của cảnh chữ. YouTool tạo project riêng trong `data/unity`, không đụng vào project của bạn. Kịch bản chỉ đưa số liệu về hình khối, màu và chuyển động, không đưa mã vào Unity. Cần đăng nhập Unity Hub để có giấy phép. Vào **Cài đặt › Dựng hình** bấm **Dựng thử** để kiểm tra, và chọn Unity hay Blender ở cùng trang. Unity lỗi thì YouTool dùng Blender, không có Blender thì dùng cảnh chữ.

**Quay phim nhân vật bằng Blender hay Unity:** chọn ở ô *Quay phim và cảnh 3D bằng*. Blender cho ánh sáng, bóng đổ và bề mặt đẹp hơn nhưng lâu hơn nhiều; Unity nhanh, hợp để thử. Hai bên diễn giống hệt nhau vì dùng chung động tác và máy quay. Để tự động thì YouTool dùng Unity nếu có, không có thì dùng Blender. Truyện tranh xem trước vẫn vẽ bằng Unity khi có. Blender quay dở mà bị tắt thì lần sau quay tiếp từ khung đang dở.

**Máy dựng riêng:** có thể giao cảnh 3D cho máy khác. Máy đó nhận `POST` JSON gồm `objects`, `width`, `height`, `fps`, `frames`, `heading` và trả về một file MP4.

## Nhiều quốc gia

- **Ngôn ngữ có kênh riêng:** kết nối thêm kênh và chọn ngôn ngữ cho nó. Video được dựng lại hoàn toàn và tự đăng.
- **Ngôn ngữ không có kênh riêng:** kênh chính tự có tiêu đề, mô tả và phụ đề đã dịch. File lồng tiếng được tạo sẵn, nhưng bạn phải tự thêm trong YouTube Studio, mục Languages. API của YouTube chưa có chức năng này.
- **Shorts không có kênh riêng:** chỉ dịch tiêu đề và mô tả.

## Điều khiển bằng MCP

**Cài đặt › Nâng cao** có sẵn lệnh cho Claude Code. AI bên ngoài có thể xem số liệu, đặt mục tiêu, viết kịch bản, thêm và hủy video, tạm dừng, viết báo cáo. AI không thể xem khóa, tăng hạn mức chi tiêu hay tự bật lại khi bạn đã tạm dừng.

## Cách phần mềm giữ an toàn cho kênh

- Mỗi kịch bản được chấm lại. Bản không đạt được viết lại một lần, nếu vẫn không đạt thì không đăng: YouTool viết bản mới sau 6 giờ, tối đa 3 lần, rồi bỏ video đó.
- Hết hạn mức ngày thì việc tự dời sang hôm sau.
- Mất kết nối khi đang tải lên thì tải tiếp phần còn lại, không đăng hai lần.
- Sau khi nghỉ lâu, video được giãn ra chứ không đăng dồn.
- Chọn **Tôi duyệt** ở dòng *Video, trước khi đăng* nếu muốn xem từng video.

YouTube tắt kiếm tiền với nội dung sản xuất hàng loạt theo khuôn mẫu (https://support.google.com/youtube/answer/1311392). Phần mềm giảm rủi ro này nhưng không loại bỏ được. Hãy giữ nhịp đăng vừa phải và xem lại những video đầu tiên.

## Dữ liệu

Tất cả nằm trong ổ `youtool-data`. Khóa và quyền đăng nhập được mã hóa bằng `secret.key` cùng ổ, nên hãy giữ kín bản sao lưu. Số liệu lấy qua API của YouTube tự xóa sau 30 ngày, số liệu đọc từ Studio được giữ lại để xem xu hướng.

## Kiểm thử

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -n 4 tests
```

Cần có ffmpeg và phông Noto. Google và ElevenLabs được giả lập, không cần key.
