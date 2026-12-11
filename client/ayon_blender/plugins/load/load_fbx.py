"""Load an asset in Blender from an Alembic file."""

from pathlib import Path
from pprint import pformat
from typing import Dict, List, Optional

import bpy

from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_blender.api import plugin, lib
from ayon_blender.api.constants import (
    AYON_PROPERTY,
    VALID_EXTENSIONS,
)
from ayon_blender.api.pipeline import add_to_ayon_container
from ayon_blender.api.material_assignments import (
    collect_material_update_data,
    get_material_baseline,
    get_members_still_in_use,
    get_preserved_material_names,
    get_published_materials,
    restore_material_overrides,
)


class FbxModelLoader(plugin.BlenderLoader):
    """Load FBX models.

    Stores the imported asset in an empty named after the asset.
    """

    product_base_types = {"*"}
    product_types = product_base_types
    representations = {"*"}
    extensions = {"fbx"}

    label = "Load FBX"
    icon = "code-fork"
    color = "orange"

    def _remove(self, asset_group, remove_asset_group=False,
                preserve_materials=None, baseline_layout=None):
        """Remove the datablocks that were loaded with the container.

        Arguments:
            asset_group (bpy.types.Object): Container to remove the content of.
            remove_asset_group (bool): Whether to also remove the container.
            preserve_materials (Optional[set]): Names of materials that must
                not be removed because they were assigned locally and need to
                be restored after the update.
            baseline_layout (Optional[Dict[str, list]]): Baseline material
                layout of the container, used to remove published materials
                that are no longer assigned to container objects.
        """
        datablocks = set()
        preserve_materials = preserve_materials or set()
        objects = set(asset_group.children_recursive)

        for obj in objects:
            if obj.type in {"MESH", "CURVE"}:
                for material_slot in obj.material_slots:
                    material = material_slot.material
                    if (
                        material
                        and material.library is None
                        and material.name not in preserve_materials
                    ):
                        datablocks.add(material)
            if obj.type in {"MESH", "CURVE", "ARMATURE"} and obj.data:
                datablocks.add(obj.data)
            elif obj.type == "EMPTY":
                datablocks.add(obj)

        if baseline_layout is not None:
            published_materials = get_published_materials(
                objects, baseline_layout
            )
            datablocks.update(
                material for material in published_materials
                if material.name not in preserve_materials
            )

        container_datablocks = (
            objects
            | {obj.data for obj in objects if obj.data is not None}
            | datablocks
        )
        if remove_asset_group:
            datablocks.add(asset_group)
            container_datablocks.add(asset_group)

        datablocks -= get_members_still_in_use(container_datablocks)
        bpy.data.batch_remove(datablocks)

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

    def process_asset(
        self, context: dict, name: str, namespace: Optional[str] = None,
        options: Optional[Dict] = None
    ) -> Optional[List]:
        """
        Arguments:
            name: Use pre-defined name
            namespace: Use pre-defined namespace
            context: Full parenthood of representation to load
            options: Additional settings dictionary
        """
        libpath = self.filepath_from_context(context)
        folder_name = context["folder"]["name"]
        product_name = context["product"]["name"]

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        unique_number = plugin.get_unique_number(folder_name, product_name)
        group_name = plugin.prepare_scene_name(
            folder_name, product_name, unique_number
        )
        namespace = namespace or f"{folder_name}_{unique_number}"

        asset_group = bpy.data.objects.new(group_name, object_data=None)
        add_to_ayon_container(asset_group)

        objects = self._process(libpath, asset_group, group_name, None)

        objects = []
        nodes = list(asset_group.children)

        for obj in nodes:
            objects.append(obj)
            nodes.extend(list(obj.children))

        bpy.context.scene.collection.objects.link(asset_group)

        # Record the material layout as it was loaded. On update this tells us
        # which material slots were changed locally by the artist
        material_baseline = get_material_baseline(
            asset_group.children_recursive
        )

        asset_group[AYON_PROPERTY] = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": name,
            "namespace": namespace or '',
            "loader": str(self.__class__.__name__),
            "representation": context["representation"]["id"],
            "libpath": libpath,
            "asset_name": asset_name,
            "objectName": group_name,
            "project_name": context["project"]["name"],
            "material_baseline": material_baseline,
        }

        self[:] = objects
        return objects

    def exec_update(self, container: Dict, context: Dict):
        """Update the loaded asset.

        This will remove all objects of the current collection, load the new
        ones and add them to the collection.
        If the objects of the collection are used in another collection they
        will not be removed, only unlinked. Normally this should not be the
        case though.

        Warning:
            No nested collections are supported at the moment!
        """
        repre_entity = context["representation"]
        object_name = container["objectName"]
        asset_group = bpy.data.objects.get(object_name)
        libpath = Path(self.filepath_from_context(context))
        extension = libpath.suffix.lower()

        self.log.info(
            "Container: %s\nRepresentation: %s",
            pformat(container, indent=2),
            pformat(repre_entity, indent=2),
        )

        assert asset_group, (
            f"The asset is not loaded: {container['objectName']}"
        )
        assert libpath, (
            "No existing library file found for {container['objectName']}"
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

        # Find the material slots the artist changed locally, so that they can
        # be restored on the objects of the new version.
        material_baseline, material_overrides = collect_material_update_data(
            asset_group.children_recursive,
            metadata.get("material_baseline"),
            container_name=object_name,
            logger=self.log,
        )

        self._remove(
            asset_group,
            preserve_materials=get_preserved_material_names(
                material_overrides,
                baseline_layout=material_baseline,
            ),
            baseline_layout=material_baseline,
        )

        self._process(str(libpath), asset_group, object_name, action)

        material_baseline = restore_material_overrides(
            asset_group.children_recursive,
            material_overrides,
            logger=self.log,
        )

        asset_group.matrix_basis = mat

        metadata["libpath"] = str(libpath)
        metadata["representation"] = repre_entity["id"]
        metadata["project_name"] = context["project"]["name"]
        metadata["material_baseline"] = material_baseline

    def exec_remove(self, container: Dict) -> bool:
        """Remove an existing container from a Blender scene.

        Arguments:
            container (ayon:container-1.0): Container to remove,
                from `host.ls()`.

        Returns:
            bool: Whether the container was deleted.

        Warning:
            No nested collections are supported at the moment!
        """
        object_name = container["objectName"]
        asset_group = bpy.data.objects.get(object_name)

        if not asset_group:
            return False

        self._remove(asset_group, remove_asset_group=True)

        return True
