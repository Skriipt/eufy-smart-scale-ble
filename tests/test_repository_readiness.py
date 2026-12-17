"""Repository-level consistency checks."""

import json
from pathlib import Path

from custom_components.eufy_smart_scale_ble.model_registry import SUPPORTED_MODELS


def test_manifest_models_match_registry() -> None:
    manifest = json.loads(
        Path("custom_components/eufy_smart_scale_ble/manifest.json").read_text()
    )
    assert {match["local_name"] for match in manifest["bluetooth"]} == set(
        SUPPORTED_MODELS
    )


def test_profile_ui_translations_match_the_english_template() -> None:
    root = Path("custom_components/eufy_smart_scale_ble")

    def load(file):
        return json.loads((root / file).read_text(encoding="utf-8"))

    def keys(node):
        return {
            key: keys(value) if isinstance(value, dict) else None
            for key, value in node.items()
        }

    template = load("strings.json")
    assert template == load("translations/en.json")
    assert keys(template) == keys(load("translations/de.json"))
    assert set(template["selector"]["profile_action"]["options"]) == {
        "none",
        "keep",
        "configure",
        "remove",
    }
