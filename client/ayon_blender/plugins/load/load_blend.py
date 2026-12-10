from __future__ import annotations
from typing import Optional
from pathlib import Path

import bpy

from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_blender.api import plugin
from ayon_blender.api.lib import (
    imprint,
    create_animation_instance,
    get_library_by_filepath,
)
from ayon_blender.api.pipeline import (
    add_to_ayon_container,
    get_ayon_property
)
from ayon_blender.api.constants import AYON_PROPERTY, AYON_INSTANCES
from ayon_blender.api.material_assignments import (
    apply_material_overrides,
    get_material_baseline,
    get_material_layout,
    get_material_overrides,
    get_members_still_in_use,
    get_preserved_material_names,
    parse_material_baseline,
)


# Creator identifiers of the Animation creator. Scenes created before the
# OpenPype to AYON rename can still store the legacy identifier.
ANIMATION_CREATOR_IDENTIFIERS = {
    "io.ayon.creators.blender.animation",
    "io.openpype.creators.blender.animation",
}


def _is_animation_instance(collection) -> bool:
    """Return whether a collection is an Animation creator instance."""
    instance_data = get_ayon_property(collection)
    if not instance_data:
        return False

    creator_identifier = instance_data.get("creator_identifier") or ""
    if creator_identifier in ANIMATION_CREATOR_IDENTIFIERS:
        return True

    # Legacy instances do not define a creator identifier and only store
    # their family.
    return instance_data.get("family") == "animation"


def _get_animation_instances(datablocks) -> set:
    """Return animation instances that reference any of `datablocks`.

    Both objects and (nested) child collections are taken into account, so
    instances that were created for (part of) a container are found even when
    the referenced data is not a direct child of the container object.
    """
    instances = bpy.data.collections.get(AYON_INSTANCES)
    if not instances:
        return set()

    matching = set()
    for collection in instances.children_recursive:
        if not _is_animation_instance(collection):
            continue

        referenced = set(collection.all_objects)
        referenced.update(collection.children_recursive)
        if datablocks.intersection(referenced):
            matching.add(collection)

    return matching


def _get_container_datablocks(asset_group, members) -> set:
    """Return all datablocks that belong to the loaded container.

    The container members contain all datablocks that were appended from the
    loaded file. Note that these are not necessarily children of the container
    object (e.g. the rigs of a layout are separate top-level objects), so the
    members are the authoritative source. The object hierarchy is added as
    well for containers that were loaded without members.
    """
    datablocks = set(members)
    datablocks.add(asset_group)
    datablocks.update(asset_group.children_recursive)

    collections = [
        datablock for datablock in datablocks
        if isinstance(datablock, bpy.types.Collection)
    ]
    while collections:
        collection = collections.pop()
        datablocks.update(collection.objects)
        for child in collection.children:
            if child not in datablocks:
                datablocks.add(child)
                collections.append(child)

    return datablocks


class BlendLoader(plugin.BlenderLoader):
    """Load assets from a .blend file."""

    product_base_types = {"model", "rig", "layout", "camera", "animation"}
    product_types = product_base_types
    representations = {"*"}
    extensions = {"blend"}

    label = "Append Blend"
    icon = "code-fork"
    color = "orange"

    # From settings
    create_animation_instance_on_load = True

    @staticmethod
    def _get_asset_container(objects):
        """Return the root 'asset' group from the loaded objects.

        If not found, we create an asset group to manage the objects in
        instead. So that we encapsulate all loaded data under one object that
        will act as the container.
        """
        empties = [obj for obj in objects if obj.type == 'EMPTY']

        for empty in empties:
            # datablock is not allowed to
            empty_ayon_property = get_ayon_property(empty)
            if empty_ayon_property and empty.parent is None:
                return empty

        # In this case - the loaded objects have no asset group. And we really
        # want to create an asset group so that we can manage the objects
        # inside it. So, in this case - we create one and make it the root.
        root = bpy.data.objects.new("root", None)

        # In this case we reparent all root objects to our root
        for obj in objects:
            if not obj.parent:
                obj.parent = root

        return root

    @staticmethod
    def get_all_container_parents(asset_group):
        parent_containers = []
        parent = asset_group.parent
        while parent:
            if parent.get(AYON_PROPERTY):
                parent_containers.append(parent)
            parent = parent.parent

        return parent_containers

    def _post_process_layout(self, container, asset, representation):

        rigs = [
            obj for obj in container.children_recursive
            if (
                obj.type == 'EMPTY' and
                obj.get(AYON_PROPERTY) and
                obj.get(AYON_PROPERTY).get('family') == 'rig'
            )
        ]
        if not rigs:
            return
        # Create animation instances for each rig
        for rig in rigs:
            create_animation_instance(rig)

    def _process_data(self, libpath, group_name):
        # Append all the data from the .blend file
        names_by_attr: dict[str, list[str]] = {}
        with bpy.data.libraries.load(
            libpath, link=False, relative=False
        ) as (data_from, data_to):
            for attr in dir(data_to):
                values = getattr(data_from, attr)
                # store copy of list of names because the main list will
                # be replaced with the data from the library after the context
                names_by_attr[attr] = list(values)
                setattr(data_to, attr, values)

        # Rename the object to add the asset name
        members = []
        for attr in dir(data_to):
            from_names: list[str] = names_by_attr[attr]
            values = getattr(data_to, attr)
            if not isinstance(values, list):
                continue

            for from_name, data in zip(from_names, values):
                data.name = f"{group_name}:{from_name}"
                members.append(data)

        container = self._get_asset_container(data_to.objects)
        container.name = group_name
        container.empty_display_type = 'SINGLE_ARROW'

        # Link the collection to the scene
        bpy.context.scene.collection.objects.link(container)

        # Link all the container children to the collection
        for obj in container.children_recursive:
            bpy.context.scene.collection.objects.link(obj)

        # Remove the library from the blend file
        library = get_library_by_filepath(libpath)
        if library:
            bpy.data.libraries.remove(library)

        return container, members

    def process_asset(
        self, context: dict, name: str, namespace: Optional[str] = None,
        options: Optional[dict] = None
    ) -> Optional[list]:
        """
        Arguments:
            name: Use pre-defined name
            namespace: Use pre-defined namespace
            context: Full parenthood of representation to load
            options: Additional settings dictionary
        """
        libpath = self.filepath_from_context(context)
        folder_name = context["folder"]["name"]
        product_entity = context["product"]
        product_name = product_entity["name"]

        product_base_type = product_entity.get("productBaseType")
        if not product_base_type:
            product_base_type = product_entity.get("productType")
            if not product_base_type:
                product_base_type = "model"

        representation = context["representation"]["id"]

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        unique_number = plugin.get_unique_number(folder_name, product_name)
        group_name = plugin.prepare_scene_name(
            folder_name, product_name, unique_number
        )
        namespace = namespace or f"{folder_name}_{unique_number}"

        container, members = self._process_data(libpath, group_name)

        if self.create_animation_instance_on_load:
            if product_base_type == "layout":
                self._post_process_layout(container, folder_name, representation)

            if product_base_type == "rig":
                create_animation_instance(container)

        add_to_ayon_container(container)

        # Record the material layout as it was loaded. On update this tells us
        # which material slots were changed locally by the artist
        material_baseline = get_material_baseline(container.children_recursive)

        data = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": name,
            "namespace": namespace or '',
            "loader": str(self.__class__.__name__),
            "representation": context["representation"]["id"],
            "libpath": libpath,
            "asset_name": asset_name,
            "objectName": group_name,
            "members": members,
            "project_name": context["project"]["name"],
            "material_baseline": material_baseline,
        }

        container[AYON_PROPERTY] = data

        objects = [
            obj for obj in bpy.data.objects
            if obj.name.startswith(f"{group_name}:")
        ]

        self[:] = objects
        return objects

    def exec_update(self, container: dict, context: dict):
        """
        Update the loaded asset.
        """
        repre_entity = context["representation"]
        group_name = container["objectName"]
        asset_group = bpy.data.objects.get(group_name)
        libpath = Path(self.filepath_from_context(context)).as_posix()

        assert asset_group, (
            f"The asset is not loaded: {container['objectName']}"
        )

        transform = asset_group.matrix_basis.copy()
        # `to_dict` returns plain Python values. A shallow `dict()` would keep
        # the nested groups of the property alive, which corrupts the property
        # when it is assigned back below.
        old_data = asset_group.get(AYON_PROPERTY).to_dict()
        old_members = old_data.get("members", [])
        parent = asset_group.parent
        users_collections = asset_group.users_collection

        # Find the material slots the artist changed locally, so that they can
        # be restored on the objects of the new version.
        material_baseline = parse_material_baseline(
            old_data.get("material_baseline")
        )
        material_overrides = get_material_overrides(
            current_layout=get_material_layout(
                asset_group.children_recursive
            ),
            baseline_layout=material_baseline,
            container_name=group_name,
            logger=self.log,
        )
        # Locally renamed or duplicated materials are still container members,
        # but the new version cannot re-create them, so they must survive the
        # removal of the old version.
        preserve_materials = get_preserved_material_names(
            material_overrides, material_baseline
        )

        actions = {}
        objects_with_anim = [
            obj for obj in asset_group.children_recursive
            if obj.animation_data]
        for obj in objects_with_anim:
            # Check if the object has an action and, if so, add it to a dict
            # so we can restore it later. Save and restore the action only
            # if it wasn't originally loaded from the current asset.
            if obj.animation_data.action not in old_members:
                actions[obj.name] = obj.animation_data.action

        self._remove_container(
            container, preserve_materials=preserve_materials
        )

        asset_group, members = self._process_data(libpath, group_name)

        add_to_ayon_container(asset_group)

        # Record the material layout of the newly loaded version *before*
        # restoring the local overrides, so that the baseline keeps describing
        # the published materials.
        material_baseline = get_material_baseline(
            asset_group.children_recursive
        )
        apply_material_overrides(material_overrides, logger=self.log)

        asset_group.matrix_basis = transform
        asset_group.parent = parent

        # Restore the actions
        for obj in asset_group.children_recursive:
            if obj.name in actions:
                if not obj.animation_data:
                    obj.animation_data_create()
                obj.animation_data.action = actions[obj.name]

        # Restore the old data, but reset members, as they don't exist anymore
        # This avoids a crash, because the memory addresses of those members
        # are not valid anymore
        old_data["members"] = []
        asset_group[AYON_PROPERTY] = old_data

        new_data = {
            "libpath": libpath,
            "representation": repre_entity["id"],
            "members": members,
            "project_name": context["project"]["name"],
            "material_baseline": material_baseline,
        }

        imprint(asset_group, new_data)

        all_objects = [asset_group] + list(asset_group.children_recursive)
        for users_collection in users_collections:
            if asset_group.name not in users_collection.objects:
                for obj in all_objects:
                    users_collection.objects.link(obj)
        if bpy.context.scene.collection not in users_collections:
            for obj in all_objects:
                bpy.context.scene.collection.objects.unlink(obj)

        # We need to update all the parent container members
        parent_containers = self.get_all_container_parents(asset_group)

        for parent_container in parent_containers:
            parent_members = parent_container[AYON_PROPERTY].get("members", [])
            parent_members = (
                parent_members.tolist() 
                if not isinstance(parent_members, list) 
                else parent_members
            )
            parent_container[AYON_PROPERTY]["members"] = (
                parent_members + members)

    def exec_remove(self, container: dict) -> bool:
        """
        Remove an existing container from a Blender scene.
        """
        return self._remove_container(container)

    def _remove_container(
        self,
        container: dict,
        preserve_materials: Optional[set] = None,
    ):
        """Remove the container and the datablocks loaded with it.

        Arguments:
            container (dict): Container to remove.
            preserve_materials (Optional[set]): Names of materials that must
                not be removed, together with their dependencies, because
                they are restored after an update.
        """
        group_name = container["objectName"]
        asset_group = bpy.data.objects.get(group_name)
        if asset_group is None:
            self.log.warning(
                "Can't remove container '%s', it is not in the scene.",
                group_name
            )
            return False

        members = set(asset_group.get(AYON_PROPERTY).get("members", []))

        # Also remove the animation instances that were created for this
        # container (e.g. when loading a rig or layout).
        removed_animation_instances = self._remove_animation_instances(
            _get_container_datablocks(asset_group, members)
        )

        # We need to update all the parent container members
        parent_containers = self.get_all_container_parents(asset_group)

        for parent in parent_containers:
            parent.get(AYON_PROPERTY)["members"] = list(filter(
                lambda i: i not in members,
                parent.get(AYON_PROPERTY).get("members", [])))

        members.discard(None)
        # Animation instances are not container members, but make sure they
        # are not removed twice if they happen to be part of the members.
        members.difference_update(removed_animation_instances)
        members.add(asset_group)

        if preserve_materials:
            members = {
                member for member in members
                if not (
                    isinstance(member, bpy.types.Material)
                    and member.name in preserve_materials
                )
            }

        # Keep the dependencies of datablocks that live outside of the
        # container, e.g. the images and node groups of a material the artist
        # duplicated and edited locally. Removing those would leave the
        # artist's copy broken instead of preserving it.
        members -= get_members_still_in_use(members)

        bpy.data.batch_remove(members)
        return True

    def _remove_animation_instances(self, datablocks) -> set:
        """Remove the animation instances that use the container's datablocks."""
        animation_instances = _get_animation_instances(datablocks)
        if not animation_instances:
            return set()

        self.log.debug(
            "Removing animation instances: %s",
            ", ".join(
                sorted(collection.name for collection in animation_instances)
            )
        )
        bpy.data.batch_remove(animation_instances)
        return animation_instances
