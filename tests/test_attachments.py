"""Customer files (download, virus scan, text) and the code-level guard on bids. No network, no real antivirus."""
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from jobbot import llm
from jobbot.freelance import attachments, guard, media
from jobbot.freelance.adapters import kwork


def make_docx(path: Path, text: str) -> None:
    body = f'<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", body)


class ExtractTests(unittest.TestCase):
    def test_docx_and_text(self):
        with tempfile.TemporaryDirectory() as d:
            docx, txt = Path(d, "a.docx"), Path(d, "b.txt")
            make_docx(docx, "Нужен бот &amp; админка")
            txt.write_bytes("Привет".encode("cp1251"))
            self.assertEqual(attachments.extract(docx), "Нужен бот & админка")
            self.assertEqual(attachments.extract(txt), "Привет")

    def test_broken_docx_gives_no_text_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d, "x.docx")
            bad.write_bytes(b"not a zip")
            self.assertEqual(attachments.extract(bad), "")

    def test_zip_bomb_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            bomb = Path(d, "bomb.docx")
            with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("word/document.xml", "<w:p>" + "a" * (30 * 1024 * 1024))
            self.assertEqual(attachments.extract(bomb), "")

    def test_worker_runs_without_the_bots_environment(self):
        import os
        os.environ["KWORK_COOKIE_TEST_SECRET"] = "s3cret"
        with tempfile.TemporaryDirectory() as d:
            txt = Path(d, "a.txt")
            txt.write_text("text")
            self.assertEqual(attachments.extract(txt), "text")
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
        self.assertNotIn("KWORK_COOKIE_TEST_SECRET", env)
        del os.environ["KWORK_COOKIE_TEST_SECRET"]


def make_zip(path: Path, members: dict) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in members.items():
            z.writestr(name, body)
    return path


class FormatTests(unittest.TestCase):
    def read(self, name, members=None, raw=None):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, name)
            if members is not None:
                make_zip(path, members)
            else:
                path.write_bytes(raw.encode("utf-8"))
            return attachments.extract(path)

    def test_xlsx_cells_of_every_sheet(self):
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        text = self.read("a.xlsx", {
            "xl/sharedStrings.xml": f"<sst {ns}><si><t>Артикул</t></si><si><r><t>Це</t></r><r><t>на</t></r></si></sst>",
            "xl/worksheets/sheet1.xml": f'<worksheet {ns}><sheetData><row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
                                        f'<row><c t="inlineStr"><is><t>KX-1</t></is></c><c><v>350</v></c></row></sheetData></worksheet>',
            "xl/worksheets/sheet2.xml": f'<worksheet {ns}><sheetData><row><c t="str"><v>второй лист</v></c></row></sheetData></worksheet>',
        })
        self.assertEqual(text, "Артикул | Цена\nKX-1 | 350\nвторой лист")

    def test_pptx_slides_in_order(self):
        ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        slide = lambda t: f"<p:sld {ns}><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>"
        text = self.read("a.pptx", {"ppt/slides/slide10.xml": slide("десятый"), "ppt/slides/slide2.xml": slide("второй")})
        self.assertEqual(text, "второй\nдесятый")

    def test_open_document(self):
        body = "<office:document-content><text:h>Заголовок</text:h><text:p>Пункт &amp; <text:span>два</text:span></text:p></office:document-content>"
        for name in ("a.odt", "a.ods", "a.odp"):
            self.assertEqual(self.read(name, {"content.xml": body}), "Заголовок\nПункт & два")

    def test_html_and_svg_lose_their_markup(self):
        page = "<html><head><style>.a{color:red}</style><script>var x=1</script></head><body><h1>Каталог</h1><p>Цена &lt; 5</p></body></html>"
        self.assertEqual(self.read("a.html", raw=page), "Каталог\nЦена < 5")
        self.assertEqual(self.read("a.svg", raw='<svg><path d="M0 0L1 1"/><text>Кнопка</text></svg>'), "Кнопка")

    def test_xlsx_as_other_programs_write_it(self):
        ns = 'xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        text = self.read("a.xlsx", {
            "xl/SharedStrings.xml": f"<x:sst {ns}><x:si><x:t>Имя</x:t></x:si><x:si/><x:si><x:t>Казань</x:t></x:si></x:sst>",
            "xl/worksheets/sheet.xml": f'<x:worksheet {ns}><x:sheetData><x:row r="1"><x:c r="A1" t="s"><x:v>0</x:v></x:c>'
                                       f'<x:c r="B1" t="s"><x:v>2</x:v></x:c></x:row></x:sheetData></x:worksheet>',
        })
        self.assertEqual(text, "Имя | Казань")

    def test_xlsx_empty_cells_keep_their_column_and_dates_are_dates(self):
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        text = self.read("a.xlsx", {
            "xl/styles.xml": f'<styleSheet {ns}><numFmts><numFmt numFmtId="164" formatCode="dd/mm/yyyy"/></numFmts>'
                             f'<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/></cellXfs></styleSheet>',
            "xl/worksheets/sheet1.xml": f'<worksheet {ns}><sheetData><row><c r="A1" t="str"><v>KX-1</v></c><c r="C1"><v>5</v></c>'
                                        f'<c r="D1" s="1"><v>46005</v></c><c r="E1" s="2"><v>46006</v></c></row></sheetData></worksheet>',
        })
        self.assertEqual(text, "KX-1 | | 5 | 14.12.2025 | 15.12.2025")

    def test_a_big_honest_sheet_is_read_from_the_top(self):
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        row = '<row><c t="str"><v>товар со складским остатком</v></c></row>'
        text = self.read("a.xlsx", {"xl/worksheets/sheet1.xml": f"<worksheet {ns}><sheetData>{row * 500000}</sheetData></worksheet>"})
        self.assertTrue(text.startswith("товар со складским остатком\nтовар"), text[:80])

    def test_cells_tabs_and_breaks_do_not_glue_words(self):
        self.assertEqual(self.read("a.html", raw="<table><tr><th>Тариф</th><th>Цена</th></tr><tr><td>10</td><td>500</td></tr></table>"),
                         "Тариф Цена\n10 500")
        body = "<w:document><w:p><w:t>Цена</w:t><w:tab/><w:t>500</w:t><w:br/><w:t>Срок</w:t></w:p></w:document>"
        self.assertEqual(self.read("a.docx", {"word/document.xml": body}), "Цена 500\nСрок")

    def test_utf16_text(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "a.csv")
            path.write_bytes("Цена;500".encode("utf-16"))
            self.assertEqual(attachments.extract(path), "Цена;500")

    def test_json_is_plain_text(self):
        self.assertEqual(self.read("a.json", raw='{"a": 1}'), '{"a": 1}')

    def test_zip_bomb_in_a_spreadsheet(self):
        self.assertEqual(self.read("a.xlsx", {"xl/worksheets/sheet1.xml": "a" * (30 * 1024 * 1024)}), "")


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
USAGE = ("order_see", "deepseek-flash", "none", 10, 5, 0.001)


class MediaProcessTests(unittest.TestCase):
    """Images, video and sound: what goes to the model and what the card says. The models and ffmpeg are replaced."""

    def setUp(self):
        self.old = (attachments._download, attachments.scan, attachments.settings.get, llm.see, llm.transcribe, media.frames, media.sound)
        attachments.settings.get = lambda name, default="": "cookie" if name == "KWORK_COOKIE" else default
        self.verdict, self.data, self.seen = ("clean", ""), PNG, []
        attachments.scan = lambda path: self.verdict
        attachments._download = lambda url, dest, cookie, max_bytes: dest.write_bytes(self.data)

        def see(images):
            self.seen.append(images)
            return "Текст с экрана", USAGE
        llm.see = see
        llm.transcribe = lambda audio: ("сказано " + audio.decode(), ("order_hear", "asr", "none", 0, 0, 0.002))
        media.frames = lambda path: ([b"\xff\xd8frame1", b"\xff\xd8frame2"], True)
        media.sound = lambda path: [b"one", b"two"]

    def tearDown(self):
        attachments._download, attachments.scan, attachments.settings.get, llm.see, llm.transcribe, media.frames, media.sound = self.old

    def f(self, name, size=1000):
        return {"name": name, "size": size, "url": "https://kwork.ru/files/uploaded/x/" + name}

    def test_screenshot_is_read_by_the_model(self):
        usage = []
        note, text = attachments.process([self.f("shot.PNG")], usage)
        self.assertEqual(note, "shot.PNG: проверен антивирусом, прочитан")
        self.assertEqual(text, "[Файл shot.PNG]\nТекст с экрана")
        self.assertEqual(self.seen, [[("image/png", PNG)]])
        self.assertEqual(usage, [USAGE])

    def test_infected_picture_never_reaches_the_model(self):
        self.verdict = ("infected", "X")
        attachments.process([self.f("a.png")])
        self.assertEqual(self.seen, [])

    def test_a_file_that_only_calls_itself_a_picture_is_not_sent(self):
        self.data = b"MZ not a picture"
        note, text = attachments.process([self.f("a.jpg")])
        self.assertEqual((self.seen, text), ([], ""))
        self.assertIn("не прочитал", note)

    def test_video_gives_the_screen_and_the_voice(self):
        usage = []
        note, text = attachments.process([self.f("v.mp4", 50 * 1024 * 1024)], usage)
        self.assertIn("прочитан (кадры и голос)", note)
        self.assertIn("[Файл v.mp4, на экране]\nТекст с экрана", text)
        self.assertIn("[Файл v.mp4, голос, авторасшифровка]\nсказано one сказано two", text)
        self.assertEqual([m for m, _ in self.seen[0]], ["image/jpeg", "image/jpeg"])
        self.assertEqual(len(usage), 3)

    def test_video_without_sound_still_gives_the_screen(self):
        media.sound = lambda path: []
        note, text = attachments.process([self.f("v.mp4")])
        self.assertIn("прочитан (только кадры)", note)
        self.assertNotIn("голос", text)

    def test_voice_survives_a_dead_vision_model_and_nothing_is_raised(self):
        def dead(images):
            raise RuntimeError("down")
        llm.see = dead
        note, text = attachments.process([self.f("v.mp4"), self.f("a.png")])
        self.assertIn("v.mp4: проверен антивирусом, прочитан (только голос, часть пропущена", note)
        self.assertIn("a.png: не прочитал (модель не ответила)", note)
        self.assertIn("сказано one", text)

    def test_a_long_screen_text_does_not_cut_off_the_voice(self):
        llm.see = lambda images: ("э" * 40000, USAGE)
        _, text = attachments.process([self.f("v.mp4")])
        self.assertIn("сказано one сказано two", text)
        self.assertLessEqual(len(text), llm.ATTACH_CHARS)

    def test_frames_go_to_the_model_in_batches(self):
        media.frames = lambda path: ([b"\xff\xd8f"] * 23, True)
        attachments.process([self.f("v.mp4")])
        self.assertEqual([len(batch) for batch in self.seen], [10, 10, 3])

    def test_one_dead_piece_of_sound_keeps_the_others(self):
        def hear(audio):
            if audio == b"one":
                raise RuntimeError("down")
            return "слышно", ("order_hear", "asr", "none", 0, 0, 0.002)
        llm.transcribe = hear
        note, text = attachments.process([self.f("a.mp3")])
        self.assertIn("слышно", text)
        self.assertIn(attachments.MODEL_DOWN, note)

    def test_frames_that_do_not_cover_the_video_are_said_so(self):
        media.frames = lambda path: ([b"\xff\xd8f"], False)
        note, _ = attachments.process([self.f("v.mp4")])
        self.assertIn("кадры не со всего видео", note)

    def test_an_unexpected_error_in_reading_stops_nothing(self):
        def broken(images):
            raise TypeError("content is null")
        llm.see = broken
        note, text = attachments.process([self.f("a.png"), self.f("v.mp3")])
        self.assertIn("a.png: не прочитал (ошибка)", note)
        self.assertIn("сказано one", text)

    def test_reading_stops_when_the_time_for_one_order_is_up(self):
        old = attachments.DEADLINE
        attachments.DEADLINE = -1
        try:
            note, _ = attachments.process([self.f("a.png")])
        finally:
            attachments.DEADLINE = old
        self.assertIn("не хватило времени", note)
        self.assertEqual(self.seen, [])

    def test_audio_has_no_frames(self):
        media.frames = lambda path: self.fail("no frames for sound")
        note, text = attachments.process([self.f("voice.m4a")])
        self.assertIn("прочитан", note)
        self.assertEqual(text, "[Файл voice.m4a, авторасшифровка]\nсказано one сказано two")

    def test_limits_by_kind(self):
        attachments._download = lambda *a: self.fail("must not download")
        note, _ = attachments.process([self.f("a.png", 21 * 1024 * 1024), self.f("a.mp4", 101 * 1024 * 1024), self.f("a.xlsx", 6 * 1024 * 1024)])
        self.assertIn("больше 20 МБ", note)
        self.assertIn("больше 100 МБ", note)
        self.assertIn("больше 5 МБ", note)

    def test_eight_files_are_read(self):
        note, _ = attachments.process([self.f(f"{i}.png") for i in range(10)])
        self.assertEqual(len(self.seen), 8)
        self.assertIn("ещё файлов: 2", note)

    def test_a_long_document_does_not_push_out_the_screenshot(self):
        attachments._download = lambda url, dest, cookie, max_bytes: dest.write_bytes(
            PNG if dest.suffix == ".png" else ("д" * 40000).encode("utf-8"))
        _, text = attachments.process([self.f("long.txt"), self.f("shot.png")])
        self.assertLessEqual(len(text), llm.ATTACH_CHARS)
        self.assertGreater(len(text), llm.ATTACH_CHARS - 1000)
        self.assertIn("Текст с экрана", text)

    def test_the_card_says_which_file_did_not_go_whole(self):
        attachments._download = lambda url, dest, cookie, max_bytes: dest.write_bytes(
            PNG if dest.suffix == ".png" else ("д" * 40000).encode("utf-8"))
        note, _ = attachments.process([self.f("long.txt"), self.f("shot.png")])
        self.assertEqual(note, "long.txt: проверен антивирусом, прочитан (не весь текст: слишком длинный); shot.png: проверен антивирусом, прочитан")

    def test_the_time_limit_holds_inside_one_video(self):
        clock = [0.0]
        old = attachments.time.monotonic
        attachments.time.monotonic = lambda: clock[0]
        self.addCleanup(setattr, attachments.time, "monotonic", old)

        def see(images):
            clock[0] += attachments.DEADLINE + 1
            return "экран", USAGE
        llm.see = see
        llm.transcribe = lambda audio: self.fail("the time is up")
        media.frames = lambda path: ([b"\xff\xd8f"] * 23, True)
        note, text = attachments.process([self.f("v.mp4")])
        self.assertIn("не всё: не хватило времени", note)
        self.assertIn("экран", text)


class ModelCallTests(unittest.TestCase):
    """see() and transcribe() against a fake HTTP answer."""

    def answer(self, status, data):
        from types import SimpleNamespace
        calls = []

        def post(url, **kw):
            calls.append(url)
            return SimpleNamespace(status_code=status, json=lambda: data)
        old = llm.requests.post, llm.time.sleep
        llm.requests.post, llm.time.sleep = post, lambda s: None
        self.addCleanup(lambda: (setattr(llm.requests, "post", old[0]), setattr(llm.time, "sleep", old[1])))
        return calls

    def test_a_cut_off_answer_is_still_used(self):
        self.answer(200, {"choices": [{"message": {"content": "начало текста"}, "finish_reason": "length"}], "usage": {}})
        self.assertEqual(llm.see([("image/png", b"x")])[0], "начало текста")

    def test_odd_answers_are_runtime_errors(self):
        for data in ({"choices": []}, {"choices": [{"message": {"content": None}}]}, []):
            self.answer(200, data)
            with self.assertRaises(RuntimeError):
                llm.see([("image/png", b"x")])
        self.answer(200, {"text": "да", "duration_ms": None})
        self.assertEqual(llm.transcribe(b"x")[0], "да")

    def test_a_refused_picture_is_not_asked_three_times(self):
        calls = self.answer(400, {})
        with self.assertRaises(RuntimeError):
            llm.see([("image/png", b"x")])
        self.assertEqual(len(calls), 1)


class StoreAfterFailureTests(unittest.TestCase):
    """A model that was down while the files were read must not fix that note forever."""

    def run_draft(self, note, chat_up):
        from jobbot.freelance import run
        stored = []
        old = attachments.process, run.orders.update, run.llm.screen_order, run.store.log_usage, run.alerts.recovered
        run.alerts.recovered = lambda *a: None
        attachments.process = lambda files, usage=None: (note, "")
        run.orders.update = lambda db, order_id, **fields: stored.append(fields)

        def screen(profile, order):
            if not chat_up:
                raise RuntimeError("down")
            return {"fit": "no"}, ("order_screen", "m", "none", 0, 0, 0)
        run.llm.screen_order, run.store.log_usage = screen, lambda *a: None
        try:
            run.draft_order(None, {"id": "1", "files": '[{"name": "a.png"}]', "attach_note": None, "attach_text": None}, "p", {})
        except RuntimeError:
            pass
        finally:
            attachments.process, run.orders.update, run.llm.screen_order, run.store.log_usage, run.alerts.recovered = old
        return stored

    def test_nothing_is_stored_while_the_model_is_down(self):
        self.assertEqual(self.run_draft(f"a.png: не прочитал ({attachments.MODEL_DOWN})", chat_up=False), [])

    def test_the_note_is_stored_once_the_order_goes_on(self):
        note = f"a.png: не прочитал ({attachments.MODEL_DOWN})"
        self.assertEqual(self.run_draft(note, chat_up=True), [{"attach_note": note, "attach_text": ""}])


class ScanLimitTests(unittest.TestCase):
    def test_a_file_over_the_scanners_limits_is_unchecked_not_clean_and_not_a_virus(self):
        from types import SimpleNamespace
        old = attachments._scanner, attachments.subprocess.run
        seen = []

        def run(cmd, **kw):
            seen.extend(cmd)
            return SimpleNamespace(returncode=1, stdout="f: Heuristics.Limits.Exceeded.MaxFileSize FOUND\n")
        attachments._scanner, attachments.subprocess.run = lambda: "clamscan", run
        try:
            self.assertEqual(attachments.scan(Path("f"))[0], "unchecked")
        finally:
            attachments._scanner, attachments.subprocess.run = old
        self.assertIn("--alert-exceeds-max=yes", seen)
        self.assertIn("--max-filesize=101M", seen)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class FfmpegTests(unittest.TestCase):
    def make(self, path, *args):
        subprocess.run(["ffmpeg", "-v", "error", *args, str(path)], check=True)

    def test_frames_and_sound_of_a_video(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d, "v.mp4")
            self.make(video, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=12",
                      "-f", "lavfi", "-i", "sine=duration=12", "-pix_fmt", "yuv420p", "-shortest")
            (frames, whole), sound = media.frames(video), media.sound(video)
        self.assertTrue(whole)
        self.assertTrue(3 <= len(frames) <= media.MAX_FRAMES, len(frames))
        self.assertTrue(all(f.startswith(b"\xff\xd8") for f in frames))
        self.assertEqual(len(sound), 1)
        self.assertTrue(sound[0].startswith(b"OggS"))

    def test_a_still_picture_gives_one_frame_and_no_sound(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d, "v.mp4")
            self.make(video, "-f", "lavfi", "-i", "color=white:size=320x240:rate=10:duration=12", "-pix_fmt", "yuv420p")
            self.assertEqual(len(media.frames(video)[0]), 1)
            self.assertEqual(media.sound(video), [])

    def test_a_recording_without_a_stated_length_is_covered_to_the_end(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d, "v.webm")
            with open(video, "wb") as out:   # written to a pipe, as a browser does: no duration in the header
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=5:duration=900",
                                "-c:v", "libvpx", "-f", "webm", "pipe:1"], check=True, stdout=out)
            self.assertAlmostEqual(media.duration(video), 900, delta=2)

    def test_a_long_recording_with_one_key_frame_is_still_covered(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d, "v.mp4")
            self.make(video, "-f", "lavfi", "-i", "testsrc=size=160x120:rate=5:duration=400", "-pix_fmt", "yuv420p",
                      "-c:v", "libx264", "-g", "100000", "-sc_threshold", "0")
            self.assertGreater(len(media.frames(video)[0]), 20)

    def test_a_clip_of_half_a_second_still_gives_a_frame(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d, "v.mp4")
            self.make(video, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=0.5", "-pix_fmt", "yuv420p")
            self.assertEqual(len(media.frames(video)[0]), 1)

    def test_long_sound_is_cut_into_pieces_the_recognizer_takes(self):
        with tempfile.TemporaryDirectory() as d:
            audio = Path(d, "a.mp3")
            self.make(audio, "-f", "lavfi", "-i", "sine=duration=250")
            self.assertEqual(len(media.sound(audio)), 3)

    def test_a_playlist_named_mp4_reads_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            secret = Path(d, "secret.mp4")
            self.make(secret, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=2", "-pix_fmt", "yuv420p")
            for body in (f"ffconcat version 1.0\nfile '{secret.as_posix()}'\n",
                         f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{secret.as_posix()}\n#EXT-X-ENDLIST\n"):
                fake = Path(d, "fake.mp4")
                fake.write_text(body)
                self.assertEqual((media.frames(fake)[0], media.sound(fake)), ([], []))


class ProcessTests(unittest.TestCase):
    """The order of the checks: type, size, login, download, scan, only then reading."""

    def setUp(self):
        self._dl, self._scan, self._cookie = attachments._download, attachments.scan, attachments.settings.get
        attachments.settings.get = lambda name, default="": "cookie" if name == "KWORK_COOKIE" else default
        self.verdict = ("clean", "")
        attachments.scan = lambda path: self.verdict

        def download(url, dest, cookie, max_bytes):
            make_docx(dest, "Задача из файла") if dest.suffix == ".docx" else dest.write_text("Задача из файла")
        attachments._download = download

    def tearDown(self):
        attachments._download, attachments.scan, attachments.settings.get = self._dl, self._scan, self._cookie

    def f(self, name="t.docx", size=1000):
        return {"name": name, "size": size, "url": "https://kwork.ru/files/uploaded/x/" + name}

    def test_clean_file_is_read(self):
        note, text = attachments.process([self.f()])
        self.assertIn("прочитан", note)
        self.assertIn("Задача из файла", text)

    def test_infected_file_is_not_read(self):
        self.verdict = ("infected", "Win.Test.EICAR")
        note, text = attachments.process([self.f()])
        self.assertIn("ВИРУС", note)
        self.assertEqual(text, "")

    def test_unchecked_file_is_not_read(self):
        self.verdict = ("unchecked", "антивирус не установлен")
        note, text = attachments.process([self.f()])
        self.assertEqual(text, "")
        self.assertIn("не читал", note)

    def test_unsafe_types_and_big_files_are_never_downloaded(self):
        attachments._download = lambda *a: self.fail("must not download")
        note, text = attachments.process([self.f("run.exe"), self.f("a.zip"), self.f("big.pdf", 9 * 1024 * 1024)])
        self.assertEqual(text, "")
        self.assertEqual(note.count("не открывал"), 3)

    def test_login_page_means_login_needed(self):
        def redirect(url, dest, cookie, max_bytes):
            raise attachments.LoginNeeded("/projects/1")
        attachments._download = redirect
        with self.assertRaises(attachments.LoginNeeded):
            attachments.process([self.f()])

    def fetch(self, *answers):
        """Runs the real _download against the given (status, location, body) answers; returns (bytes, requests made)."""
        asked, left = [], list(answers)

        class Answer:
            def __init__(self, status, location, body):
                self.status_code, self.headers, self.body = status, {"location": location} if location else {}, body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def raise_for_status(self):
                pass

            def iter_content(self, size):
                return [self.body]

        def get(url, headers, **kw):
            asked.append((url, headers.get("Cookie")))
            return Answer(*left.pop(0))
        old, attachments.requests.get = attachments.requests.get, get
        try:
            with tempfile.TemporaryDirectory() as d:
                self._dl("https://kwork.ru/files/uploaded/a/t.docx", Path(d, "f"), "secret")
                return Path(d, "f").read_bytes(), asked
        finally:
            attachments.requests.get = old

    def test_file_served_from_the_cdn_is_not_a_logout(self):
        data, asked = self.fetch((302, "https://cdn-edge.kwork.ru/files/uploaded/a/t.docx", b""), (200, "", b"file"))
        self.assertEqual(data, b"file")
        self.assertEqual(asked[1], ("https://cdn-edge.kwork.ru/files/uploaded/a/t.docx", None))  # the CDN gets no cookie

    def test_redirect_back_to_the_site_is_a_logout(self):
        for location in ("/projects/1", "/login", "https://kwork.ru/login"):
            with self.assertRaises(attachments.LoginNeeded):
                self.fetch((302, location, b""))

    def test_redirect_elsewhere_is_neither_followed_nor_a_logout(self):
        for location in ("https://evil.example/f", "https://kwork.ru.evil.example/f", "http://cdn-edge.kwork.ru/f", ""):
            with self.assertRaises(ValueError):
                self.fetch((302, location, b""))

    def test_redirect_loop_ends(self):
        with self.assertRaises(ValueError):
            self.fetch(*[(302, "https://cdn-edge.kwork.ru/f", b"")] * 10)

    def test_no_cookie_no_download(self):
        attachments.settings.get = lambda name, default="": default
        attachments._download = lambda *a: self.fail("must not download")
        note, _ = attachments.process([self.f()])
        self.assertIn("нет входа", note)

    def test_link_must_be_kwork(self):
        with self.assertRaises(ValueError):
            self._dl("https://evil.example/f.docx", Path("x"), "c")
        with self.assertRaises(ValueError):
            self._dl("http://kwork.ru/files/uploaded/a", Path("x"), "c")


class ProxyTests(unittest.TestCase):
    def test_proxy_and_user_agent_come_from_env(self):
        old = attachments.settings.get
        try:
            attachments.settings.get = lambda name, default="": {"PROXY_URL": "socks5://u:p@h:1", "KWORK_USER_AGENT": "UA/1"}.get(name, default)
            self.assertEqual(attachments.proxies()["https"], "socks5h://u:p@h:1")
            self.assertEqual(attachments.user_agent(), "UA/1")
            attachments.settings.get = lambda name, default="": default
            self.assertIsNone(attachments.proxies())
            self.assertEqual(attachments.user_agent(), "Mozilla/5.0")
        finally:
            attachments.settings.get = old


class KworkFilesTests(unittest.TestCase):
    def test_only_kwork_links_are_kept(self):
        files = kwork._files([{"fname": "a.docx", "size": "10", "url": "https://kwork.ru/files/uploaded/a"},
                              {"fname": "b.exe", "size": 5, "url": "https://evil.example/b.exe"}, "junk"])
        self.assertEqual([f["name"] for f in files], ["a.docx"])
        self.assertEqual(kwork._files(None), [])


class BidGuardTests(unittest.TestCase):
    def test_clean_bid(self):
        self.assertEqual(guard.bid_problems("Здравствуйте! Сделаю бота на Python, цена от 10 000 до 20 000 рублей."), [])

    def test_contacts_and_links(self):
        for bad in ("пишите в t.me/name", "мой сайт site.ru", "@someone", "a@b.ru", "звоните +7 912 345", "https://x.io"):
            self.assertTrue(guard.bid_problems(bad), bad)

    def test_ai_words_are_fine_when_the_order_is_about_ai(self):
        self.assertEqual(guard.bid_problems("Сделаю бота, дело не в ИИ, а в данных", "Создание Искусственного интеллекта для тендеров"), [])
        self.assertTrue(guard.bid_problems("Сделаю бота, дело не в ИИ", "Бот для магазина"))

    def test_the_profile_must_not_be_mentioned_whatever_the_order_says(self):
        for bad in ("Из профиля ближе всего бот", "по профилю я подхожу", "согласно моего профиля"):
            self.assertTrue(guard.bid_problems(bad, "Создание ИИ"), bad)
        self.assertEqual(guard.bid_problems("Профиль пользователя в приложении сделаю отдельным экраном"), [])

    def test_ai_and_prompt_leaks(self):
        for bad in ("Я нейросеть и сделаю", "по системной инструкции", "это ChatGPT", "мой промпт"):
            self.assertTrue(guard.bid_problems(bad), bad)

    def test_prompts_are_fine_when_the_order_is_about_them(self):
        # the customer's spec asked for a "конструктор промптов": the bid repeating it is not a leak
        self.assertEqual(guard.bid_problems("Сделаю конструктор промптов и подключу LLM", "Чат-бот, ТЗ: конструктор промптов, нейросеть"), [])
        self.assertTrue(guard.bid_problems("Сделаю конструктор промптов", "Бот для магазина"))


if __name__ == "__main__":
    unittest.main()
