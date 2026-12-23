"""Load a model asset in Blender."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from ayon_core.lib import BoolDef
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadError,
    LoadItem,
    RepresentationContext,
)
from ayon_blender.api import plugin
from ayon_blender.api.pipeline import (
    containerise_existing,
    metadata_update,
)
from ayon_blender.api.constants import AYON_PROPERTY

import bpy


class BlendLookLoader(plugin.BlenderLoadPlugin):
    """Load material datablock from a .blend file."""

    product_base_types = {"look"}
    representations = {"*"}
    extensions = {"blend"}

    label = "Load Look"

    def get_options(self, contexts):
        return [
            BoolDef(
                "use_fake_user",
                label="Use Fake User",
                default=True,
                tooltip="Set the fake user for the loaded asset.",
            )
        ]

    def get_existing_library(self, libpath: str) -> Optional[bpy.types.Library]:
        """Get the existing library if it's already loaded."""
        for library in bpy.data.libraries:
            if library and Path(library.filepath) == Path(libpath):
                return library
        return None

    def _get_library_container(
        self, library: bpy.types.Library, exclude: ContainerItem
    ) -> Optional[ContainerItem]:
        """Get another container of this plugin with the given library."""
        for container in self.load_context.get_containers().values():
            if (
                container.load_plugin_identifier != self.identifier
                or container.id == exclude.id
            ):
                continue
            # Read the library from the scene, updates of this operation
            #   may have changed it
            try:
                metadata = container.transient_data["node"].get(AYON_PROPERTY)
            except ReferenceError:
                # Removed in this operation
                continue
            if metadata and metadata.get("library") == library:
                return container
        return None

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        options = item.options
        libpath = self.get_filepath(context)
        folder_name = context.folder_entity["name"]
        product_name = context.product_name
        lib_container = plugin.prepare_scene_name(folder_name, product_name)
        namespace, _ = self.get_container_names(item)

        container = bpy.data.collections.new(lib_container)
        containerise_existing(
            container,
            product_name,
            namespace,
            context.to_legacy_dict(),
            self.identifier,
        )

        container_metadata = container.get(AYON_PROPERTY)

        relative = bpy.context.preferences.filepaths.use_relative_paths
        with bpy.data.libraries.load(
            libpath, link=True, relative=relative
        ) as (data_from, data_to):
            data_to.materials = data_from.materials
            data_to.images = data_from.images

        if not data_to.materials:
            raise LoadError(
                "No material found in the file, please check if "
                "there is any material datablock in the blend file."
            )
        materials = data_to.materials
        for material in materials:
            material.use_fake_user = options.get("use_fake_user", True)
        container_metadata["library"] = next(
            material.library for material
            in materials if material.library
        )
        metadata_update(container, container_metadata)
        bpy.ops.object.select_all(action='DESELECT')

        return [self.container_from_node(container)]

    def _update_container(
        self, container: ContainerItem, context: RepresentationContext
    ) -> Optional[list[ContainerItem]]:
        """Update the loaded material datalock.

        Args:
            container (ContainerItem): The container to update.
            context (RepresentationContext): The context of the update.

        Returns:
            Optional[list[ContainerItem]]: The container the updated one
                merged into, None when it was updated in place.
        """
        collection = container.transient_data["node"]
        library = collection[AYON_PROPERTY]["library"]
        libpath = self.filepath_from_context(context)
        existing_library = self.get_existing_library(libpath)

        # The new path may be the same path the library is already set to when
        # updating to same version (which would merely force a reload) but
        # we'll need to account for that case.
        is_same_library = existing_library == library

        # Even if there is an existing library with the same path we want to
        # set the path on this library to match the existing one. Then Blender
        # will end up 'merging' the libraries together, remapping all usage.
        library.name = os.path.basename(libpath)
        library.filepath = libpath
        library.reload()

        new_metadata: dict[str, Any] = {}
        if existing_library and not is_same_library:
            existing_container = self._get_library_container(
                existing_library, container
            )
            if existing_container is not None:
                # This library has now merged into the existing library
                # and with that all its users have been remapped.
                # Essentially containers would have merged.
                self.log.info(
                    "Library already exists."
                    " Merging container with existing containerized library."
                )
                self._remove_container(container)
                return [existing_container]
            else:
                # Update current container to point to the
                # existing library
                self.log.info(
                    "Library already exists."
                    " Updating container library to use existing library."
                )
                new_metadata["library"] = existing_library

        new_metadata["representation"] = context.representation_id
        metadata_update(collection, new_metadata)

    def _remove_container(self, container: ContainerItem) -> None:
        """Remove an existing container from a Blender scene.

        Warning:
            No nested collections are supported at the moment!
        """

        collection = bpy.data.collections.get(
            container.scene_identifier
        )
        if not collection:
            return

        library = collection[AYON_PROPERTY]["library"]
        # if library users is more than 1, it means
        # that there are other materials or images
        if library and library.users <= 1:
            bpy.data.libraries.remove(library)

        bpy.data.collections.remove(collection)
