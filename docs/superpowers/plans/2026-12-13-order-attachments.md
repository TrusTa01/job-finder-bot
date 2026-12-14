# Reading more customer files: plan

Spec: [design](../specs/2026-12-13-order-attachments-design.md). Executed natively, test first.

1. `extract_worker.py`: xlsx, pptx, odt/ods/odp, html/svg and other text types; one zip-bomb check for all zip formats.
2. `llm.py`: `see(images) -> (text, usage)`, `transcribe(audio) -> (text, usage)`, `ATTACH_CHARS = 40000`.
3. `media.py` (new): `frames(path) -> (list[bytes], whole)`, `sound(path) -> list[bytes]` with sandboxed ffmpeg.
4. `attachments.py`: kinds, limits, scan limits, images and media, fair share of the text budget; `process(files, usage=None)`.
5. `run.py`: log the usage. `deployment.md`: ffmpeg.
6. Deploy: ffmpeg on the server, `llm.py` to all three copies, freelance files to copy 1, check on the server with real files.

Review focus:
- a playlist or text file named .mp4: no text, no local file read
- video without sound, or sound that fails: frames are still read
- vision or ASR down: a note on the card, the pass goes on
- a file over ClamAV's limit: not read
- one huge document plus a screenshot: both reach the model
