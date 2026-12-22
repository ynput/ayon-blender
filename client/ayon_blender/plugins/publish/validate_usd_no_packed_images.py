import inspect
from typing import List

import bpy

from ayon_core.pipeline.publish import (
    ValidateContentsOrder,
    OptionalPyblishPluginMixin,
    PublishValidationError,
    RepairAction,
)
from ayon_blender.api import plugin
from ayon_blender.api.action import SelectInvalidAction
from ayon_blender.api.lib import iter_images_in_node_tree


def get_packed_images(obj: bpy.types.Object) -> List[bpy.types.Image]:
    """Return packed images used by the materials of an object."""
    images = []
    for material_slot in obj.material_slots:
        material = material_slot.material
        if not (material and material.use_nodes and material.node_tree):
            continue
        for image in iter_images_in_node_tree(material.node_tree):
            if image.packed_file is not None and image not in images:
                images.append(image)
    return images


class ValidateUSDNoPackedImages(
    plugin.BlenderInstancePlugin,
    OptionalPyblishPluginMixin,
):
    """Validate materials of a USD export do not use packed images.

    The USD export only writes the image file paths. A packed image has no
    file of its own, so the published USD would point to a missing texture.
    """

    order = ValidateContentsOrder
    hosts = ["blender"]
    families = ["usd"]
    label = "USD No Packed Images"
    actions = [SelectInvalidAction, RepairAction]
    optional = True

    @classmethod
    def get_invalid(cls, instance) -> List[bpy.types.Object]:
        invalid = []
        for obj in instance:
            if not isinstance(obj, bpy.types.Object):
                continue
            packed_images = get_packed_images(obj)
            if packed_images:
                names = ", ".join(image.name for image in packed_images)
                cls.log.error(
                    f"Object '{obj.name}' uses packed images: {names}"
                )
                invalid.append(obj)
        return invalid

    def _exports_packed_textures(self, instance) -> bool:
        """Return whether ExtractUSD will export and publish packed images."""
        usd_export_properties = (
            bpy.ops.wm.usd_export.get_rna_type().properties
        )
        if "export_textures_mode" in usd_export_properties:
            # Blender 4.2+ writes packed/generated textures next to the USD
            # in every mode (KEEP, PRESERVE, NEW), and ExtractUSD transfers
            # them to the publish directory.
            return True

        # Legacy Blender (<4.2) only exports textures when mode is NEW.
        project_settings = instance.context.data.get("project_settings", {})
        extract_settings = (
            project_settings
            .get("blender", {})
            .get("publish", {})
            .get("ExtractUSD", {})
        )
        default_mode = extract_settings.get("export_textures_mode", "KEEP")
        publish_attributes = instance.data.get("publish_attributes", {})
        mode = publish_attributes.get("ExtractUSD", {}).get(
            "export_textures_mode", default_mode
        )
        return mode == "NEW"

    def process(self, instance):
        if not self.is_active(instance.data):
            return

        if self._exports_packed_textures(instance):
            self.log.debug(
                "Skipping packed image validation because ExtractUSD exports"
                " and publishes packed textures for this configuration."
            )
            return

        invalid = self.get_invalid(instance)
        if invalid:
            names = ", ".join(obj.name for obj in invalid)
            raise PublishValidationError(
                f"Objects use packed images: {names}",
                title="Packed images in USD export",
                description=self.get_description()
            )

    @classmethod
    def get_description(cls):
        return inspect.cleandoc("""
            ### Packed images can't be exported to USD

            The USD export writes the file path of each image, but a packed
            image only lives inside the .blend file. The published USD
            would point to textures that do not exist.

            #### How to repair?

            Save the workfile, then unpack the images: use the Repair
            action, or *File > External Data > Unpack Resources*. The Repair
            action writes them to a `textures` folder next to the workfile.
        """)

    @classmethod
    def repair(cls, instance):
        if not bpy.data.filepath:
            cls.log.warning(
                "Save the workfile first. Repair unpacks the images to a"
                " 'textures' folder next to the workfile."
            )
            return

        for obj in cls.get_invalid(instance):
            for image in get_packed_images(obj):
                image.unpack(method="USE_LOCAL")
