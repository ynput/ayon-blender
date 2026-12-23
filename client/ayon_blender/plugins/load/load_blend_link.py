from __future__ import annotations

import os
from typing import Optional

import bpy

from ayon_core.lib import BoolDef
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)
from ayon_blender.api import plugin
from ayon_blender.api.constants import AYON_PROPERTY

from ayon_blender.api.plugin_load import (
    add_override,
    link_collection,
    load_collection,
    find_collection_by_name,
    find_objects_by_name,
)
from ayon_blender.api.pipeline import (
    metadata_update,
    containerise,
    get_container_name,
    show_message
)


class BlendLinkLoader(plugin.BlenderLoadPlugin):
    """Link assets from a .blend file."""

    product_base_types = {
        "model", "camera", "rig",
        "layout", "animation", "workfile"
    }
    representations = {"*"}
    extensions = {"blend"}

    label = "Link Blend Hierarchy"

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        options = item.options
        filepath = self.get_filepath(context)

        # Load a single Collection from the .blend file
        # TODO: Disallow loading same collection?
        name = context.product_name
        namespace, group_name = self.get_container_names(item)
        data = {
            "context": context,
            "name": name,
            "namespace": namespace,
            "group_name": group_name,
            "filepath": filepath,
            "options": options
        }
        loaded_collection = self.get_loaded_collection(**data)
        if options.get("addOverride", False):
            local_copy = add_override(loaded_collection)
            if local_copy:
                loaded_collection = local_copy

        container_collection = containerise(
            name=name,
            namespace=namespace,
            nodes=[loaded_collection],
            context=context.to_legacy_dict(),
            loader=self.identifier,
        )

        return [self.container_from_node(container_collection)]

    def update(
        self, items: list[tuple[ContainerItem, RepresentationContext]]
    ) -> list[LoadItemResult]:
        """Update the loaded assets.

        Containers linking the same file share its library, each library
            is reloaded once.
        """
        results = []
        indexes_by_library = {}
        for index, item in enumerate(items):
            container, context = item
            try:
                collection = container.transient_data["node"]
                library = None
                if collection.children:
                    library = self._get_library_from_collection(
                        collection.children[0]
                    )
                if library:
                    filepath = self.filepath_from_context(context)
                    library.name = os.path.basename(filepath)
                    library.filepath = filepath
                    indexes_by_library.setdefault(library, []).append(index)
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
                continue
            results.append(LoadItemResult(item, [container]))

        for library, indexes in indexes_by_library.items():
            try:
                library.reload()
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                for index in indexes:
                    results[index] = LoadItemResult.from_exception(
                        items[index], exc
                    )
        # refresh UI
        bpy.context.view_layer.update()

        # Update container metadata
        for (container, context), result in zip(items, results):
            if result.success:
                metadata_update(
                    container.transient_data["node"],
                    {"representation": context.representation_id}
                )
        return results

    def remove(
        self, containers: list[ContainerItem]
    ) -> list[LoadItemResult]:
        """Remove existing containers from the Blender scene."""
        libraries = set()

        def _get_datablocks(container):
            datablocks, library = self._get_remove_datablocks(container)
            if library:
                libraries.add(library)
            return datablocks

        results = self.remove_datablocks_batch(containers, _get_datablocks)

        # Several assets can be loaded from the same .blend file, so only unload
        # the library when no other container still uses it. Otherwise the other
        # loaded assets would lose their data as well.
        for library in libraries:
            if library.users <= 1:
                bpy.data.libraries.remove(library)
        return results

    def _get_remove_datablocks(
        self, container: ContainerItem
    ) -> tuple[set, Optional[bpy.types.Library]]:
        """Datablocks to remove for a container, and its library."""
        collection = container.transient_data["node"]
        metadata = collection[AYON_PROPERTY]
        target_name = f"{metadata['namespace']}_{metadata['name']}"
        # Remove the container collection
        datablocks = {collection}
        # The container's data is nested (container -> local container or
        # override), so collect the whole subtree, otherwise empty collections
        # are left behind in the scene after unloading.
        pending = list(collection.children)
        while pending:
            child_collection = pending.pop()
            datablocks.add(child_collection)
            pending.extend(child_collection.children)

        library = None
        if collection.children:
            library = self._get_library_from_collection(collection.children[0])
            if not library:
                target_collection = find_collection_by_name(target_name)
                if target_collection:
                    datablocks.update(target_collection.children)
                    datablocks.update(target_collection.objects)

        target_collection = find_collection_by_name(target_name)
        if target_collection:
            datablocks.add(target_collection)

        target_object = find_objects_by_name(target_name)
        if target_object:
            datablocks.add(target_object)

        return datablocks, library

    def _get_library_from_collection(
            self, collection: bpy.types.Collection
    ) -> Optional[bpy.types.Library]:
        """Get the library from the collection."""
        for child in collection.children:
            if child.library:
                return child.library
            if child.override_library and child.override_library.reference:
                return child.override_library.reference.library

        for child in collection.objects:
            if child.library:
                return child.library
            if child.override_library and child.override_library.reference:
                return child.override_library.reference.library

        self.log.warning(f"Could not find library for collection: {collection.name}")
        return None

    def get_loaded_collection(self, **kwargs)-> bpy.types.Collection:
        """Get the loaded collection.

        Returns:
            bpy.types.Collection: The loaded collection.
        """

        container_name = get_container_name(
            kwargs.get("name"),
            kwargs.get("namespace"),
            kwargs.get("context").to_legacy_dict(),
            suffix="CON"
        )
        loaded_collection = bpy.data.collections.get(container_name)
        scene_collection = bpy.context.scene.collection
        group_name = kwargs.get("group_name")
        if loaded_collection and group_name in scene_collection.children:

            message = (
                f"Collection {group_name} already loaded, "
                f"instance to {group_name} is created instead of "
                "linking new collection"
            )
            show_message(f"Collection {group_name} already loaded", message)
            instance = bpy.data.objects.new(name=group_name, object_data=None)
            instance.instance_type = 'COLLECTION'
            instance.instance_collection = loaded_collection
            # Link the instance to the active scene
            bpy.context.scene.collection.objects.link(instance)
            return loaded_collection

        return load_collection(
            kwargs.get("filepath"),
            link=True,
            group_name=group_name
        )


class BlendLinkLoaderFlat(BlendLinkLoader):
    """Link assets from a .blend file as flat Object."""

    product_base_types = {"blendScene"}
    label = "Link Blend (Flat)"

    instance_collections = False
    instance_object_data = False

    def get_options(self, contexts):
        return [
            BoolDef(
                "addOverride",
                label="Add Override",
                default=False,
                tooltip="Add a library override for the loaded asset.",
            ),
            BoolDef(
                "instance_collections",
                label="Instances Collection",
                default=self.instance_collections,
                tooltip=("Create instances for collections, "
                         "rather than adding them directly to the scene."),
            ),
            BoolDef(
                "instance_object_data",
                label="Instance Object Data",
                default=self.instance_object_data,
                tooltip=("Create instances for object data which "
                         "are not referenced by any objects"),
            )
        ]

    def get_loaded_collection(self, **kwargs) -> bpy.types.Collection:
        filepath = kwargs.get("filepath")
        group_name = kwargs.get("group_name")
        instance_collections = kwargs.get("options", {}).get(
            "instance_collections",
            self.instance_collections
        )
        instance_object_data = kwargs.get("options", {}).get(
            "instance_object_data", self.instance_object_data
        )
        return link_collection(
            filepath=filepath,
            group_name=group_name,
            instance_collections=instance_collections,
            instance_object_data=instance_object_data
        )
