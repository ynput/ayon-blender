"""Load an action in Blender."""
from __future__ import annotations

import os
import logging

import bpy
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
    metadata_update
)
from ayon_blender.api.constants import AYON_PROPERTY


logger = logging.getLogger("ayon").getChild("blender").getChild("load_action")


class BlendActionLoader(plugin.BlenderLoadPlugin):
    """Load action from a .blend file.

    Warning:
        Loading the same asset more then once is not properly supported at the
        moment.
    """

    product_base_types = {"action"}
    representations = {"*"}
    extensions = {"blend"}

    label = "Link Action"

    def get_options(self, contexts):
        return [
            BoolDef(
                "use_fake_user",
                label="Use Fake User",
                default=True,
                tooltip="Set the fake user for the loaded asset.",
            )
        ]

    def load(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        options = item.options
        libpath = self.get_filepath(context)
        folder_name = context.folder_entity["name"]
        name = context.product_name
        lib_container = plugin.prepare_scene_name(folder_name, name)
        namespace, _ = self.get_container_names(item)

        container = bpy.data.collections.new(lib_container)
        containerise_existing(
            container,
            name,
            namespace,
            context.to_legacy_dict(),
            self.identifier,
        )

        container_metadata = container.get(AYON_PROPERTY)


        relative = bpy.context.preferences.filepaths.use_relative_paths
        with bpy.data.libraries.load(
            libpath, link=True, relative=relative
        ) as (data_from, data_to):
            data_to.actions = data_from.actions
        if not data_to.actions:
            raise LoadError(
                "No action found in the file, please check if "
                "there is any action datablock in the blend file."
            )
        action = data_to.actions[0]

        empty_obj = bpy.data.objects.new(name=name, object_data=None)
        empty_obj.animation_data_create()
        empty_obj.animation_data.action = action
        empty_obj.animation_data.action.use_fake_user = options.get(
            "use_fake_user", True
        )
        # Save the list of objects in the metadata container
        container_metadata["libpath"] = libpath
        container_metadata["lib_container"] = lib_container
        container_metadata["objects"] = empty_obj
        container_metadata["action"] = empty_obj.animation_data.action

        metadata_update(container, container_metadata)
        bpy.ops.object.select_all(action='DESELECT')

        return [self.container_from_node(container)]

    def update(
        self, container: ContainerItem, context: RepresentationContext
    ) -> None:
        """Update the loaded asset.

        This will remove all objects of the current collection, load the new
        ones and add them to the collection.
        If the objects of the collection are used in another collection they
        will not be removed, only unlinked. Normally this should not be the
        case though.

        Warning:
            No nested collections are supported at the moment!
        """
        collection = container["node"]
        libpath = self.filepath_from_context(context)
        action = container["action"]
        if action.library:
            action.library.name = os.path.basename(libpath)
            action.library.filepath = libpath
            action.library.reload()
            # Reloading replaces the action, its users point to the new one
            container["action"] = collection[AYON_PROPERTY]["action"]

        metadata_update(
            collection, {"representation": context.representation_id}
        )

    def remove(self, container: ContainerItem) -> None:
        """Remove an existing container from a Blender scene.

        Warning:
            No nested collections are supported at the moment!
        """

        collection = bpy.data.collections.get(
            container["objectName"]
        )
        if not collection:
            return

        action = container["action"]
        bpy.data.actions.remove(action)
        bpy.data.collections.remove(collection)
