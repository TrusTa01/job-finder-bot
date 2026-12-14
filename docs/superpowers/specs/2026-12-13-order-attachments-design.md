# Reading more customer files (approved by the owner on 2026-12-13)

## Intent
Kwork order cards showed "не открывал" for screenshots, spreadsheets, presentations and videos, so bids were written without them.
In videos the text on screen matters as much as the voice.

## What is read
| Kind | Types | How |
|---|---|---|
| Text | txt, md, csv, html, htm, json, svg, xml, yaml, yml | decoded as text |
| Documents | docx, pdf, xlsx, pptx, odt, ods, odp | standard library (zip + XML), pypdf for pdf |
| Images | png, jpg, jpeg, webp, gif | `deepseek-flash` copies the text and says what is shown |
| Video | mp4, mov, m4v, webm, mkv, avi | frames (ffmpeg) to `deepseek-flash`, sound to DeepSeek ASR |
| Audio | mp3, m4a, ogg, opus, wav, aac, flac | DeepSeek ASR |

Not opened: programs, archives, doc, xls, xlsb.

## Limits
8 files per order (was 3). Documents 5 MB, images 20 MB, video and audio 100 MB. Up to 40 frames spread over the whole video,
first 20 minutes of sound. 40000 characters of all files go to the model, shared between files so one long file cannot push out the rest.

## Safety
ClamAV before anything reads the file, with its size limits raised so a big file is not passed unscanned. ffmpeg gets the input
format forced by the extension (a playlist disguised as mp4 must not make it read local files), only the `file` protocol, no
network, no environment. What a model reads from a file goes only into the attachment text, which is already treated as untrusted.
A file that fails is noted on the card and never stops the pass.

## Approaches
- DeepSeek vision and ASR with ffmpeg (chosen): same key, checked on the server, about 2-3 cents for a 10-minute video.
- Local OCR and Whisper: free, but a 1-core 2 GB server shared by three bots.
- Frames only: loses the voice.

Orders already processed keep their old notes.
