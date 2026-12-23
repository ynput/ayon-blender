from __future__ import annotations
from pathlib import Path

import bpy

from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)
from ayon_blender.api import plugin
from ayon_blender.api.lib import (
    imprint,
    get_library_by_filepath,
)
from ayon_blender.api.constants import (
    AYON_CONTAINERS,
    AYON_PROPERTY,
)
from ayon_blender.api.pipeline import (
    add_to_ayon_container,
    get_ayon_property
)


class BlendSceneLoader(plugin.BlenderLoadPlugin):
    """Load assets from a .blend file."""

    product_base_types = {"blendScene"}
    representations = {"*"}
    extensions = {"blend"}

    label = "Append Blend"

    @staticmethod
    def _get_asset_container(collections):
        for coll in collections:
            parents = [c for c in collections if c.user_of_id(coll)]
            coll_ayon_prop = get_ayon_property(coll)
            if coll_ayon_prop and not parents:
                return coll

        return None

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

            # Blender 5.0 also has `version` (tuple) and `Done` (bool)
            # attributes on the data that we do not want to touch
            # TODO: Find a more reliable way to find the right attributes
            if not isinstance(values, list):
                continue

            for from_name, data in zip(from_names, values):
                data.name = f"{group_name}:{from_name}"
                members.append(data)

        container = self._get_asset_container(
            data_to.collections)
        assert container, "No asset group found"

        container.name = group_name

        # Link the group to the scene
        bpy.context.scene.collection.children.link(container)

        # Remove the library from the blend file
        library = get_library_by_filepath(libpath)
        if library:
            bpy.data.libraries.remove(library)

        return container, members

    def _load_representation(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        libpath = self.get_filepath(context)
        folder_name = context.folder_entity["name"]
        product_name = context.product_name

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        namespace, group_name = self.get_container_names(item)

        container, members = self._process_data(
            libpath, group_name
        )

        add_to_ayon_container(container)

        data = {
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "name": product_name,
            "namespace": namespace,
            "loader": self.identifier,
            "representation": context.representation_id,
            "libpath": libpath,
            "asset_name": asset_name,
            "objectName": group_name,
            "members": members,
            "project_name": context.project_name,
        }

        container[AYON_PROPERTY] = data
        return [self.container_from_node(container)]

    def _update_container(
        self, container: ContainerItem, context: RepresentationContext
    ) -> list[ContainerItem]:
        """Update the loaded asset.

        The asset group is loaded again, so the container is replaced.
        """
        group_name = container.scene_identifier
        asset_group = bpy.data.collections.get(group_name)
        libpath = Path(self.filepath_from_context(context)).as_posix()

        assert asset_group, (
            f"The asset is not loaded: {container.scene_identifier}"
        )

        # Get the parents of the members of the asset group, so we can
        # re-link them after the update.
        # Also gets the transform for each object to reapply after the update.
        collection_parents = {}
        member_transforms = {}
        members = asset_group.get(AYON_PROPERTY).get("members", [])
        loaded_collections = {c for c in bpy.data.collections if c in members}
        loaded_collections.add(bpy.data.collections.get(AYON_CONTAINERS))
        for member in members:
            if isinstance(member, bpy.types.Object):
                member_parents = set(member.users_collection)
                member_transforms[member.name] = member.matrix_basis.copy()
            elif isinstance(member, bpy.types.Collection):
                member_parents = {
                    c for c in bpy.data.collections if c.user_of_id(member)}
            else:
                continue

            member_parents = member_parents.difference(loaded_collections)
            if member_parents:
                collection_parents[member.name] = list(member_parents)

        old_data = dict(asset_group.get(AYON_PROPERTY))

        bpy.data.batch_remove(self._get_remove_datablocks(container))

        asset_group, members = self._process_data(
            libpath, group_name
        )

        for member in members:
            if member.name in collection_parents:
                for parent in collection_parents[member.name]:
                    if isinstance(member, bpy.types.Object):
                        parent.objects.link(member)
                    elif isinstance(member, bpy.types.Collection):
                        parent.children.link(member)
            if member.name in member_transforms and isinstance(
                member, bpy.types.Object
            ):
                member.matrix_basis = member_transforms[member.name]

        add_to_ayon_container(asset_group)
        # Restore the old data, but reset members, as they don't exist anymore
        # This avoids a crash, because the memory addresses of those members
        # are not valid anymore
        old_data["members"] = []
        asset_group[AYON_PROPERTY] = old_data

        new_data = {
            "libpath": libpath,
            "representation": context.representation_id,
            "members": members,
            "project_name": context.project_name,
        }

        imprint(asset_group, new_data)
        if bpy.context.scene.collection not in loaded_collections:
            bpy.context.scene.collection.children.unlink(asset_group)
        return [self.container_from_node(asset_group)]

    def remove(
        self, containers: list[ContainerItem]
    ) -> list[LoadItemResult]:
        """Remove containers from the Blender scene."""
        return self.remove_datablocks_batch(
            containers, self._get_remove_datablocks
        )

    def _get_remove_datablocks(self, container: ContainerItem) -> set:
        group_name = container.scene_identifier
        asset_group = bpy.data.collections.get(group_name)

        members = set(asset_group.get(AYON_PROPERTY).get("members", []))
        members.discard(None)
        members.add(asset_group)
        return members
