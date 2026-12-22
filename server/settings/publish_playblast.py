import json
from ayon_server.exceptions import BadRequestException
from ayon_server.settings import (
    BaseSettingsModel,
    SettingsField,
    task_types_enum,
)
from pydantic import validator


def get_shading_type_enum():
    return [
        {"label": "Material", "value": "material"},
        {"label": "Solid", "value": "solid"},
        {"label": "Wireframe", "value": "wireframe"},
        {"label": "Rendered", "value": "rendered"},
    ]


def get_shading_light_enum():
    return [
        {"label": "Studio", "value": "studio"},
        {"label": "Flat", "value": "flat"},
        {"label": "Matcap", "value": "matcap"},
    ]


def get_hdri_studio_light_enum():
    return [
        {"label": "City", "value": "city.exr"},
        {"label": "Courtyard", "value": "courtyard.exr"},
        {"label": "Forest", "value": "forest.exr"},
        {"label": "Interior", "value": "interior.exr"},
        {"label": "Night", "value": "night.exr"},
        {"label": "Studio", "value": "studio.exr"},
        {"label": "Sunrise", "value": "sunrise.exr"},
        {"label": "Sunset", "value": "sunset.exr"},
    ]


def get_studio_light_enum():
    return [
        {"label": "Default", "value": "Default"},
        {"label": "Basic", "value": "basic.sl"},
        {"label": "Outdoor", "value": "outdoor.sl"},
        {"label": "Paint", "value": "paint.sl"},
        {"label": "Rim", "value": "rim.sl"},
        {"label": "Studio", "value": "studio.sl"}
    ]


def get_matcap_light_enum():
    return [
        {"label": "Bright", "value": "basic_bright.exr"},
        {"label": "Dark", "value": "basic_dark.exr"},
        {"label": "Grey", "value": "basic_grey.exr"},
        {"label": "Side", "value": "basic_side.exr"},
        {"label": "Brush Thumbnail Preview",
         "value": "brush_thumbnail_preview.exr"},
        {"label": "Ceramic Dark", "value": "ceramic_dark.exr"},
        {"label": "Ceramic LightBulb", "value": "ceramic_lightbulb.exr"},
        {"label": "Check Gradient", "value": "check_gradient.exr"},
        {"label": "Check Normal", "value": "check_normal+y.exr"},
        {"label": "Check Reflection Horizontal", "value": "check_reflection_horizontal.exr"},
        {"label": "Check Reflection Vertical", "value": "check_reflection_vertical.exr"},
        {"label": "Check Rim Dark", "value": "check_rim_dark.exr"},
        {"label": "Check Rim Light", "value": "check_rim_light.exr"},
        {"label": "Clay Brown", "value": "clay_brown.exr"},
        {"label": "Clay Green", "value": "clay_green.exr"},
        {"label": "Clay Studio", "value": "clay_studio.exr"},
        {"label": "Clay Warm", "value": "clay_warm.exr"},
        {"label": "Fullmetal", "value": "fullmetal.exr"},
        {"label": "Hard Surface Grey", "value": "hard_surface_grey.exr"},
        {"label": "Hard Surface Red", "value": "hard_surface_red.exr"},
        {"label": "Metal Bronze", "value": "metal_bronze.exr"},
        {"label": "Metal Carpaint", "value": "metal_carpaint.exr"},
        {"label": "Pearl", "value": "pearl.exr"},
        {"label": "Red Wax", "value": "red_wax.exr"},
        {"label": "Resin", "value": "resin.exr"},
        {"label": "Toon Dark", "value": "toon_dark.exr"},
        {"label": "Toon Light", "value": "toon_light.exr"},
    ]


def get_flat_enum():
    return [
        {"label": "Default", "value": "Default"},
    ]


def get_color_type_enum():
    return [
        {"label": "Material", "value": "MATERIAL"},
        {"label": "Object", "value": "OBJECT"},
        {"label": "Random", "value": "RANDOM"},
        {"label": "Vertex", "value": "VERTEX"},
        {"label": "Texture", "value": "TEXTURE"},
        {"label": "Single", "value": "SINGLE"},
    ]


def get_png_color_mode_enum():
    return [
        {"label": "RGB", "value": "RGB"},
        {"label": "RGBA", "value": "RGBA"},
        {"label": "BW", "value": "BW"},
    ]


def get_png_color_depth_enum():
    return [
        {"label": "8", "value": "8"},
        {"label": "16", "value": "16"},
    ]


def get_jpeg_color_mode_enum():
    return [
        {"label": "RGB", "value": "RGB"},
        {"label": "BW", "value": "BW"},
    ]


def get_file_format_enum():
    return [
        {"label": "png", "value": "png"},
        {"label": "jpeg", "value": "jpeg"},
    ]


def get_shading_render_pass_enum():
    return [
        {"label": "Combined", "value": "COMBINED"},
        {"label": "Emission", "value": "EMISSION"},
        {"label": "Environment", "value": "ENVIRONMENT"},
        {"label": "Shadow", "value": "SHADOW"},
        {"label": "Ambient Occlusion", "value": "AO"},
        {"label": "Normal", "value": "NORMAL"},
        {"label": "Mist", "value": "MIST"},
        {"label": "Diffuse Light", "value": "DIFFUSE_LIGHT"},
        {"label": "Diffuse Color", "value": "DIFFUSE_COLOR"},
        {"label": "Specular Light", "value": "SPECULAR_LIGHT"},
        {"label": "Specular Color", "value": "SPECULAR_COLOR"},
    ]


class PNGImageSetting(BaseSettingsModel):
    _layout = "expanded"
    color_mode: str = SettingsField(
        "RGB",
        title="Color Mode",
        enum_resolver=get_png_color_mode_enum,
    )
    color_depth: str = SettingsField(
        "8",
        title="Color Depth",
        enum_resolver=get_png_color_depth_enum,
    )
    compression: int = SettingsField(
        15,
        title="Compression",
        ge=0,
        le=100,
    )


class JPEGImageSetting(BaseSettingsModel):
    _layout = "expanded"
    color_mode: str = SettingsField(
        "RGB",
        title="Color Mode",
        enum_resolver=get_jpeg_color_mode_enum,
    )
    quality: int = SettingsField(
        90,
        title="Quality",
        ge=0,
        le=100,
    )


class ImageSetting(BaseSettingsModel):
    _layout = "expanded"
    file_format: str = SettingsField(
        "png",
        title="File Format",
        enum_resolver=get_file_format_enum,
        conditional_enum=True,
    )
    png: PNGImageSetting = SettingsField(
        default_factory=PNGImageSetting,
        title="PNG",
    )
    jpeg: JPEGImageSetting = SettingsField(
        default_factory=JPEGImageSetting,
        title="JPEG",
    )


class OverlaySetting(BaseSettingsModel):
    _layout = "expanded"
    show_overlays: bool = SettingsField(False, title="Show Overlays")
    show_ortho_grid: bool = SettingsField(False, title="Show Ortho Grid")
    show_floor: bool = SettingsField(False, title="Show Floor")
    show_axis_x: bool = SettingsField(False, title="Show X Axis")
    show_axis_y: bool = SettingsField(False, title="Show Y Axis")
    show_axis_z: bool = SettingsField(False, title="Show Z Axis")
    show_wireframes: bool = SettingsField(False, title="Show Wireframes")
    wireframe_opacity: float = SettingsField(1.0, title="Wireframe Opacity")
    show_text: bool = SettingsField(False, title="Show Overlay Text")
    show_stats: bool = SettingsField(False, title="Show Scene Stats")
    show_cursor: bool = SettingsField(False, title="Show 3D Cursor")
    show_annotation: bool = SettingsField(True, title="Show Annotations")
    show_extras: bool = SettingsField(True, title="Show Extras Object details")
    show_relationship_lines: bool = SettingsField(False, title="Show Relationship Lines")
    show_outline_selected: bool = SettingsField(False, title="Show Outline Selected ")
    show_motion_paths: bool = SettingsField(False, title="Show Motion Paths")
    show_object_origins: bool = SettingsField(False, title="Show Object Origins")
    show_bones: bool = SettingsField(False, title="Show Bones")


class StudioLightModel(BaseSettingsModel):
    _layout = "expanded"
    studio_light: str = SettingsField(
        "Default",
        title="Studio Light",
        enum_resolver=get_studio_light_enum
    )


class FlatLightModel(BaseSettingsModel):
    _layout = "expanded"
    studio_light: str = SettingsField(
        "Default",
        title="Flat Light",
        enum_resolver=get_flat_enum
    )


class MatcapModel(BaseSettingsModel):
    _layout = "expanded"
    studio_light: str = SettingsField(
        "basic_bright.exr",
        title="Matcap Light",
        enum_resolver=get_matcap_light_enum
    )


class MaterialModeSettings(BaseSettingsModel):
    _layout = "expanded"
    studio_light: str = SettingsField(
        "forest.exr",
        title="HDRI Studio Light",
        enum_resolver=get_hdri_studio_light_enum,
    )

class SolidModeSettings(BaseSettingsModel):
    _layout = "expanded"
    light: str = SettingsField(
        "studio",
        title="Light",
        enum_resolver=get_shading_light_enum,
        conditional_enum=True
    )
    studio: StudioLightModel = SettingsField(
        default_factory=StudioLightModel, title="Studio"
    )
    flat: FlatLightModel = SettingsField(
        default_factory=FlatLightModel, title="Flat"
    )
    matcap: MatcapModel = SettingsField(
        default_factory=MatcapModel, title="Matcap"
    )


class ShadingSetting(BaseSettingsModel):
    _layout = "expanded"
    type: str = SettingsField(
        "rendered",
        title="Shading Type",
        enum_resolver=get_shading_type_enum,
        conditional_enum=True,
    )
    solid: SolidModeSettings = SettingsField(
        default_factory=SolidModeSettings,
        title="Solid",
    )
    material: MaterialModeSettings = SettingsField(
        default_factory=MaterialModeSettings,
        title="Material"
    )
    color_type: str = SettingsField(
        "MATERIAL",
        title="Color Type",
        enum_resolver=get_color_type_enum
    )
    render_pass: str = SettingsField(
        "COMBINED",
        title="Render Pass",
        enum_resolver=get_shading_render_pass_enum
    )
    use_scene_lights: bool = SettingsField(True, title="Scene Lights")
    use_scene_world: bool = SettingsField(True, title="Scene World")
    show_xray: bool = SettingsField(False, title="Show X-Ray")
    show_shadows: bool = SettingsField(False, title="Show Shadows")
    show_cavity: bool = SettingsField(False, title="Show Cavity")


class DisplayOptionsSetting(BaseSettingsModel):
    _layout = "expanded"
    shading: ShadingSetting = SettingsField(
        default_factory=ShadingSetting,
        title="Shading Options"
    )
    overlay: OverlaySetting = SettingsField(
        default_factory=OverlaySetting,
        title="Overlay Options"
    )
    show_gizmo: bool = SettingsField(False, title="Show Gizmo")


class ResolutionSetting(BaseSettingsModel):
    _layout = "expanded"
    width: int = SettingsField(1920, title="Width", ge=4)
    height: int = SettingsField(1080, title="Height", ge=4)
    maintain_aspect_ratio: bool = SettingsField(True, title="Maintain Aspect Ratio")


class CameraOptionsSetting(BaseSettingsModel):
    background_images: bool = SettingsField(False, title="Show Background Images")


class CapturePresetSetting(BaseSettingsModel):
    image_settings: ImageSetting = SettingsField(
        default_factory=ImageSetting,
        title="Image Compression Settings",
        section="Image Compression Settings")
    resolution: ResolutionSetting = SettingsField(
        default_factory=ResolutionSetting,
        title="Resolution Settings",
        section="Resolution Settings"
    )
    display_options: DisplayOptionsSetting = SettingsField(
        default_factory=DisplayOptionsSetting,
        title="Display Options",
        section="Display Options")
    camera_options: CameraOptionsSetting = SettingsField(
        default_factory=CameraOptionsSetting,
        title="Camera Options",
        section="Camera Options"
    )
    additional_presets: str = SettingsField(
        "{}",
        title="Additional Presets",
        widget="textarea",
        syntax="json",
    )

    @validator("additional_presets")
    def validate_json(cls, value):
        if not value.strip():
            return "{}"
        try:
            converted_value = json.loads(value)
            success = isinstance(converted_value, dict)
        except json.JSONDecodeError:
            success = False

        if not success:
            raise BadRequestException(
                "The attributes can't be parsed as JSON object"
            )
        return value


class PlayblastProfilesModel(BaseSettingsModel):
    _layout = "expanded"
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list, title="Task names"
    )
    product_names: list[str] = SettingsField(
        default_factory=list, title="Products names"
    )
    product_base_types: list[str] = SettingsField(
        default_factory=list, title="Product Base Types"
    )
    presets: CapturePresetSetting = SettingsField(
        default_factory=CapturePresetSetting,
        title="Capture Preset"
    )


class ExtractPlayblastModel(BaseSettingsModel):
    enabled: bool = SettingsField(True, title="Enabled")
    optional: bool = SettingsField(True, title="Optional")
    active: bool = SettingsField(True, title="Active")
    presets: str = SettingsField(
        "", title="DEPRECATED! Please use \"Profiles\" below. Presets",
        widget="textarea"
    )
    profiles: list[PlayblastProfilesModel] = SettingsField(
        default_factory=list,
        title="Profiles"
    )



DEFAULT_PLAYBLAST_SETTING = {
    "enabled": True,
    "optional": True,
    "active": True,
    "presets": json.dumps(
        {
            "default": {
                "image_settings": {
                    "file_format": "PNG",
                    "color_mode": "RGB",

                },
                "display_options": {
                    "shading": {
                        "type": "MATERIAL",
                        "render_pass": "COMBINED"
                    },
                    "overlay": {
                        "show_overlays": False
                    }
                }
            }
        },
        indent=4
        ),
    "profiles": [
        {
            "task_types": [],
            "task_names": [],
            "product_names": [],
            "product_base_types": [],
            "presets": {
                "image_settings": {
                    "file_format": "png",
                    "png": {
                        "color_mode": "RGB",
                        "color_depth": "8",
                        "compression": 15,
                    },
                },
                "resolution": {
                    "width": 1920,
                    "height": 1080,
                    "maintain_aspect_ratio": True,
                },
                "display_options": {
                    "shading": {
                        "type": "material",
                    },
                    "overlay": {
                        "show_overlays": False,
                        "show_ortho_grid": False,
                        "show_floor": False,
                        "show_axis_x": False,
                        "show_axis_y": False,
                        "show_axis_z": False,
                        "show_wireframes": False,
                        "wireframe_opacity": 1.0,
                        "show_text": False,
                        "show_stats": False,
                        "show_cursor": False,
                        "show_annotation": False,
                        "show_extras": False,
                        "show_relationship_lines": False,
                        "show_outline_selected": False,
                        "show_motion_paths": False,
                        "show_object_origins": False,
                        "show_bones": False,
                    },
                    "show_gizmo": False,
                },
                "camera_options": {
                    "background_images": False,
                },
                "additional_presets": "{}",
            },
        }
    ]
}


DEFAULT_THUMBNAIL_SETTING = {
    "enabled": True,
    "optional": True,
    "active": True,
    "presets": json.dumps(
        {
            "model": {
                "image_settings": {
                    "file_format": "PNG",
                    "color_mode": "RGB"
                },
                "display_options": {
                    "shading": {
                        "light": "STUDIO",
                        "studio_light": "Default",
                        "type": "SOLID",
                        "color_type": "OBJECT",
                        "show_xray": False,
                        "show_shadows": False,
                        "show_cavity": True
                    },
                    "overlay": {
                        "show_overlays": False
                    }
                }
            },
            "rig": {
                "image_settings": {
                    "file_format": "PNG",
                    "color_mode": "RGB"
                },
                "display_options": {
                    "shading": {
                        "light": "STUDIO",
                        "studio_light": "Default",
                        "type": "SOLID",
                        "color_type": "OBJECT",
                        "show_xray": True,
                        "show_shadows": False,
                        "show_cavity": False
                    },
                    "overlay": {
                        "show_overlays": True,
                        "show_ortho_grid": False,
                        "show_floor": False,
                        "show_axis_x": False,
                        "show_axis_y": False,
                        "show_axis_z": False,
                        "show_text": False,
                        "show_stats": False,
                        "show_cursor": False,
                        "show_annotation": False,
                        "show_extras": False,
                        "show_relationship_lines": False,
                        "show_outline_selected": False,
                        "show_motion_paths": False,
                        "show_object_origins": False,
                        "show_bones": True
                    }
                }
            }
        },
        indent=4,
    ),
    "profiles": [
        {
            "task_types": [],
            "task_names": [],
            "product_names": [],
            "product_base_types": ["model", "review"],
            "presets": {
                "image_settings": {
                    "file_format": "png",
                    "png": {
                        "color_mode": "RGB",
                        "color_depth": "8",
                        "compression": 15,
                    },
                },
                "resolution": {
                    "width": 1920,
                    "height": 1080,
                    "maintain_aspect_ratio": True,
                },
                "display_options": {
                    "shading": {
                        "type": "solid",
                        "solid": {
                            "light": "studio",
                            "studio": {
                                "studio_light": "Default",
                            },
                        },
                        "color_type": "OBJECT",
                        "show_xray": False,
                        "show_shadows": False,
                        "show_cavity": True,
                    },
                    "overlay": {
                        "show_overlays": False,
                        "show_ortho_grid": False,
                        "show_floor": False,
                        "show_axis_x": False,
                        "show_axis_y": False,
                        "show_axis_z": False,
                        "show_wireframes": False,
                        "wireframe_opacity": 1.0,
                        "show_text": False,
                        "show_stats": False,
                        "show_cursor": False,
                        "show_annotation": False,
                        "show_extras": False,
                        "show_relationship_lines": False,
                        "show_outline_selected": False,
                        "show_motion_paths": False,
                        "show_object_origins": False,
                        "show_bones": False,
                    },
                    "show_gizmo": False,
                },
                "camera_options": {
                    "background_images": False,
                },
                "additional_presets": "{}",
            },
        },
        {
            "task_types": [],
            "task_names": [],
            "product_names": [],
            "product_base_types": ["rig"],
            "presets": {
                "image_settings": {
                    "file_format": "png",
                    "png": {
                        "color_mode": "RGB",
                        "color_depth": "8",
                        "compression": 15,
                    },
                },
                "resolution": {
                    "width": 1920,
                    "height": 1080,
                    "maintain_aspect_ratio": True,
                },
                "display_options": {
                    "shading": {
                        "type": "solid",
                        "solid": {
                            "light": "studio",
                            "studio": {
                                "studio_light": "Default",
                            },
                        },
                        "color_type": "OBJECT",
                        "show_xray": True,
                        "show_shadows": False,
                        "show_cavity": False,
                    },
                    "overlay": {
                        "show_overlays": True,
                        "show_ortho_grid": False,
                        "show_floor": False,
                        "show_axis_x": False,
                        "show_axis_y": False,
                        "show_axis_z": False,
                        "show_wireframes": False,
                        "wireframe_opacity": 1.0,
                        "show_text": False,
                        "show_stats": False,
                        "show_cursor": False,
                        "show_annotation": False,
                        "show_extras": False,
                        "show_relationship_lines": False,
                        "show_outline_selected": False,
                        "show_motion_paths": False,
                        "show_object_origins": False,
                        "show_bones": True,
                    },
                    "show_gizmo": False,
                },
                "camera_options": {
                    "background_images": False,
                },
                "additional_presets": "{}",
            },
        }
    ]
}
