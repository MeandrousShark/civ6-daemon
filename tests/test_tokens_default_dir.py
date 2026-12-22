"""The default transcripts folder follows the repo folder's name."""

from pathlib import Path

from civ_mcp.scripting.tokens import default_transcripts_dir


def test_default_transcripts_dir_follows_repo_folder(monkeypatch):
    monkeypatch.delenv("CIV_TRANSCRIPTS_DIR", raising=False)
    repo = Path(__file__).resolve().parents[1]
    assert default_transcripts_dir().name == str(repo).replace("/", "-")


def test_transcripts_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("CIV_TRANSCRIPTS_DIR", str(tmp_path))
    assert default_transcripts_dir() == tmp_path
