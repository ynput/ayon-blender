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


class FbxModelLoader(plugin.BlenderLoadPlugin):
    """Load FBX models.

    Stores the imported asset in an empty named after the asset.
    """

    product_base_types = {"*"}
    representations = {"*"}
    extensions = {"fbx"}

    label = "Load FBX"

    def _get_datablocks(self, asset_group) -> set:
        datablocks = set()

        for obj in asset_group.children_recursive:
            if obj.type == 'MESH':
                for material_slot in obj.material_slots:
                    if material_slot.material:
                        datablocks.add(material_slot.material)
            datablocks.add(obj)
            if obj.data is not None:
                datablocks.add(obj.data)
        return datablocks

    def _process(self, libpath, asset_group, group_name, action):
        plugin.deselect_all()

        blender_version = lib.get_blender_version()
        # bpy.ops.wm.fbx_import would be the new python command for
        # fbx loader and it would fully replace its old version of
        # bpy.ops.import_scene.fbx to be the default import command
        # in 5.0
        if blender_version >= (4, 5, 0):
            bpy.ops.wm.fbx_import(filepath=libpath)
        else:
            # TODO: make sure it works with the color management
            # in 4.4 or elder version
            bpy.ops.import_scene.fbx(filepath=libpath)

        parent = bpy.context.scene.collection

        imported_objects = lib.get_selection()
        roots = [obj for obj in imported_objects if not obj.parent]

        assert roots, "No objects found in the FBX file"

        # Children must be linked before parents,
        # otherwise the hierarchy will break
        objects = []
        if len(roots) == 1 and roots[0].type == "EMPTY":
            # A single root empty, e.g. the asset group of a Blender
            # publish, is replaced by the AYON asset group
            container = roots[0]
            nodes = list(container.children)

            for obj in nodes:
                # Keep the root's transform, e.g. the axis and unit
                # conversion the FBX importer applies to it
                parent_inverse = (
                    container.matrix_basis @ obj.matrix_parent_inverse
                )
                obj.parent = asset_group
                obj.matrix_parent_inverse = parent_inverse

            bpy.data.objects.remove(container)
        else:
            nodes = roots
            for obj in nodes:
                obj.parent = asset_group

        for obj in nodes:
            objects.append(obj)
            nodes.extend(list(obj.children))

        objects.reverse()

        for obj in objects:
            if obj.name not in parent.objects:
                parent.objects.link(obj)

        for obj in objects:
            plugin.add_namespace(obj, group_name)
            if obj.data is not None:
                plugin.add_namespace(obj.data, group_name)

            if obj.type == 'MESH':
                for material_slot in obj.material_slots:
                    if material_slot.material:
                        plugin.add_namespace(
                            material_slot.material, group_name
                        )
            elif obj.type == 'ARMATURE':
                anim_data = obj.animation_data
                if action is not None:
                    anim_data.action = action
                elif anim_data and anim_data.action:
                    plugin.add_namespace(anim_data.action, group_name)

            if not obj.get(AYON_PROPERTY):
                obj[AYON_PROPERTY] = dict()

            ayon_info = obj[AYON_PROPERTY]
            ayon_info.update({"container_name": group_name})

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

        self._process(libpath, asset_group, group_name, None)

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

        # Get the armature of the rig
        objects = asset_group.children
        armatures = [obj for obj in objects if obj.type == 'ARMATURE']
        action = None

        if armatures:
            armature = armatures[0]

            if armature.animation_data and armature.animation_data.action:
                action = armature.animation_data.action

        mat = asset_group.matrix_basis.copy()
        bpy.data.batch_remove(self._get_datablocks(asset_group))

        self._process(str(libpath), asset_group, object_name, action)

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
