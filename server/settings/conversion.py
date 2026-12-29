import copy
import json
from typing import Any

from semver import VersionInfo


def _parse_legacy_preset(raw_preset: Any) -> dict[str, Any]:
    if raw_preset is None:
        return {}

    if isinstance(raw_preset, str):
        try:
            parsed = json.loads(raw_preset)
        except (TypeError, ValueError):
            return {}
    else:
        parsed = raw_preset

    if isinstance(parsed, dict):
        return parsed

    return {}


def _convert_image_settings(image_settings: dict[str, Any]) -> dict[str, Any]:
    """Convert flat legacy image settings to conditional enum structure."""
    raw_fmt = str(image_settings.get("file_format") or "png").lower()
    file_format = "jpeg" if raw_fmt in {"jpg", "jpeg"} else "png"

    color_mode = image_settings.get("color_mode", "RGB")
    if file_format == "jpeg":
        nested_in = image_settings.get("jpeg")
        if isinstance(nested_in, dict):
            color_mode = nested_in.get("color_mode", color_mode)
            quality = nested_in.get("quality", 90)
        else:
            quality = image_settings.get("quality", 90)
        if color_mode == "RGBA":
            color_mode = "RGB"
        return {
            "file_format": "jpeg",
            "jpeg": {
                "color_mode": color_mode,
                "quality": quality,
            },
        }

    nested_in = image_settings.get("png")
    if isinstance(nested_in, dict):
        color_mode = nested_in.get("color_mode", color_mode)
        color_depth = str(nested_in.get("color_depth", "8"))
        compression = nested_in.get("compression", 15)
    else:
        color_depth = str(image_settings.get("color_depth", "8"))
        compression = image_settings.get("compression", 15)
    if color_depth not in {"8", "16"}:
        color_depth = "8"
    return {
        "file_format": "png",
        "png": {
            "color_mode": color_mode,
            "color_depth": color_depth,
            "compression": compression,
        },
    }


def _convert_legacy_preset(
    preset: dict[str, Any], background_images: bool
) -> dict[str, Any]:
    """Convert a legacy capture preset dictionary to the profile schema."""
    converted = copy.deepcopy(preset)

    image_settings = converted.get("image_settings")
    if isinstance(image_settings, dict):
        converted["image_settings"] = _convert_image_settings(image_settings)

    shading = converted.get("display_options", {}).get("shading")
    if isinstance(shading, dict):
        shading.pop("render_pass", None)
        shading_type = str(shading.get("type") or "").lower()
        if shading_type:
            shading["type"] = shading_type
        light = shading.pop("light", None)
        studio_light = shading.pop("studio_light", None)
        if shading_type == "solid" and (light or studio_light):
            light_type = str(light or "studio").lower()
            solid = shading.setdefault("solid", {})
            solid["light"] = light_type
            if studio_light:
                normalized_light = (
                    "Default" if studio_light == "DEFAULT" else studio_light
                )
                solid.setdefault(light_type, {})[
                    "studio_light"
                ] = normalized_light
        elif shading_type == "material" and studio_light:
            if str(studio_light).endswith(".exr"):
                shading.setdefault("material", {})[
                    "studio_light"
                ] = studio_light

    resolution = converted.get("resolution")
    if isinstance(resolution, dict):
        width = resolution.get("width")
        height = resolution.get("height")
        maintain_aspect = resolution.get("maintain_aspect_ratio", True)
    elif isinstance(resolution, (list, tuple)) and len(resolution) == 2:
        width, height = resolution
        maintain_aspect = True
    else:
        width = None
        height = None
        maintain_aspect = True

    if not isinstance(width, int) or width < 4:
        width = 1920
    if not isinstance(height, int) or height < 4:
        height = 1080
    converted["resolution"] = {
        "width": width,
        "height": height,
        "maintain_aspect_ratio": maintain_aspect,
    }

    camera_options = dict(converted.get("camera_options") or {})
    camera_options.setdefault("background_images", background_images)
    converted["camera_options"] = camera_options
    converted["additional_presets"] = (
        converted.get("additional_presets") or "{}"
    )
    return converted


def _convert_thumbnail_settings_model_1_1_15(
    overrides: dict[str, Any], version: VersionInfo
) -> None:
    """Migrate legacy ExtractThumbnail presets to profile overrides."""
    if version >= VersionInfo(1, 1, 15):
        return

    publish_settings = overrides.get("publish")
    if not isinstance(publish_settings, dict):
        return
    extract_thumbnail_settings = publish_settings.get("ExtractThumbnail")
    if not isinstance(extract_thumbnail_settings, dict):
        return
    if extract_thumbnail_settings.get("profiles"):
        return

    capture_presets = extract_thumbnail_settings.pop("presets", None)
    parsed_presets = _parse_legacy_preset(capture_presets)
    if not parsed_presets:
        return

    background_images = extract_thumbnail_settings.pop(
        "background_images", False
    )
    extract_thumbnail_settings["profiles"] = [
        {
            "task_types": [],
            "task_names": [],
            "product_names": [],
            "product_base_types": [product_base_type],
            "presets": _convert_legacy_preset(
                preset if isinstance(preset, dict) else {},
                background_images,
            ),
        }
        for product_base_type, preset in parsed_presets.items()
    ]


def _convert_playblast_settings_model_1_1_15(
    overrides: dict[str, Any], version: VersionInfo
) -> None:
    """Migrate legacy ExtractPlayblast presets to profile overrides."""
    if (version.major, version.minor, version.patch) > (1, 1, 15):
        return

    publish_settings = overrides.get("publish")
    if not isinstance(publish_settings, dict):
        return
    extract_playblast_settings = publish_settings.get("ExtractPlayblast")
    if not isinstance(extract_playblast_settings, dict):
        return
    if extract_playblast_settings.get("profiles"):
        return

    capture_presets = extract_playblast_settings.pop("presets", None)
    parsed_presets = _parse_legacy_preset(capture_presets)
    if not parsed_presets:
        return

    default_presets = parsed_presets.get("default")
    if not isinstance(default_presets, dict):
        return

    background_images = extract_playblast_settings.pop(
        "background_images", False
    )
    extract_playblast_settings["profiles"] = [
        {
            "task_types": [],
            "task_names": [],
            "product_names": [],
            "product_base_types": [],
            "presets": _convert_legacy_preset(
                default_presets,
                background_images,
            ),
        }
    ]


def convert_settings_overrides(
    source_version: str,
    overrides: dict[str, Any],
) -> dict[str, Any]:
    version = VersionInfo.parse(source_version)
    _convert_playblast_settings_model_1_1_15(overrides, version)
    _convert_thumbnail_settings_model_1_1_15(overrides, version)
    return overrides
