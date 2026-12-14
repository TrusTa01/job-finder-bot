"""Frames and sound out of a customer's video or audio file, with ffmpeg. Runs only after the virus scan.

The file is a stranger's: ffmpeg gets the input format forced by the extension (a playlist named .mp4 must not make it read
other files of the server), only the `file` protocol, no network when `unshare` allows it, an empty environment without the
bot's secrets, limits on memory, time and output. Any failure gives nothing, never an error."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

DEMUXER = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".webm": "matroska", ".mkv": "matroska", ".avi": "avi",
           ".mp3": "mp3", ".m4a": "mov", ".ogg": "ogg", ".opus": "ogg", ".wav": "wav", ".aac": "aac", ".flac": "flac"}
VIDEO = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO = set(DEMUXER) - VIDEO
MAX_FRAMES = 40
MAX_SECONDS = 20 * 60   # of sound
PIECE = 115             # seconds: the recognizer takes at most 120
LONG = 180              # seconds of video after which only key frames are decoded


def _sandbox() -> None:
    import resource
    for name, value in (("RLIMIT_AS", 1536 * 1024 * 1024), ("RLIMIT_CPU", 600), ("RLIMIT_FSIZE", 200 * 1024 * 1024), ("RLIMIT_CORE", 0)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError):
            pass


def _run(program: str, path: Path, before: list, after: list) -> str | None:
    """stdout of ffmpeg or ffprobe on `path`, None when it failed."""
    exe = shutil.which(program)
    if not exe:
        return None
    cmd = [exe, "-v", "error", "-protocol_whitelist", "file", "-f", DEMUXER[path.suffix.lower()], *before, "-i", str(path.resolve()), *after]
    unshare = shutil.which("unshare")
    if unshare and subprocess.run([unshare, "-rn", "true"], capture_output=True).returncode == 0:
        cmd = [unshare, "-rn", *cmd]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=420, env=env, cwd=str(path.parent),
                              stdin=subprocess.DEVNULL, preexec_fn=_sandbox if os.name == "posix" else None)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def duration(path: Path) -> float:
    """Seconds, 0 when it cannot be told. Screen recordings made by a browser do not state it: the time of the last
    packet is taken then."""
    for entries in ("format=duration", "packet=pts_time"):
        out = _run("ffprobe", path, [], ["-show_entries", entries, "-of", "csv=p=0"])
        times = []
        for line in (out or "").split():
            try:
                times.append(float(line.strip(",")))
            except ValueError:
                pass
        if times:
            return max(times)
    return 0.0


def key_frames(path: Path) -> int:
    out = _run("ffprobe", path, [], ["-select_streams", "v:0", "-show_entries", "packet=flags", "-of", "csv=p=0"])
    return sum(line.startswith("K") for line in (out or "").split())


def frames(path: Path) -> tuple[list[bytes], bool]:
    """(up to MAX_FRAMES jpegs spread over the whole video, repeats of the same picture dropped; whether ffmpeg got to
    the end). What it wrote before it ran out of time is kept."""
    seconds = duration(path)
    step = max(2.0, seconds / MAX_FRAMES) if seconds else 15.0
    picture = (f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{step:.3f})',mpdecimate,"
               "scale=w='min(1920,iw)':h='min(1920,ih)':force_original_aspect_ratio=decrease")
    # a long video decoded in full does not fit into the time on a weak server: take the key frames only, when there
    # are enough of them (some screen recordings have next to none)
    before = ["-skip_frame", "nokey"] if seconds > LONG and key_frames(path) >= seconds / 20 else []
    with tempfile.TemporaryDirectory(dir=path.parent) as out:
        done = _run("ffmpeg", path, before, ["-map", "0:v:0", "-vf", picture, "-fps_mode", "vfr", "-frames:v", str(MAX_FRAMES), "-q:v", "3",
                                             str(Path(out).resolve() / "f%03d.jpg")])
        jpegs = [f.read_bytes() for f in sorted(Path(out).glob("*.jpg"))]
    return [j for j in jpegs if j.endswith(b"\xff\xd9")], done is not None or not jpegs


def sound(path: Path) -> list[bytes]:
    """The first MAX_SECONDS of sound as ogg opus pieces of at most PIECE seconds; empty when there is no sound."""
    with tempfile.TemporaryDirectory(dir=path.parent) as out:
        done = _run("ffmpeg", path, [], ["-map", "0:a:0", "-t", str(MAX_SECONDS), "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k",
                                         "-f", "segment", "-segment_time", str(PIECE), "-reset_timestamps", "1",
                                         str(Path(out).resolve() / "s%03d.ogg")])
        pieces = [] if done is None else [f.read_bytes() for f in sorted(Path(out).glob("*.ogg"))]
    return [piece for piece in pieces if len(piece) > 1000]   # an empty tail of a few hundred bytes is not sound
