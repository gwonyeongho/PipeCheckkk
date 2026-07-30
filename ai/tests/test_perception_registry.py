import pytest

from pipecheckkk_ai.perception.registry import create_perception_provider


def test_perception_provider_is_selected_by_stable_model_name() -> None:
    provider = create_perception_provider("opencv-pipe")

    assert provider.name == "opencv-pipe"


def test_depth_freespace_provider_is_selected_for_general_navigation() -> None:
    provider = create_perception_provider("depth-freespace")

    assert provider.name == "depth-freespace"


def test_unknown_perception_provider_fails_closed() -> None:
    with pytest.raises(ValueError, match="unknown perception provider"):
        create_perception_provider("made-up-model")
