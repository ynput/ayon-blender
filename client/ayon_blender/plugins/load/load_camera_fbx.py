"""Load an asset in Blender from an Alembic file."""
from __future__ import annotations

from pathlib import Path
from pprint import pformat

import bpy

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
    VALID_EXTENSIONS,
)
from ayon_blender.api.pipeline import add_to_ayon_container


class FbxCameraLoader(plugin.BlenderLoadPlugin):
    """Load a camera from FBX.

    Stores the imported asset in an empty named after the asset.
    """

    product_base_types = {"camera"}
    representations = {"*"}
    extensions = {"fbx"}

    label = "Load Camera (FBX)"

    def _get_datablocks(self, asset_group) -> set:
        objects = list(asset_group.children)
        datablocks = set()

        for obj in objects:
            if obj.type == 'CAMERA':
                datablocks.add(obj.data)
            elif obj.type == 'EMPTY':
                objects.extend(obj.children)
                datablocks.add(obj)
        return datablocks

    def _process(self, libpath, asset_group, group_name):
        plugin.deselect_all()

        collection = bpy.context.view_layer.active_layer_collection.collection

        bpy.ops.import_scene.fbx(filepath=libpath)

        parent = bpy.context.scene.collection

        objects = lib.get_selection()

        for obj in objects:
            # Parent root to asset group
            if not obj.parent:
                obj.parent = asset_group

            # Prefix loaded objects with a namespace
            name = obj.name
            obj.name = f"{group_name}:{name}"
            if obj.type != 'EMPTY':
                name_data = obj.data.name
                obj.data.name = f"{group_name}:{name_data}"

            # Store `container_name` on the object in the AYON property
            if not obj.get(AYON_PROPERTY):
                obj[AYON_PROPERTY] = dict()

            ayon_info = obj[AYON_PROPERTY]
            ayon_info.update({"container_name": group_name})

            # Unlink from the active collection, instead link to the scene
            # collection. (Note: scene collection may be the active collection)
            collection.objects.unlink(obj)
            parent.objects.link(obj)

        plugin.deselect_all()

        return objects

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        libpath = self.get_filepath(context)
        folder_name = context.folder_entity["name"]
        product_name = context.product_name

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        namespace, group_name = self.get_container_names(item)

        asset_group = bpy.data.objects.new(group_name, object_data=None)
        add_to_ayon_container(asset_group)

        self._process(libpath, asset_group, group_name)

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
        repre_entity = context.representation_entity
        object_name = container.scene_identifier
        asset_group = bpy.data.objects.get(object_name)
        libpath = Path(self.filepath_from_context(context))
        extension = libpath.suffix.lower()

        self.log.info(
            "Container: %s\nRepresentation: %s",
            pformat(container.transient_data["host_record"], indent=2),
            pformat(repre_entity, indent=2),
        )

        assert asset_group, (
            f"The asset is not loaded: {container.scene_identifier}"
        )
        assert libpath, (
            "No existing library file found for {container.scene_identifier}"
        )
        assert libpath.is_file(), (
            f"The file doesn't exist: {libpath}"
        )
        assert extension in VALID_EXTENSIONS, (
            f"Unsupported file: {libpath}"
        )

        metadata = asset_group.get(AYON_PROPERTY)
        group_libpath = metadata["libpath"]

        normalized_group_libpath = (
            str(Path(bpy.path.abspath(group_libpath)).resolve())
        )
        normalized_libpath = (
            str(Path(bpy.path.abspath(str(libpath))).resolve())
        )
        self.log.debug(
            "normalized_group_libpath:\n  %s\nnormalized_libpath:\n  %s",
            normalized_group_libpath,
            normalized_libpath,
        )
        if normalized_group_libpath == normalized_libpath:
            self.log.info("Library already loaded, not updating...")
            return

        mat = asset_group.matrix_basis.copy()

        bpy.data.batch_remove(self._get_datablocks(asset_group))
        self._process(str(libpath), asset_group, object_name)

        asset_group.matrix_basis = mat

        metadata["libpath"] = str(libpath)
        metadata["representation"] = repre_entity["id"]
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
