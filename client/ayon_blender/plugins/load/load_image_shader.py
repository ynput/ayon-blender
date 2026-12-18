from __future__ import annotations

from typing import Any, Optional

import bpy

from ayon_core.lib import EnumDef
from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadError,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)
from ayon_blender.api import plugin, lib
from ayon_blender.api.pipeline import parse_container


class LoadImageShaderEditor(plugin.BlenderLoadPlugin):
    """Load a product to the Shader Editor for selected mesh in Blender."""

    product_base_types = {"render", "image", "plate", "texture"}
    representations = {"*"}

    label = "Load to Shader Editor"

    CREATE_NEW = "create_new"

    def get_options(self, contexts):

        selected_object = self.get_selected_object()
        if not selected_object:
            return []

        slot_materials = [
            (i, material) for i, material
            in enumerate(selected_object.data.materials)
            # Ignore empty material slots
            if material is not None
        ]
        items = [
            {"value": i, "label": material.name}
            for i, material in slot_materials
        ]
        items.append(
            {"value": self.CREATE_NEW, "label": "New Material"}
        )
        return [
            EnumDef(
                "material_slot",
                label="Material Slot",
                items=items,
                default=items[0]["value"]
            )
        ]

    @staticmethod
    def get_selected_object():
        selected_objects = lib.get_selection()
        for obj in selected_objects:
            if obj.type in {'MESH', 'SURFACE'}:
                return obj

    def load_batch(self, items: list[LoadItem]) -> list[LoadItemResult]:
        """Load images into materials of the selected object.

        Images loaded together into a new material share one new material.
        """
        new_materials: dict[str, bpy.types.Material] = {}
        results = []
        for item in items:
            try:
                containers = self._load(item, new_materials)
            except Exception as exc:
                self.log.warning("Load failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
                continue
            results.append(LoadItemResult(item, containers))
        return results

    def load(self, item: LoadItem) -> list[ContainerItem]:
        return self._load(item, {})

    def _load(
        self,
        item: LoadItem,
        new_materials: dict[str, bpy.types.Material],
    ) -> list[ContainerItem]:
        context = item.context
        path = self.get_filepath(context)
        namespace, _ = self.get_container_names(item)

        # In the current objects selection, I get the first one that is a
        # MESH or a SURFACE.
        # TODO: We tend to avoid acting on 'user selection' so that the loaders
        #  can run completely automatically, without user interaction or popups
        #  So we may want to investigate different approaches to this.
        cur_obj = self.get_selected_object()
        if cur_obj is None:
            raise LoadError(
                "No mesh or surface object is selected in Blender."
            )

        current_material = self._get_material(
            cur_obj, item.options.get("material_slot"), new_materials
        )

        if current_material.node_tree is None:
            current_material.use_nodes = True

        nodes = current_material.node_tree.nodes

        # Create an "Image Texture" node. It will appear in the Shader Editor
        # (which appears when you are in the "Shading" workspace tab), when you
        # select the "Object" filter (among this choice: Object, World,
        # Line Style).
        image_texture_node = nodes.new(type='ShaderNodeTexImage')

        # Load the image in data and assign it safely
        image = bpy.data.images.load(path, check_existing=True)
        image_texture_node.image = image
        self.set_colorspace(context, image_texture_node)

        data = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": context.product_name,
            "namespace": namespace,
            "loader": self.identifier,
            "representation": context.representation_id,
        }
        lib.imprint(image_texture_node, data)

        return [self.container_from_shader_node(
            current_material, parse_container(image_texture_node)
        )]

    def collect_containers(self) -> list[ContainerItem]:
        materials = {
            material.node_tree: material
            for material in bpy.data.materials
            if material.node_tree
        }
        return [
            self.container_from_shader_node(
                materials[record["node"].id_data], record
            )
            for record in self.get_container_records()
        ]

    def container_from_shader_node(
        self, material: bpy.types.Material, record: dict[str, Any]
    ) -> ContainerItem:
        """Container of an image node of a material.

        Node names are unique per node tree only, so the material name is
            part of its scene identifier.
        """
        return self.container_from_record(
            record, scene_identifier=f"{material.name}/{record['node'].name}"
        )

    def _get_material(
        self,
        cur_obj: bpy.types.Object,
        material_slot: Any,
        new_materials: dict[str, bpy.types.Material],
    ) -> bpy.types.Material:
        """Material of the slot to load into, a new one when requested.

        Args:
            cur_obj (bpy.types.Object): Object to load into.
            material_slot (Any): Index of the material slot, 'CREATE_NEW'
                or None for the first slot with a material.
            new_materials (dict[str, bpy.types.Material]): New materials
                by object name, shared by the images loaded together.

        """
        # If the currently selected object has one or more materials, let's use
        # the first one. If it has no material, let's create a new one.
        if material_slot is None:
            # Get first slot with a material
            material_slot = next(
                (
                    i for i, material in enumerate(cur_obj.data.materials)
                    # Ignore empty material slots
                    if material is not None
                ), None
            )
        if material_slot is not None and material_slot != self.CREATE_NEW:
            return cur_obj.data.materials[material_slot]

        current_material: Optional[bpy.types.Material] = new_materials.get(
            cur_obj.name
        )
        if current_material is not None:
            return current_material

        # Create a new material
        current_material = bpy.data.materials.new(name="material")
        materials = cur_obj.data.materials
        material_slot = next(
            (
                i for i, slot in enumerate(cur_obj.material_slots)
                if slot.link == "DATA" and slot.material is None
            ),
            None
        )
        if material_slot is None:
            materials.append(current_material)
        else:
            materials[material_slot] = current_material
        new_materials[cur_obj.name] = current_material
        return current_material

    def remove(self, container: ContainerItem) -> None:
        """Remove the Image Texture node."""

        image_texture_node: bpy.types.ShaderNodeTexImage = (
            container.transient_data["node"]
        )
        image: Optional[bpy.types.Image] = image_texture_node.image

        # Delete the node
        image_texture_node.id_data.nodes.remove(image_texture_node)

        # Delete the image if it remains unused
        self.remove_image_if_unused(image)

    def update(
        self, container: ContainerItem, context: RepresentationContext
    ) -> None:
        """Update the Image Texture node to new context version."""

        path = self.filepath_from_context(context)
        image_texture_node: bpy.types.ShaderNodeTexImage = (
            container.transient_data["node"]
        )

        old_image: Optional[bpy.types.Image] = image_texture_node.image

        new_image = bpy.data.images.load(path, check_existing=True)
        image_texture_node.image = new_image
        self.set_colorspace(context, image_texture_node)
        self.remove_image_if_unused(old_image)

        # Update representation id
        lib.imprint(image_texture_node, {
            "representation": context.representation_id
        })

    def set_colorspace(
            self,
            context: RepresentationContext,
            image_texture_node: bpy.types.ShaderNodeTexImage
    ):
        """
        Set colorspace if representation has colorspace data.
        """

        image = image_texture_node.image
        representation: dict = context.representation_entity

        colorspace_data = representation.get("data", {}).get(
            "colorspaceData", {})
        if colorspace_data:
            colorspace: str = colorspace_data["colorspace"]
            if colorspace and hasattr(image, "colorspace_settings"):
                try:
                    image.colorspace_settings.name = colorspace
                except TypeError as exc:
                    self.log.warning(
                        f"Colorspace '{colorspace}' not found in "
                        f"current color management. See:\n{exc}"
                    )

    def remove_image_if_unused(self, image: bpy.types.Image):
        if image and not image.users:
            self.log.debug("Removing unused image: %s", image.name)
            bpy.data.images.remove(image)
