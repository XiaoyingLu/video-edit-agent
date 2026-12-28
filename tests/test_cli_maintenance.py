from pathlib import Path

from typer.testing import CliRunner

from video_edit_agent.cli import app, maintenance

runner = CliRunner()


def test_validate_artifacts_uses_fast_source_fingerprints_by_default(
    tmp_path: Path, monkeypatch
) -> None:
    captured = {}

    def fake_validate(folder, *, verify_source_content=False):
        captured["folder"] = folder
        captured["verify_source_content"] = verify_source_content
        return []

    monkeypatch.setattr(maintenance, "validate_all_artifacts", fake_validate)
    result = runner.invoke(app, ["validate-artifacts", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert captured == {"folder": tmp_path, "verify_source_content": False}
    assert "Fast sampled source fingerprints were used" in result.output


def test_validate_artifacts_can_force_full_source_content_hashes(
    tmp_path: Path, monkeypatch
) -> None:
    captured = {}

    def fake_validate(folder, *, verify_source_content=False):
        captured["folder"] = folder
        captured["verify_source_content"] = verify_source_content
        return []

    monkeypatch.setattr(maintenance, "validate_all_artifacts", fake_validate)
    result = runner.invoke(
        app, ["validate-artifacts", str(tmp_path), "--verify-source-content"]
    )

    assert result.exit_code == 0, result.output
    assert captured == {"folder": tmp_path, "verify_source_content": True}
    assert "Full SHA-256 source-content verification was enabled" in result.output


def test_validate_artifacts_reports_stale_items_in_strict_mode(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        maintenance,
        "validate_all_artifacts",
        lambda folder, *, verify_source_content=False: (
            [".video-agent/understanding.json: source video changed"]
            if verify_source_content
            else []
        ),
    )

    result = runner.invoke(
        app, ["validate-artifacts", str(tmp_path), "--verify-source-content"]
    )

    assert result.exit_code == 1
    assert "Stale artifacts detected" in result.output
    assert "understanding.json" in result.output


def test_validate_artifacts_help_explains_full_hash_cost() -> None:
    result = runner.invoke(app, ["validate-artifacts", "--help"])

    assert result.exit_code == 0, result.output
    assert "--verify-source-content" in result.output
    assert "reads all source media" in result.output
