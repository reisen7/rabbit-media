"""Embedded subtitle generation pipeline.

Source: adapted from qinL-cdy/auto_ai_subtitle
https://github.com/qinL-cdy/auto_ai_subtitle
Copyright (c) 2023 qinL-cdy, MIT License.
See THIRD_PARTY_NOTICES.md for the bundled license notice.
"""

import math
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ProgressCallback = Optional[Callable[[str], None]]


# Run the full embedded subtitle generation workflow for one video.
def run_auto_ai_subtitle_job(
    input_path: Path,
    audio_path: Path,
    raw_srt_path: Path,
    translated_srt_path: Path,
    source_language: str,
    target_language: str,
    translate_threads: int,
    hf_model_path: str,
    device: str,
    progress: ProgressCallback = None,
) -> None:
    report(progress, "extracting audio")
    extract_audio(input_path, audio_path)

    report(progress, "running whisper")
    transcribe_to_srt(audio_path, raw_srt_path, source_language, hf_model_path, device)

    report(progress, "translating subtitles")
    translate_srt(raw_srt_path, translated_srt_path, source_language, target_language, translate_threads)

    report(progress, "success")


# Send a progress message when a callback is configured.
def report(progress: ProgressCallback, message: str) -> None:
    if progress:
        progress(message)


# Extract the video's audio track with ffmpeg.
def extract_audio(input_path: Path, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    direct_args = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        str(output_path),
    ]
    result = subprocess.run(direct_args, text=True, capture_output=True, check=False)
    if result.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
        return

    pipe_args = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        "pipe:0",
        "-vn",
        str(output_path),
    ]
    with input_path.open("rb") as input_file:
        fallback = subprocess.run(pipe_args, input=input_file.read(), capture_output=True, check=False)
    if fallback.returncode != 0 or not output_path.exists() or output_path.stat().st_size <= 0:
        details = decode_process_output(fallback.stderr) or decode_process_output(result.stderr)
        raise RuntimeError(details or "ffmpeg audio extraction failed")


# Decode process output from either bytes or text.
def decode_process_output(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore").strip()
    if isinstance(value, str):
        return value.strip()
    return ""


# Transcribe an audio file and write raw SRT output.
def transcribe_to_srt(
    audio_path: Path,
    srt_path: Path,
    language: str,
    hf_model_path: str,
    device: str,
) -> None:
    model = load_whisper_model(hf_model_path, device)
    transcribe_language = None if language == "auto" else language
    result = model.transcribe(str(audio_path), language=transcribe_language)
    segments = result.get("segments") if isinstance(result, dict) else []
    write_srt(segments if isinstance(segments, list) else [], srt_path)


# Load either the default Whisper model or a configured Hugging Face model.
def load_whisper_model(hf_model_path: str, device: str) -> Any:
    try:
        import whisper
    except ImportError as error:
        raise RuntimeError("openai-whisper is not installed; run python -m pip install -r requirements.txt") from error

    if not hf_model_path:
        return whisper.load_model("base", device=device or None)
    return load_hf_whisper_model(hf_model_path, device)


# Load a Hugging Face Whisper checkpoint into OpenAI Whisper.
def load_hf_whisper_model(model_path: str, device: str) -> Any:
    try:
        import torch
        import whisper
    except ImportError as error:
        raise RuntimeError("torch and openai-whisper are required for Hugging Face Whisper models") from error

    hf_state_dict = torch.load(model_path, map_location=torch.device(device or "cpu"))
    for key in list(hf_state_dict.keys()):
        hf_state_dict[hf_to_whisper_state(key)] = hf_state_dict.pop(key)

    whisper_model = whisper.load_model("large", device=device or None)
    whisper_model.load_state_dict(hf_state_dict)
    return whisper_model


# Convert Hugging Face checkpoint keys to OpenAI Whisper state keys.
def hf_to_whisper_state(text: str) -> str:
    replacements = [
        (".layers.", ".blocks."),
        (".self_attn.", ".attn."),
        (".q_proj.", ".query."),
        (".k_proj.", ".key."),
        (".v_proj.", ".value."),
        (".out_proj.", ".out."),
        (".fc1.", ".mlp.0."),
        (".fc2.", ".mlp.2."),
        (".fc3.", ".mlp.3."),
        (".encoder_attn.", ".cross_attn."),
        (".cross_attn.ln.", ".cross_attn_ln."),
        (".embed_positions.weight", ".positional_embedding"),
        (".embed_tokens.", ".token_embedding."),
        ("model.", ""),
        ("attn.layer_norm.", "attn_ln."),
        (".final_layer_norm.", ".mlp_ln."),
        ("encoder.layer_norm.", "encoder.ln_post."),
        ("decoder.layer_norm.", "decoder.ln."),
    ]
    value = text
    for pattern, replacement in replacements:
        value = re.sub(re.escape(pattern), replacement, value)
    return value


# Write Whisper segments to an SRT file.
def write_srt(segments: List[Dict[str, Any]], srt_path: Path) -> None:
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for index, segment in enumerate(segments):
        lines.extend(
            [
                f"{index + 1}\n",
                f"{format_srt_time(float(segment.get('start') or 0))} --> {format_srt_time(float(segment.get('end') or 0))}\n",
                f"{segment.get('text') or ''}\n\n",
            ]
        )
    srt_path.write_text("".join(lines), encoding="utf-8")


# Format seconds as an SRT timestamp.
def format_srt_time(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours = millis // 3_600_000
    millis %= 3_600_000
    minutes = millis // 60_000
    millis %= 60_000
    whole_seconds = millis // 1000
    millis %= 1000
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{millis:03d}"


# Translate SRT text while preserving timing and index lines.
def translate_srt(
    input_srt: Path,
    output_srt: Path,
    source_language: str,
    target_language: str,
    thread_count: int,
) -> None:
    try:
        from translate import Translator
    except ImportError as error:
        raise RuntimeError("translate is not installed; run python -m pip install -r requirements.txt") from error

    lines = input_srt.read_text(encoding="utf-8").splitlines(keepends=True)
    if not lines:
        output_srt.write_text("", encoding="utf-8")
        return

    workers = max(1, min(max(1, thread_count), len(lines)))
    chunk_size = max(1, math.ceil(len(lines) / workers))
    chunks = [lines[index:index + chunk_size] for index in range(0, len(lines), chunk_size)]
    results: Dict[int, List[str]] = {}
    errors: List[Exception] = []
    threads = []

    # Translate one chunk of SRT lines in a worker thread.
    def translate_chunk(index: int, chunk: List[str]) -> None:
        try:
            translator = Translator(from_lang=source_language, to_lang=target_language)
            results[index] = [translate_srt_line(translator, line) for line in chunk]
        except Exception as error:
            errors.append(error)

    for index, chunk in enumerate(chunks):
        thread = threading.Thread(target=translate_chunk, args=(index, chunk))
        thread.start()
        threads.append(thread)

    for thread in threads:
        thread.join()

    if errors:
        raise RuntimeError(str(errors[0]))

    output_lines: List[str] = []
    for index in sorted(results):
        output_lines.extend(results[index])
    output_srt.parent.mkdir(parents=True, exist_ok=True)
    output_srt.write_text("".join(output_lines), encoding="utf-8")


# Translate one SRT text line and preserve non-text lines.
def translate_srt_line(translator: Any, line: str) -> str:
    if line in {"", "\n", "\r\n"}:
        return line

    text = line.rstrip("\r\n")
    if not text:
        return "\n"
    if re.match(r"^[0-9]+$", text):
        return ensure_newline(text)
    if re.match(r"\d{2}:\d{2}:\d{2},\d{3}\s-->\s\d{2}:\d{2}:\d{2},\d{3}", text):
        return ensure_newline(text)

    translated = translator.translate(text)
    return ensure_newline(str(translated or ""))


# Ensure a line ends with a newline.
def ensure_newline(value: str) -> str:
    return value if value.endswith("\n") else f"{value}\n"
