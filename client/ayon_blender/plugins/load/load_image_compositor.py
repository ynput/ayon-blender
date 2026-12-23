from __future__ import annotations

import os
from typing import Optional

import bpy

from ayon_core.lib.transcoding import VIDEO_EXTENSIONS
from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    RepresentationContext,
)
from ayon_blender.api import plugin, lib


class LoadImageCompositor(plugin.BlenderLoadPlugin):
    """Load media to the compositor."""

    product_base_types = {"render", "image", "plate"}
    representations = {"*"}

    label = "Load in Compositor"

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        path = self.get_filepath(context)
        namespace, _ = self.get_container_names(item)

        # Get the scene's compositor node tree
        node_tree = lib.get_scene_node_tree(ensure_exists=True)

        # Load the image in data
        image = bpy.data.images.load(path, check_existing=True)

        # Create a new image node
        img_comp_node = node_tree.nodes.new(type='CompositorNodeImage')
        img_comp_node.image = image
        self.set_source_and_colorspace(context, img_comp_node)

        data = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": context.product_name,
            "namespace": namespace,
            "loader": self.identifier,
            "representation": context.representation_id,
            "project_name": context.project_name,
        }
        lib.imprint(img_comp_node, data)

        return [self.container_from_node(img_comp_node)]

    def _remove_container(self, container: ContainerItem) -> None:
        """Remove the image comp node"""
        img_comp_node = container.transient_data["node"]
        image: Optional[bpy.types.Image] = img_comp_node.image

        # Delete the compositor node
        node_tree = lib.get_scene_node_tree()
        node_tree.nodes.remove(img_comp_node)

        # Delete the image if it remains unused
        self.remove_image_if_unused(image)

    def _update_container(
        self, container: ContainerItem, context: RepresentationContext
    ) -> None:
        """Update the image comp node to new context version."""
        path = self.filepath_from_context(context)
        img_comp_node = container.transient_data["node"]

        old_image: Optional[bpy.types.Image] = img_comp_node.image

        new_image = bpy.data.images.load(path, check_existing=True)
        img_comp_node.image = new_image

        self.set_source_and_colorspace(context, img_comp_node)
        self.remove_image_if_unused(old_image)

        # Update representation id
        lib.imprint(img_comp_node, {
            "representation": context.representation_id,
            "project_name": context.project_name,
        })

    def set_source_and_colorspace(
        self,
        context: RepresentationContext,
        image_comp_node: bpy.types.CompositorNodeImage
    ):
        """
        Set the image source (e.g. SEQUENCE or FILE), set the duration for
        a sequence and set colorspace if representation has colorspace data.
        """

        image = image_comp_node.image
        representation: dict = context.representation_entity

        # Set image source
        source = "FILE"  # Single image file
        if representation["context"].get("udim"):
            source = "UDIM"
        elif representation["context"].get("frame"):
            source = "SEQUENCE"
        else:
            ext = os.path.splitext(image.filepath)[-1]
            if ext in VIDEO_EXTENSIONS:
                source = "MOVIE"

        image.source = source

        # Set duration on the compositor node if sequence is used
        if source in {"SEQUENCE", "MOVIE"}:
            version_attrib: dict = context.version_entity["attrib"]
            frame_start = version_attrib.get("frameStart", 0)
            frame_end = version_attrib.get("frameEnd", 0)
            handle_start = version_attrib.get("handleStart", 0)
            handle_end = version_attrib.get("handleEnd", 0)
            frame_start_handle = frame_start - handle_start
            frame_end_handle = frame_end + handle_end
            duration: int = frame_end_handle - frame_start_handle + 1
            image_comp_node.frame_duration = duration
            if source == "SEQUENCE":
                image_comp_node.frame_start = frame_start_handle
                image_comp_node.frame_offset = frame_start_handle - 1
            else:
                image_comp_node.frame_start = frame_start_handle
                image_comp_node.frame_offset = 0

        # Set colorspace if representation has colorspace data
        colorspace_data = representation.get("data", {}).get(
            "colorspaceData", {})
        if colorspace_data:
            colorspace: str = colorspace_data["colorspace"]
            if colorspace:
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
