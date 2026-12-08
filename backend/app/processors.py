"""Local extraction. Every emitted passage carries its location in the original input."""

import csv
import json
import re
import subprocess
from functools import lru_cache
from zipfile import ZipFile

import xlrd
from docx import Document
from docx.table import Table
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .models import Problem

FORMATS = {
    "word": {".docx"},
    "excel": {".xlsx", ".xls", ".csv"},
    "audio": {".mp3", ".wav", ".m4a", ".webm", ".ogg"},
    "voice": {".webm", ".ogg", ".m4a", ".wav", ".mp4"},
    "video": {".mp4", ".mov", ".mkv", ".webm"},
}
MAX_EXPANSION = 128 * 1024 * 1024
MAX_CHARS = 2_000_000


def safe_office(path):
    with ZipFile(path) as archive:
        contents = archive.infolist()
        if len(contents) > 5000 or sum(x.file_size for x in contents) > MAX_EXPANSION:
            raise Problem("Office archive exceeds the expansion limit.")
        if any(x.flag_bits & 1 for x in contents):
            raise Problem("Encrypted Office files are unsupported.")
        required = "word/document.xml" if path.suffix == ".docx" else "xl/workbook.xml"
        if required not in archive.namelist():
            raise Problem("File contents do not match the Office extension.")


def paragraphs(text):
    for idx, paragraph in enumerate(re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")), 1):
        yield paragraph, {"paragraph": idx}


def word(path):
    safe_office(path)
    heading = ""
    p = t = 0
    for block in Document(path).iter_inner_content():
        if isinstance(block, Table):
            t += 1
            for n, row in enumerate(block.rows, 1):
                yield " | ".join(cell.text for cell in row.cells), dict(table=t, row=n, heading=heading)
        else:
            p += 1
            if block.style and block.style.name.startswith("Heading"):
                heading = block.text[:240]
            yield block.text, dict(paragraph=p, heading=heading)


def tabular(sheet, rows):
    headers = None
    for n, row in enumerate(rows, 1):
        if n > 100000 or len(row) > 2048:
            raise Problem("Worksheet exceeds the supported row or column limit.")
        values = [str(v).strip() if v is not None else "" for v in row]
        if not any(values):
            continue
        cells = []
        for index, value in enumerate(values):
            if value:
                address = get_column_letter(index + 1) + str(n)
                label = headers[index] if headers and index < len(headers) else ""
                cells.append(f"{address} {label} = {value}" if label else f"{address} = {value}")
        yield " | ".join(cells), dict(sheet=sheet, row=n, cells=f"A{n}:{get_column_letter(len(row))}{n}")
        if headers is None:
            headers = values


def spreadsheet(path):
    if path.suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            if "\x00" in f.read(4096):
                raise Problem("CSV must be UTF-8 text.")
            f.seek(0)
            yield from tabular("CSV", csv.reader(f, strict=True))
    elif path.suffix == ".xlsx":
        safe_office(path)
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets:
                sheet.reset_dimensions()
                yield from tabular(sheet.title, sheet.values)
        finally:
            book.close()
    else:
        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            for sheet in book.sheets():
                yield from tabular(sheet.name, (sheet.row_values(i) for i in range(sheet.nrows)))
        finally:
            book.release_resources()


@lru_cache(maxsize=1)
def whisper(name, device, compute, threads=2):
    from faster_whisper import WhisperModel

    try:
        return WhisperModel(
            name,
            device=device,
            compute_type=compute,
            local_files_only=True,
            cpu_threads=threads,
            num_workers=1,
        )
    except MemoryError:
        raise Problem(
            "Insufficient memory to initialize Whisper. Close unused applications and retry."
        ) from None
    except Exception:
        raise Problem(
            "Whisper initialization failed. Check available memory and the configured device. "
            "Configure WHISPER_MODEL with a cached model or local directory."
        ) from None


def media_command(exe, args, timeout):
    try:
        return subprocess.run(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except FileNotFoundError:
        raise Problem("Media tools unavailable. Set FFMPEG_PATH and FFPROBE_PATH or refresh PATH.") from None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise Problem("Media validation or decoding failed. Check the file and its duration.") from None


def speech(path, kind, cfg, prefs):
    # Only local container demuxers. Playlists and network protocols are excluded.
    formats = "mov,matroska,webm,wav,mp3,ogg"
    flags = ["-v", "error", "-protocol_whitelist", "file", "-format_whitelist", formats]
    info = json.loads(
        media_command(
            cfg.ffprobe_path,
            [
                *flags,
                "-show_entries",
                "stream=codec_type,disposition:format=duration,format_name",
                "-of",
                "json",
                str(path),
            ],
            30,
        )
    )
    types = [x["codec_type"] for x in info["streams"]]
    if "audio" not in types:
        raise Problem("No audio track found. Video extraction requires spoken audio.")
    if kind == "video" and "video" not in types:
        raise Problem("This file has no video track. Choose the Audio source.")
    allowed = {
        ".wav": {"wav"},
        ".mp3": {"mp3"},
        ".ogg": {"ogg"},
        ".webm": {"webm", "matroska"},
        ".mkv": {"matroska"},
        ".mp4": {"mov", "mp4"},
        ".m4a": {"mov", "m4a"},
        ".mov": {"mov"},
    }
    if not allowed[path.suffix].intersection(info["format"]["format_name"].split(",")):
        raise Problem("Media container does not match the filename extension.")
    if float(info["format"].get("duration", 0)) > 3600:
        raise Problem("Each recording must be at most one hour.")
    wav = path.with_suffix(".normalized.wav")
    try:
        media_command(
            cfg.ffmpeg_path,
            [
                "-nostdin",
                "-y",
                *flags,
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-t",
                "3601",
                str(wav),
            ],
            180,
        )
        if wav.stat().st_size > 3600 * 32000 + 4096:
            raise Problem("Each recording must be at most one hour.")
        segments, info = whisper(
            cfg.whisper_model, cfg.whisper_device, cfg.whisper_compute_type, cfg.whisper_threads
        ).transcribe(str(wav), beam_size=prefs["beam_size"], vad_filter=prefs["vad_filter"])
        for segment in segments:
            yield (
                segment.text,
                dict(start_seconds=segment.start, end_seconds=segment.end, language=info.language),
            )
    finally:
        wav.unlink(missing_ok=True)


def extract(path, source, cfg, prefs):
    kind = source["source_type"]
    if kind == "text":
        passages = paragraphs(path.read_text(encoding="utf-8"))
    elif kind == "word":
        passages = word(path)
    elif kind == "excel":
        passages = spreadsheet(path)
    else:
        passages = speech(path, kind, cfg, prefs)
    results = []
    size = 0
    for text, ref in passages:
        text = text.strip()
        size += len(text)
        if size > MAX_CHARS or len(results) > 20000:
            raise Problem("Source exceeds the extracted text limit. Split it and submit again.")
        step = min(1500, cfg.chunk_characters // 2)
        for offset in range(0, len(text), step):
            results.append(
                dict(
                    segment_id=f"{source['source_id']}.{len(results) + 1}",
                    source_id=source["source_id"],
                    text=text[offset : offset + step],
                    reference=dict(ref, offset=offset),
                )
            )
    if not results:
        raise Problem("No readable text or spoken words were found in this source.")
    return results
