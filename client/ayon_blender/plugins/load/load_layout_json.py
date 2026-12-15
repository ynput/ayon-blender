"""Load a layout in Blender."""
from __future__ import annotations

import collections
import json
from pathlib import Path
from pprint import pformat
from typing import Optional

import bpy
import ayon_api

from ayon_core.pipeline import (
    AYON_CONTAINER_ID,
    AVALON_CONTAINER_ID,
)
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    RepresentationContext,
)
from ayon_blender.api.constants import (
    AYON_INSTANCES,
    AYON_PROPERTY,
    VALID_EXTENSIONS
)
from ayon_blender.api import plugin
from ayon_blender.api.pipeline import (
    add_to_ayon_container,
    get_ayon_property,
)


class JsonLayoutLoader(plugin.BlenderLoadPlugin):
    """Load layout published from Unreal.

    Elements are loaded with the load plugins of the current load context,
        one batch per load plugin.
    """

    product_base_types = {"layout"}
    representations = {"*"}
    extensions = {"json"}

    label = "Load Layout"

    def _remove(self, asset_group):
        containers = []
        for obj in asset_group.children:
            if get_ayon_property(obj).get("id") not in {
                AYON_CONTAINER_ID, AVALON_CONTAINER_ID
            }:
                continue
            container = self.container_from_node(obj)
            if container is not None:
                containers.append(container)

        result = self.load_context.remove_containers(containers)
        for item_result in result.errors:
            self.log.error(
                f"Failed to remove {item_result.item.scene_identifier}:"
                f" {item_result.error}"
            )

    def _remove_animation_instances(self, asset_group):
        instances = bpy.data.collections.get(AYON_INSTANCES)
        if instances:
            anim_collections = set()
            for obj in asset_group.children:
                anim_collection = instances.children.get(
                    obj.name + "_animation")
                if anim_collection:
                    anim_collections.add(anim_collection)
            bpy.data.batch_remove(anim_collections)

    @staticmethod
    def _get_loader_identifier(product_base_type: str) -> Optional[str]:
        return {
            "rig": "BlendRigLoader",
            "model": "BlendModelLoader",
        }.get(product_base_type)

    def _process(self, libpath, asset, asset_group, actions):
        plugin.deselect_all()

        with open(libpath, "r") as fp:
            data = json.load(fp)

        element_items = []
        for element in data:
            product_base_type = (
                element.get("product_base_type")
                or element.get("product_type")
                or element.get("family")
            )
            identifier = self._get_loader_identifier(product_base_type)
            if not identifier or not self.load_context.get_plugin(identifier):
                continue

            instance_name = element.get('instance_name')

            action = None

            if actions:
                action = actions.get(instance_name, None)

            options = {
                'parent': asset_group,
                'transform': element.get('transform'),
                'action': action,
                'create_animation': product_base_type == "rig",
                'animation_asset': asset
            }

            if element.get('animation'):
                options['animation_file'] = str(Path(libpath).with_suffix(
                    '')) + "." + element.get('animation')

            element_items.append(
                (identifier, element.get('reference'), instance_name, options)
            )

        contexts_by_repre_id = self.load_context.get_representation_contexts(
            {repre_id for _, repre_id, _, _ in element_items}
        )
        items_by_identifier = collections.defaultdict(list)
        for identifier, repre_id, instance_name, options in element_items:
            context = contexts_by_repre_id.get(repre_id)
            if context is None:
                self.log.error(f"Representation '{repre_id}' not found")
                continue
            items_by_identifier[identifier].append(LoadItem(
                context,
                options=options,
                parent_id=asset_group.name,
                namespace=instance_name,
            ))

        for identifier, items in items_by_identifier.items():
            result = self.load_context.load_representations(
                identifier, items
            )
            for item_result in result.errors:
                self.log.error(
                    "Failed to load"
                    f" {item_result.item.context.representation_id}:"
                    f" {item_result.error}"
                )

        # Camera creation when loading a layout is not necessary for now,
        # but the code is worth keeping in case we need it in the future.
        # # Create the camera asset and the camera instance
        # creator_plugin = get_legacy_creator_by_name("CreateCamera")
        # if not creator_plugin:
        #     raise ValueError("Creator plugin \"CreateCamera\" was "
        #                      "not found.")

        # TODO: Refactor legacy create usage to new style creators
        # legacy_create(
        #     creator_plugin,
        #     name="camera",
        #     # name=f"{unique_number}_{product[name]}_animation",
        #     asset=asset,
        #     options={"useSelection": False}
        #     # data={"dependencies": context["representation"]["id"]}
        # )

    def load(self, item: LoadItem) -> list[ContainerItem]:
        context = item.context
        libpath = self.get_filepath(context)
        folder_name = context.folder_entity["name"]
        product_name = context.product_name

        asset_name = plugin.prepare_scene_name(folder_name, product_name)
        namespace, group_name = self.get_container_names(item)

        asset_group = bpy.data.objects.new(group_name, object_data=None)
        asset_group.empty_display_type = 'SINGLE_ARROW'
        add_to_ayon_container(asset_group)

        self._process(libpath, asset_name, asset_group, None)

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
            "project_name": context.project_name,
            "objectName": group_name,
        }
        return [self.container_from_node(asset_group)]

    def update(
        self, container: ContainerItem, context: RepresentationContext
    ) -> None:
        """Update the loaded asset.

        This will remove all objects of the current collection, load the new
        ones and add them to the collection.
        If the objects of the collection are used in another collection they
        will not be removed, only unlinked. Normally this should not be the
        case though.
        """
        repre_entity = context.representation_entity
        object_name = container["objectName"]
        asset_group = bpy.data.objects.get(object_name)
        libpath = Path(self.filepath_from_context(context))
        extension = libpath.suffix.lower()

        self.log.info(
            "Container: %s\nRepresentation: %s",
            pformat(container.scene_data, indent=2),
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

        actions = {}

        repre_ids = set()
        for obj in asset_group.children:
            obj_meta = obj.get(AYON_PROPERTY)
            repre_id = obj_meta.get("representation")
            if repre_id:
                repre_ids.add(repre_id)

        project_name = context.project_name
        hierarchy_by_repre_id = ayon_api.get_representations_hierarchy(
            project_name,
            repre_ids,
            project_fields=[],
            folder_fields=[],
            task_fields=[],
            product_fields={"productBaseType"},
            version_fields=[],
            representation_fields={"id"},
        )

        for obj in asset_group.children:
            obj_meta = obj.get(AYON_PROPERTY)
            repre_id = obj_meta.get("representation")
            hierarchy = hierarchy_by_repre_id.get(repre_id)
            if not hierarchy:
                continue
            product_base_type = hierarchy.product["productBaseType"]
            if product_base_type == "rig":
                rig = None
                for child in obj.children:
                    if child.type == 'ARMATURE':
                        rig = child
                        break
                if not rig:
                    raise Exception("No armature in the rig asset group.")
                if rig.animation_data and rig.animation_data.action:
                    namespace = obj_meta.get('namespace')
                    actions[namespace] = rig.animation_data.action

        mat = asset_group.matrix_basis.copy()

        self._remove_animation_instances(asset_group)

        self._remove(asset_group)

        self._process(str(libpath), metadata["asset_name"], asset_group, actions)

        asset_group.matrix_basis = mat

        metadata["libpath"] = str(libpath)
        metadata["representation"] = repre_entity["id"]
        metadata["project_name"] = context.project_name

    def remove(self, container: ContainerItem) -> None:
        """Remove an existing container from a Blender scene.

        Arguments:
            container (ContainerItem): Container to remove.
        """
        object_name = container["objectName"]
        asset_group = bpy.data.objects.get(object_name)

        if not asset_group:
            return

        self._remove_animation_instances(asset_group)

        self._remove(asset_group)

        bpy.data.objects.remove(asset_group)
