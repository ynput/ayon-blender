import bpy

import pyblish.api

from ayon_core.pipeline.publish import (
    OptionalPyblishPluginMixin,
    PublishValidationError,
    RepairAction,
)

from ayon_blender.api import lib, plugin


class ValidateReviewRendererIsEevee(
    plugin.BlenderInstancePlugin,
    OptionalPyblishPluginMixin,
):
    """Validate Renderer is set to Eevee when review uses Rendered shading.

    Ensures playblast/thumbnail captures configured with Rendered viewport
    shading use Eevee instead of Cycles, avoiding empty frames or attribute
    errors.
    """

    order = pyblish.api.ValidatorOrder
    hosts = ["blender"]
    families = ["review.playblast"]
    label = "Validate Review Renderer Is Eevee"
    optional = True
    actions = [RepairAction]

    def process(self, instance):
        if not self.is_active(instance.data):
            return

        project_settings = instance.context.data["project_settings"]
        task_data = instance.data.get("anatomyData", {}).get("task", {})
        class_names = ["ExtractPlayblast"]
        if not instance.data.get("thumbnailSource"):
            class_names.append("ExtractThumbnail")

        uses_rendered_shading = False
        for class_name in class_names:
            preset = lib.get_capture_preset(
                task_name=task_data.get("name"),
                task_type=task_data.get("type"),
                product_name=instance.data["productName"],
                product_base_type=instance.data["productBaseType"],
                project_settings=project_settings,
                class_name=class_name,
                log=self.log,
            )
            shading_type = (
                preset.get("display_options", {})
                .get("shading", {})
                .get("type", "")
            )
            if str(shading_type).lower() == "rendered":
                uses_rendered_shading = True
                break

        if not uses_rendered_shading:
            return

        if bpy.context.scene.render.engine not in {
            "BLENDER_EEVEE",
            "BLENDER_EEVEE_NEXT",
        }:
            raise PublishValidationError(
                "Review renderer must be set to Eevee.",
                title="Invalid Review Renderer",
            )

    @classmethod
    def repair(cls, instance):
        blender_version = lib.get_blender_version()
        if (4, 2, 0) <= blender_version < (5, 0, 0):
            bpy.context.scene.render.engine = "BLENDER_EEVEE_NEXT"
        else:
            bpy.context.scene.render.engine = "BLENDER_EEVEE"
