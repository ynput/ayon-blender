import json
from pydantic import validator
from ayon_server.exceptions import BadRequestException
from ayon_server.settings import BaseSettingsModel, SettingsField


def validate_json_dict(value):
    if not value.strip():
        return "{}"
    try:
        converted_value = json.loads(value)
        success = isinstance(converted_value, dict)
    except json.JSONDecodeError:
        success = False

    if not success:
        raise BadRequestException(
            "Environment's can't be parsed as json object"
        )
    return value


class ValidatePluginModel(BaseSettingsModel):
    enabled: bool = SettingsField(True)
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")


def evaluation_mode_enum():
    return [
        {"label": "Render", "value": "RENDER"},
        {"label": "Viewport", "value": "VIEWPORT"},
    ]


def export_textures_mode_enum():
    return [
        {"label": "Preserve", "value": "PRESERVE"},
        {"label": "Keep", "value": "KEEP"},
        {"label": "New", "value": "NEW"},
    ]


def extract_model_usd_overrides_enum():
    return [
        {"label": "Convert Orientation", "value": "convert_orientation"},
        {"label": "Export Animation", "value": "export_animation"},
        {"label": "Export Hair", "value": "export_hair"},
        {"label": "Export UV Maps", "value": "export_uvmaps"},
        {"label": "Export Normals", "value": "export_normals"},
        {"label": "Export Materials", "value": "export_materials"},
        {"label": "Export Mesh Colors", "value": "export_mesh_colors"},
        {"label": "Generate Preview Surface", "value": "generate_preview_surface"},
        {"label": "Generate MaterialX Network", "value": "generate_materialx_network"},
        {"label": "Export Textures Mode", "value": "export_textures_mode"},
        {"label": "Use Instancing", "value": "use_instancing"},
    ]


class ExtractUSDModel(BaseSettingsModel):
    convert_orientation: bool = SettingsField(
        False,
        title="Convert Orientation",
        description="Convert Orientation settings for USD export"
    )
    export_animation: bool = SettingsField(
        False,
        title="Animation",
        description="Whether to export animation data or not."
    )
    export_hair: bool = SettingsField(
        False,
        title="Hair",
        description="Whether to export hair/fur systems or not."
    )
    export_uvmaps: bool = SettingsField(
        True,
        title="UV Maps",
        description="Whether to export UV map data or not."
    )
    export_normals: bool = SettingsField(
        True,
        title="Normals",
        description="Whether to export normal data or not."
    )
    export_materials: bool = SettingsField(
        True,
        title="Materials",
        description="Whether to export material assignments and data or not."
    )
    export_mesh_colors: bool = SettingsField(
        True,
        title="Mesh Colors",
        description="Whether to export mesh color data or not."
    )
    generate_preview_surface: bool = SettingsField(
        True,
        title="Generate Preview Surface",
        description=(
            "Whether to generate a preview surface for the exported geometry or not."
        )
    )
    generate_materialx_network: bool = SettingsField(
        False,
        title="Generate MaterialX Network",
        description=(
            "Whether to generate a MaterialX network for the exported materials or not."
        )
    )
    export_textures_mode: str = SettingsField(
        "KEEP",
        enum_resolver=export_textures_mode_enum,
        title="Export Textures Mode",
        description=(
            "Mode for exporting textures in USD export. "
            "Keep: reference existing texture paths (exports only generated/packed textures). "
            "Preserve: reference existing texture paths without overwriting existing files. "
            "New: copy all textures next to the exported USD."
        ),
    )
    use_instancing: bool = SettingsField(
        True,
        title="Instancing",
        description="Whether to use USD instancing for duplicated objects or not."
    )
    overrides: list[str] = SettingsField(
        default_factory=list,
        enum_resolver=extract_model_usd_overrides_enum,
        title="Exposed Overrides",
        description=(
            "Expose the attribute in this list to the user when publishing."
        )
    )


class AlembicEvaluationModeModel(BaseSettingsModel):
    subdiv_schema: bool = SettingsField(
        False,
        title="Alembic Mesh Subdiv Schema",
        description=(
            "Export Meshes using Alembic's subdivision schema.\n"
            "Enabling this includes creases with the export but excludes the"
            " mesh's normals. Enabling this usually result in smaller file"
            " size due to lack of normals."
        )
    )
    evaluation_mode: str = SettingsField(
        "RENDER",
        enum_resolver=evaluation_mode_enum,
        title="Evaluation Mode",
        description=(
            "Default evaluation mode for Alembic exports.\n"
            "For Alembic export determines visibility of objects, "
            "modifier settings, and other areas where there are "
            "different settings for viewport and rendering."
        )
    )


class ValidateFileSavedModel(BaseSettingsModel):
    enabled: bool = SettingsField(False, title="ValidateFileSaved")
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")


class ExtractBlendActionModel(BaseSettingsModel):
    enabled: bool = SettingsField(True)
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")
    compress: bool = SettingsField(True, title="Compress")


class ExtractBlendModel(BaseSettingsModel):
    enabled: bool = SettingsField(True)
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")
    families: list[str] = SettingsField(
        default_factory=list,
        title="Families"
    )
    compress: bool = SettingsField(True, title="Compress")
    pack_textures: bool = SettingsField(
        True,
        title="Pack Textures",
        description=(
            "When enabled publishing the .blend file will also pack the "
            "textures into the file, which can increase the file size "
            "significantly but ensures all textures are included with "
            "the publish. This may however impact performance through "
            "some renderers."
        )
    )


class ExtractBlendAnimationModel(BaseSettingsModel):
    enabled: bool = SettingsField(True)
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")
    compress: bool = SettingsField(False, title="Compress")


class ExtractPlayblastModel(BaseSettingsModel):
    enabled: bool = SettingsField(True)
    optional: bool = SettingsField(False, title="Optional")
    active: bool = SettingsField(False, title="Active")
    presets: str = SettingsField("", title="Presets", widget="textarea")
    compress: bool = SettingsField(False, title="Compress")
    background_images: bool = SettingsField(
        False, title="Background Images",
        description=(
            "When enabled, publishing the playblast will also include background images in the capture. "
            "Only active for Blender 5.2 or newer."
        )
    )
    @validator("presets")
    def validate_json(cls, value):
        return validate_json_dict(value)


class PublishPluginsModel(BaseSettingsModel):
    ValidateAbsoluteDataBlockPaths: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Absolute Data Block Paths",
        description="Checks if external data having absolute file path.",
        section="General Validators"
    )
    ValidateNoAnimation: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate No Animation",
        description="Checks if objects have no animation data.",
    )
    ValidateCameraZeroKeyframe: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Camera Zero Keyframe",
        description="Checks if a keyframe is set on frame zero - mostly used when loading in Unreal Engine shifting the first keyframe to zero.",
    )
    ValidateFileSaved: ValidateFileSavedModel = SettingsField(
        default_factory=ValidateFileSavedModel,
        title="Validate File Saved",
        description="Checks if workfile changes have been saved, forcing user to perform save action if not.",
    )
    ValidateInstanceEmpty: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Instance is not Empty",
        description="Checks for empty publish instances which could result in no data when published.",
    )
    ValidateMeshHasUvs: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Mesh Has Uvs",
        description="Checks for geometry having UV set defined.",
        section="Model Validators"
    )
    ValidateMeshNoNegativeScale: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Mesh No Negative Scale",
        description="Checks for object scaling in negative values which is prohibited then.",
    )
    ValidateModelMeshUvMap1: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Model Mesh Has UV map named map1",
        description="Checks if objects have a UV set named 'map1' meeting Maya standards.",
    )
    ValidateTransformZero: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Transform Zero",
        description="Checks all objects transforms are zero values.",
    )
    ValidateNoColonsInName: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate No Colons In Name",
        description="Checks for invalid naming format containing `:` within name - mostly when exporting to Unreal Engine.",
    )
    ValidateUSDNoPackedImages: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate USD No Packed Images",
        description="Checks that materials of USD products do not use packed images, which the USD export can't reference.",
    )
    ValidateRenderCameraIsSet: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Render Camera Is Set",
        description="Checks for renderable camera when using Render.",
        section="Render Validators"
    )
    ValidateDeadlinePublish: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Render Output for Deadline",
        description="Checks render output folder naming and if matching workfile and version.",
    )
    ValidateFrameRange: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Frame Range",
        description="Checks if scene frame range matches AYON project values for the context.",
    )
    ValidateResolutionSetting: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Resolution Setting",
        description="Checks if the resolution setting matches AYON project values for the context.",
    )
    ValidateSceneColorspace: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Validate Scene Colorspace",
        description="Checks the scene display, view, exposure, gamma and working space match the workfile color management settings.",
    )
    ExtractBlend: ExtractBlendModel = SettingsField(
        default_factory=ExtractBlendModel,
        title="Extract Blend",
        section="Extractors"
    )
    ExtractFBX: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract FBX"
    )
    ExtractABC: AlembicEvaluationModeModel = SettingsField(
        default_factory=AlembicEvaluationModeModel,
        title="Extract ABC"
    )
    ExtractModelABC: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Model ABC"
    )
    ExtractAnimationABC: AlembicEvaluationModeModel = SettingsField(
        default_factory=AlembicEvaluationModeModel,
        title="Extract Animation ABC"
    )
    ExtractBlendAnimation: ExtractBlendAnimationModel = SettingsField(
        default_factory=ExtractBlendAnimationModel,
        title="Extract Blend Animation"
    )
    ExtractBlendAction: ExtractBlendActionModel = SettingsField(
        default_factory=ExtractBlendActionModel,
        title="Extract Blend (Action)"
    )
    ExtractAnimationFBX: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Animation FBX"
    )
    ExtractCamera: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Camera"
    )
    ExtractCameraABC: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Camera as ABC"
    )
    ExtractLayout: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Layout (JSON)"
    )
    ExtractThumbnail: ExtractPlayblastModel = SettingsField(
        default_factory=ExtractPlayblastModel,
        title="Extract Thumbnail"
    )
    ExtractPlayblast: ExtractPlayblastModel = SettingsField(
        default_factory=ExtractPlayblastModel,
        title="Extract Playblast"
    )
    ExtractUSD: ExtractUSDModel = SettingsField(
        default_factory=ExtractUSDModel,
        title="Extract USD"
    )
    ExtractModelUSD: ValidatePluginModel = SettingsField(
        default_factory=ValidatePluginModel,
        title="Extract Model USD"
    )


DEFAULT_BLENDER_PUBLISH_SETTINGS = {
    "ValidateAbsoluteDataBlockPaths": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateNoAnimation": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateCameraZeroKeyframe": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ValidateFileSaved": {
        "enabled": True,
        "optional": False,
        "active": True
    },
    "ValidateRenderCameraIsSet": {
        "enabled": True,
        "optional": False,
        "active": True
    },
    "ValidateDeadlinePublish": {
        "enabled": True,
        "optional": False,
        "active": True
    },
    "ValidateMeshHasUvs": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateMeshNoNegativeScale": {
        "enabled": True,
        "optional": False,
        "active": True
    },
    "ValidateModelMeshUvMap1": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ValidateTransformZero": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ValidateNoColonsInName": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ValidateUSDNoPackedImages": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateInstanceEmpty": {
        "enabled": True,
        "optional": False,
        "active": True
    },
    "ValidateFrameRange": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateResolutionSetting": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ValidateSceneColorspace": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ExtractBlend": {
        "enabled": True,
        "optional": True,
        "active": True,
        "families": [
            "model",
            "camera",
            "rig",
            "layout",
            "blendScene"
        ],
        "compress": False,
        "pack_textures": True,
    },
    "ExtractFBX": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ExtractABC": {
        "subdiv_schema": False,
        "evaluation_mode": "RENDER"
    },
    "ExtractModelABC": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ExtractAnimationABC": {
        "subdiv_schema": False,
        "evaluation_mode": "RENDER"
    },
    "ExtractBlendAnimation": {
        "enabled": True,
        "optional": True,
        "active": True,
        "compress": False
    },
    "ExtractBlendAction": {
        "enabled": True,
        "optional": False,
        "active": True,
        "compress": False
    },
    "ExtractAnimationFBX": {
        "enabled": False,
        "optional": True,
        "active": True
    },
    "ExtractCamera": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ExtractCameraABC": {
        "enabled": True,
        "optional": True,
        "active": True
    },
    "ExtractLayout": {
        "enabled": True,
        "optional": True,
        "active": False
    },
    "ExtractThumbnail": {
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
        "background_images": False,
    },
    "ExtractPlayblast": {
        "enabled": True,
        "optional": True,
        "active": True,
        "presets": json.dumps(
            {
                "default": {
                    "image_settings": {
                        "file_format": "PNG",
                        "color_mode": "RGB",
                        "color_depth": "8",
                        "compression": 15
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
        "background_images": False
    },
    "ExtractUSD": {
        "convert_orientation": False,
        "export_animation": False,
        "export_hair": False,
        "export_uvmaps": True,
        "export_normals": True,
        "export_materials": True,
        "export_mesh_colors": True,
        "generate_preview_surface": True,
        "generate_materialx_network": False,
        "export_textures_mode": "KEEP",
        "use_instancing": True,
        "overrides": []
    },
    "ExtractModelUSD": {
        "enabled": True,
        "optional": True,
        "active": True
    }
}
