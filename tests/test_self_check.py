from pathlib import Path

from yandex_music_downloader_ui.gui import self_check


def test_requested() -> None:
    assert self_check.requested([]) == (False, None)
    assert self_check.requested(["--self-check"]) == (True, None)
    assert self_check.requested(["--self-check", "r.txt"]) == (True, Path("r.txt"))


def test_all_checks_pass_from_sources(qapp, tmp_path: Path) -> None:
    report = tmp_path / "report.txt"
    assert self_check.run(report) == 0
    text = report.read_text(encoding="utf-8")
    assert "FAIL" not in text and text.rstrip().endswith("всё в порядке")
    assert text.count("ok   ") == len(self_check.CHECKS)


def test_failure_is_reported(monkeypatch, tmp_path: Path) -> None:
    def broken() -> None:
        raise ImportError("No module named 'cryptography'")

    monkeypatch.setattr(self_check, "CHECKS", (("расшифровка", broken),))
    report = tmp_path / "report.txt"
    assert self_check.run(report) == 1
    text = report.read_text(encoding="utf-8")
    assert "FAIL расшифровка" in text and "ошибок 1" in text
