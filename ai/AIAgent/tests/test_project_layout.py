from pathlib import Path


def test_user_implemented_ai_is_grouped_without_other_team_modules() -> None:
    agent = Path(__file__).resolve().parents[1]
    root = agent.parent

    assert (agent / "pyproject.toml").is_file()
    assert (agent / "src" / "pipecheckkk_ai" / "api.py").is_file()
    assert (agent / "src" / "pipecheckkk_ai" / "progress_summary.py").is_file()
    assert (
        agent
        / "src"
        / "pipecheckkk_ai"
        / "decision"
        / "qwen2_5_vl_3b_instruct_awq"
        / "adapter.py"
    ).is_file()
    assert (agent / "src" / "pipecheckkk_ai" / "perception" / "yolo.py").is_file()
    assert (agent / "src" / "pipecheckkk_ai_v2" / "policy.py").is_file()
    assert (agent / "tests" / "test_progress_summary.py").is_file()
    assert (agent / "tests" / "test_yolo.py").is_file()
    assert (root / "3d_gsplat" / "README.md").is_file()
    assert (root / "llm_report" / "README.md").is_file()
    assert (root / "yolo_detection" / "README.md").is_file()
    assert not (agent / "3d_gsplat").exists()
    assert not (agent / "llm_report").exists()
    assert not (agent / "yolo_detection").exists()

    for legacy_directory in ("src", "tests", "configs", "contracts", "scripts"):
        assert not (root / legacy_directory).exists()
