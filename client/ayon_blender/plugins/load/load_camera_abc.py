"""Load an asset in Blender from an Alembic file."""
from __future__ import annotations

from pathlib import Path

import bpy

from ayon_core.lib import BoolDef
from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)
from ayon_blender.api import plugin, lib
from ayon_blender.api.constants import (
    AYON_PROPERTY,
    VALID_EXTENSIONS
)
from ayon_blender.api.pipeline import add_to_ayon_container


class AbcCameraLoader(plugin.BlenderLoadPlugin):
    """Load a camera from Alembic file.

    Stores the imported asset in an empty named after the asset.
    """

    product_base_types = {"camera"}
    representations = {"*"}
    extensions = {"abc"}

    label = "Load Camera (ABC)"

    always_add_cache_reader = True
    add_namespace = True

    def get_options(self, contexts):
        return [
            BoolDef("always_add_cache_reader",
                    default=self.always_add_cache_reader,
                    label="Always Add Cache Reader"),
            BoolDef("add_namespace",
                    default=self.add_namespace,
                    label="Add namespace to objects"),
        ]

    def _get_datablocks(self, asset_group) -> set:
        objects = list(asset_group.children)
        datablocks = set()

        for obj in objects:
            if obj.type == "CAMERA":
                datablocks.add(obj.data)
            elif obj.type == "EMPTY":
                objects.extend(obj.children)
                datablocks.add(obj)
        return datablocks

    def _process(self, libpath, asset_group, group_name, options=None):
        if options is None:
            options = {}

        plugin.deselect_all()

        # Force the creation of the transform cache even if the camera
        # doesn't have an animation. We use the cache to update the camera.
        always_add_cache_reader = options.get(
            "always_add_cache_reader", self.always_add_cache_reader
        )
        bpy.ops.wm.alembic_import(
            filepath=libpath,
            always_add_cache_reader=always_add_cache_reader
        )

        objects = lib.get_selection()
        lib.parent_to_asset_group(objects, asset_group)

        # Add namespace
        if options.get("add_namespace", self.add_namespace):
            for obj in objects:
                name = obj.name
                obj.name = f"{group_name}:{name}"
                if obj.type != "EMPTY":
                    name_data = obj.data.name
                    obj.data.name = f"{group_name}:{name_data}"

        # Add AYON metadata
        for obj in objects:
            if not obj.get(AYON_PROPERTY):
                obj[AYON_PROPERTY] = dict()

            ayon_info = obj[AYON_PROPERTY]
            ayon_info.update({"container_name": group_name})

        plugin.deselect_all()

        return objects

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        options = item.options
        libpath = self.get_filepath(context)

        folder_name = context.folder_entity["name"]
        product_name = context.product_name

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        namespace, group_name = self.get_container_names(item)

        asset_group = bpy.data.objects.new(group_name, object_data=None)
        add_to_ayon_container(asset_group)
        self._process(libpath, asset_group, group_name, options)

        bpy.context.scene.collection.objects.link(asset_group)

        asset_group[AYON_PROPERTY] = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": product_name,
            "namespace": namespace,
            "loader": self.identifier,
            "representation": context.representation_id,
            "libpath": libpath,
            "asset_name": asset_name,
            "objectName": group_name,
            "project_name": context.project_name,
            "options": options
        }
        return [self.container_from_node(asset_group)]

    def _update_container(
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
        object_name = container.scene_identifier
        asset_group = bpy.data.objects.get(object_name)
        libpath = Path(self.filepath_from_context(context))
        extension = libpath.suffix.lower()

        assert asset_group, (
            f"The asset is not loaded: {container.scene_identifier}")
        assert libpath, (
            f"No existing library file found for {container.scene_identifier}")
        assert libpath.is_file(), f"The file doesn't exist: {libpath}"
        assert extension in VALID_EXTENSIONS, (
            f"Unsupported file: {libpath}")

        metadata = asset_group.get(AYON_PROPERTY)
        group_libpath = metadata["libpath"]

        normalized_group_libpath = str(
            Path(bpy.path.abspath(group_libpath)).resolve())
        normalized_libpath = str(
            Path(bpy.path.abspath(str(libpath))).resolve())
        self.log.debug(
            "normalized_group_libpath:\n  %s\nnormalized_libpath:\n  %s",
            normalized_group_libpath,
            normalized_libpath,
        )
        if normalized_group_libpath == normalized_libpath:
            self.log.info("Library already loaded, not updating...")
            return

        new_cachefile = lib.add_cache_file(libpath.as_posix())
        new_cachefile.scale = 1.0

        remove_unused_caches = set()

        # Update transform cache constraints
        for obj in asset_group.children_recursive:
            for constraint in obj.constraints:
                if constraint.type != "TRANSFORM_CACHE":
                    continue

                if not constraint.cache_file:
                    continue

                remove_unused_caches.add(constraint.cache_file)
                constraint.cache_file = new_cachefile

                # Update the object path if object not found in cache file
                if constraint.object_path not in new_cachefile.object_paths:
                    self.log.warning(
                        f"Object path '{constraint.object_path}' not found in new "
                        "cache file, trying to update it."
                    )
                    self.log.info("new_cache object paths '%s'", new_cachefile.object_paths)

        remove_unused_caches = {
            cache for cache in remove_unused_caches if
            not lib.has_users(cache)
        }
        if remove_unused_caches:
            bpy.data.batch_remove(remove_unused_caches)

        metadata["libpath"] = str(libpath)
        metadata["representation"] = context.representation_id
        metadata["project_name"] = context.project_name

    def remove(
        self, containers: list[ContainerItem]
    ) -> list[LoadItemResult]:
        """Remove containers from the Blender scene.

        Warning:
            No nested collections are supported at the moment!
        """
        def _get_datablocks(container):
            asset_group = bpy.data.objects.get(container.scene_identifier)
            if not asset_group:
                return set()
            return self._get_datablocks(asset_group) | {asset_group}

        return self.remove_datablocks_batch(containers, _get_datablocks)
