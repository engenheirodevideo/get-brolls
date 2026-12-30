<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <a href="README.es.md">Español</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ru.md">Русский</a> · <strong>Tiếng Việt</strong></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>Tìm đúng cảnh B-roll cho từng câu trong kịch bản của bạn.</strong></p>
  <p><strong>Công cụ chỉnh sửa video bằng AI của kỹ sư video. Dùng được với mọi AI agent và mọi phần mềm dựng phim.</strong></p>
  <p>Bộ công cụ mã nguồn mở dành cho AI agent. Công cụ tìm cảnh quay thật về đúng điều mỗi câu nhắc đến, chỉ cắt đúng khoảnh khắc cần dùng và xếp từng clip vào đúng thư mục, kèm nguồn và thông tin tác giả.<br>Mọi thứ diễn ra như phép màu nhờ những gì chạy phía sau: các lược đồ dữ liệu được đánh phiên bản giữ cho kịch bản, clip, khách hàng và dự án luôn ngăn nắp, để agent của bạn biết có những gì, nằm ở đâu và bước tiếp theo là gì.</p>
  <p>Tác giả: <a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/M%E1%BB%9F%20h%C6%B0%E1%BB%9Bng%20d%E1%BA%ABn%20b%E1%BA%B1ng%20h%C3%ACnh%20%E1%BA%A3nh-FF6A21?style=for-the-badge" alt="Mở hướng dẫn bằng hình ảnh" height="36"></a>
    <br><sub>Từng bước có ảnh chụp màn hình, bản demo tương tác và toàn bộ các lệnh (tiếng Anh).</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="Storyboard của GET B-ROLLS: một cảnh đang mở với khung hình đã ghép, phía trên là cảnh phóng tên lửa của NASA, phía dưới là người dẫn, bên cạnh là câu kịch bản, nguồn, tác giả và mốc thời gian chính xác; bên dưới là thanh để từ chối, yêu cầu sửa hoặc duyệt" width="820"></p>
<p align="center"><sub>Một bộ sưu tập được làm bằng GET B-ROLLS. B-roll: NASA (<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">vụ phóng Artemis I</a>, <a href="https://images.nasa.gov/details/art002e021278">Trái Đất lặn nhìn từ Mặt Trăng</a>, <a href="https://images.nasa.gov/details/as17-147-22526">xe tự hành Mặt Trăng</a>) và Wikimedia Commons (<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">dấu chân Apollo 11</a>, NASA / Buzz Aldrin, phạm vi công cộng).</sub></p>

## Cách tìm B-roll cho từng câu trong kịch bản

Bạn mô tả video cần gì. Agent tìm cảnh quay thật, chọn đúng khoảnh khắc và đặt từng clip vào đúng thư mục, sẵn sàng cho phần mềm dựng phim.

<p align="center"><img src="assets/flow.en.svg" alt="Sơ đồ hoạt động của GET B-ROLLS: yêu cầu, kế hoạch video, tìm kiếm theo từng câu, các lựa chọn có bản xem trước, duyệt, điều kiện sử dụng, tải về có kiểm tra và bàn giao" width="700"></p>

1. **Lên kế hoạch** cho video từ kịch bản hoặc từ những gì bạn kể trong khung chat.
2. **Tìm kiếm** cảnh phù hợp cho từng câu trên YouTube, NASA và Wikimedia Commons, trên Instagram và TikTok qua trình duyệt, hoặc trong tệp của chính bạn.
3. **Xem trước** trên Storyboard: B-roll và bạn trong cùng một khung hình, kèm câu kịch bản, nguồn và tác giả.
4. **Bạn quyết định:** duyệt, yêu cầu sửa hoặc từ chối, trên trình duyệt hoặc trong khung chat.
5. **Cắt clip:** ghi lại điều kiện sử dụng và chỉ cắt đoạn bạn đã duyệt, ở 1080p nếu nguồn có.
6. **Bàn giao** mỗi cảnh một thư mục, kèm tệp `ORIGEM.md` cho biết từng clip đến từ đâu.

## Bạn nhận được gì: công cụ chỉnh sửa video bằng AI với B-roll là vũ khí chính

- **Chỉ đúng khoảnh khắc cần dùng.** Bạn nhận clip đã cắt, không phải cả video.
- **Đúng thứ được nhắc đến.** Đúng người, đúng sản phẩm, đúng sự kiện hay đúng bản tin trong kịch bản, không phải cảnh minh họa chung chung.
- **Mọi thứ đúng chỗ.** Video nào cũng có cùng cấu trúc thư mục, và mỗi khách hàng có thư mục riêng cho bộ nhận diện, âm thanh và nhạc.
- **Clip nào cũng ghi rõ xuất xứ.** Gồm nguồn, tác giả, mốc thời gian và điều kiện sử dụng.
- **Dữ liệu mà agent hiểu được.** Kết quả dạng JSON, [định dạng tệp có tài liệu](docs/SCHEMAS.md) và lệnh `status` cho biết bước tiếp theo.
- **Vẫn là phần mềm bạn quen dùng.** Clip là MP4 H.264 tiêu chuẩn: đưa thẳng vào Premiere Pro, DaVinci Resolve, Final Cut Pro, CapCut hoặc phần mềm khác.

## Cài đặt

Chạy trên macOS, Windows và Linux. Cần Python 3.11 đến 3.14, FFmpeg có `drawtext`, Node 22 trở lên, Git và curl. Lệnh cho từng hệ điều hành có trong [hướng dẫn cài đặt](README.md#0-install-the-whole-stack) (tiếng Anh).

### Claude Code

Dán hai dòng này:

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

Sau đó gọi `/get-brolls:get-brolls-setup`: lệnh này chuẩn bị các công cụ và cho biết còn thiếu gì.

### Trong terminal

Dùng thử mà không cần cài lệnh (cần Node và `uvx`, có sẵn trong [uv](https://docs.astral.sh/uv/)):

```sh
npx getbrolls --help
```

Để dùng hằng ngày:

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex, Gemini CLI và các agent khác

Agent nào chạy được lệnh trong terminal cũng dùng được. [Thêm công cụ dưới dạng skill](README.md#as-a-skill-codex-claude-code-and-other-agents) rồi yêu cầu theo cách nói của bạn, bằng tiếng Việt:

> Dùng GET B-ROLLS để tìm B-roll cho từng câu trong kịch bản này: …

## Những điều nên biết

- Storyboard, kết quả của lệnh và tài liệu đều bằng tiếng Anh. Agent trả lời bạn bằng tiếng Việt. Một số tệp và thư mục giữ tên tiếng Bồ Đào Nha, như `ROTEIRO.md` (kịch bản) và `entrega/` (thư mục bàn giao).
- Công cụ tìm cảnh quay có sẵn, không tạo video bằng AI. Pexels và Pixabay chỉ được dùng khi bạn yêu cầu video stock.
- Bước xem trước có thể tải về tệp làm việc để bạn thấy được chuyển động.
- Công cụ ghi lại nguồn và điều kiện sử dụng nhưng không xin phép bản quyền thay bạn: người làm video chịu trách nhiệm về việc sử dụng.
- Công cụ không dựng timeline và không xuất video hoàn chỉnh. Phần đó vẫn nằm trong phần mềm dựng phim của bạn.
- Tệp dự án nằm trên máy của bạn và công cụ không thu thập dữ liệu sử dụng.

## Đọc thêm

- [B-roll đầu tiên trong 5 phút](README.md#first-b-roll-in-5-minutes) (tiếng Anh)
- [README đầy đủ](README.md) và [sổ tay kèm bài hướng dẫn](docs/MANUAL.md) (tiếng Anh)
- [Báo lỗi hoặc góp ý](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## Tác giả và giấy phép

Do **Bruno Moreira**, [@zbrunomoreira](https://www.instagram.com/zbrunomoreira/) trên Instagram, tạo ra và duy trì. Phần mềm mã nguồn mở theo [giấy phép AGPL-3.0-only](LICENSE).
