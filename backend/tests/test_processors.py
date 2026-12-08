import subprocess
from zipfile import ZipFile

import pytest

from backend.app.config import ROOT
from backend.app.models import Problem
from backend.app.processors import extract, safe_office

from .support import sample_files


def read(path, kind, cfg):
    return extract(
        path, {"source_id": "SOURCE-test", "source_type": kind}, cfg, {"beam_size": 5, "vad_filter": True}
    )


def test_text_without_truncation(tmp_path, cfg):
    path = tmp_path / "context.txt"
    text = "First paragraph.\n\n" + "renew " * 4500
    path.write_text(text, encoding="utf8")
    rows = read(path, "text", cfg)
    assert "".join(r["text"] for r in rows) == text.strip().replace("\n\n", "")
    assert rows[-1]["reference"]["paragraph"] == 2
    assert len(rows) == len({r["segment_id"] for r in rows})


def test_office_extraction(tmp_path, cfg):
    sample_files(tmp_path)
    rows = read(tmp_path / "library.docx", "word", cfg)
    assert [r["text"] for r in rows] == [
        "Lending",
        "Library members must renew borrowed books online.",
        "Staff | List overdue loans",
        "Clarify the reminder schedule.",
    ]
    assert rows[2]["reference"]["table"] == 1 and rows[2]["reference"]["heading"] == "Lending"
    rows = read(tmp_path / "library.xlsx", "excel", cfg)
    assert {r["reference"]["sheet"] for r in rows} == {"Loans", "Staff"}
    assert "B2 Need = Renew borrowed books online" in rows[1]["text"]


def test_csv_blanks_and_quotes(tmp_path, cfg):
    path = tmp_path / "rows.csv"
    path.write_text('A,B,C\n"first, second",,renew\n', encoding="utf8")
    row = read(path, "excel", cfg)[1]
    assert row["text"] == "A2 A = first, second | C2 C = renew"


def test_legacy_excel(cfg):
    rows = read(ROOT / "samples" / "loans.xls", "excel", cfg)
    assert rows[1]["reference"]["sheet"] == "Loans"
    assert "B2 Need = Renew borrowed books online" in rows[1]["text"]


def test_archive_limits(tmp_path, monkeypatch):
    import backend.app.processors as proc

    monkeypatch.setattr(proc, "MAX_EXPANSION", 32)
    path = tmp_path / "fake.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "x" * 33)
    with pytest.raises(Problem, match="expansion"):
        safe_office(path)


@pytest.mark.media
@pytest.mark.parametrize(
    "name,kind", [("library.wav", "audio"), ("library.webm", "voice"), ("library.mp4", "video")]
)
def test_real_speech(name, kind, cfg):
    path = ROOT / ".studio" / "samples" / name
    if not path.exists():
        pytest.skip("Generate synthetic media with scripts/make-media.ps1")
    rows = read(path, kind, cfg)
    assert "renew" in " ".join(r["text"] for r in rows).lower()
    assert all(
        r["reference"]["language"] == "en" and r["reference"]["end_seconds"] > r["reference"]["start_seconds"]
        for r in rows
    )


@pytest.mark.media
def test_no_audio(tmp_path, cfg):
    path = tmp_path / "silent.mp4"
    subprocess.run(
        [cfg.ffmpeg_path, "-loglevel", "error", "-f", "lavfi", "-i", "color=s=64x64:d=0.2", str(path)],
        check=True,
    )
    with pytest.raises(Problem, match="No audio track"):
        read(path, "video", cfg)


def test_whisper_initialization_reuses_model_and_bounds_threads(monkeypatch):
    import sys
    from types import SimpleNamespace

    from backend.app.processors import whisper

    calls = []
    model = object()

    def build(*args, **kwargs):
        calls.append(kwargs)
        return model

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=build))
    whisper.cache_clear()
    try:
        assert whisper("small", "cpu", "int8", 2) is model
        assert whisper("small", "cpu", "int8", 2) is model
        assert len(calls) == 1
        assert calls[0]["cpu_threads"] == 2 and calls[0]["num_workers"] == 1
        assert calls[0]["local_files_only"] is True
    finally:
        whisper.cache_clear()


def test_whisper_memory_failure_is_sanitized(monkeypatch):
    import sys
    from types import SimpleNamespace

    from backend.app.processors import whisper

    def build(*args, **kwargs):
        raise MemoryError("private local path")

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=build))
    whisper.cache_clear()
    with pytest.raises(Problem, match="Insufficient memory") as failure:
        whisper("small", "cpu", "int8", 2)
    assert "private" not in str(failure.value)
