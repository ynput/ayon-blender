"""Shared functionality for pipeline plugins for Blender."""
from __future__ import annotations

import collections
import contextlib
import itertools
import os
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import pyblish.api
import bpy

from ayon_core.pipeline import (
    Creator,
    CreatedInstance,
    LoaderPlugin,
    AYON_INSTANCE_ID,
    AVALON_INSTANCE_ID,
)
from ayon_core.pipeline.create import CreateContext
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadError,
    LoadItem,
    LoadItemResult,
    LoadPlugin,
    RepresentationContext,
)
from ayon_core.pipeline.publish import Extractor
from ayon_core.lib import BoolDef

from .pipeline import (
    get_ayon_property,
    convert_avalon_instances,
    get_ayon_container,
    containerise,
    ls,
    parse_container,
)
from .constants import (
    AYON_INSTANCES,
    AYON_PROPERTY
)
from .ops import (
    MainThreadItem,
    execute_in_main_thread
)
from .lib import (
    imprint,
    get_blender_version,
    get_scene_node_tree,
    clean_filename
)


def prepare_scene_name(
    folder_name: str, product_name: str, namespace: Optional[str] = None
) -> str:
    """Return a consistent name for an asset."""
    name = f"{folder_name}"
    if namespace:
        name = f"{name}_{namespace}"
    name = f"{name}_{product_name}"

    # Blender name for a collection or object cannot be longer than 63
    # characters. If the name is longer, it will raise an error.
    # The truncation will only happen for blender version elder than 5.0
    if get_blender_version() < (5, 0, 0) and len(name) > 63:
        name = clean_filename(name)

    return name


def get_unique_number(
    folder_name: str, product_name: str
) -> str:
    """Return a unique number based on the folder name."""
    ayon_container = get_ayon_container()
    # Check the names of both object and collection containers
    obj_asset_groups = ayon_container.objects
    obj_group_names = {
        c.name for c in obj_asset_groups
        if c.type == 'EMPTY' and c.get(AYON_PROPERTY)}
    coll_asset_groups = ayon_container.children
    coll_group_names = {
        c.name for c in coll_asset_groups
        if c.get(AYON_PROPERTY)}
    container_names = obj_group_names.union(coll_group_names)
    count = 1
    name = f"{folder_name}_{count:0>2}_{product_name}"
    while name in container_names:
        count += 1
        name = f"{folder_name}_{count:0>2}_{product_name}"
    return f"{count:0>2}"


def prepare_data(data, container_name=None):
    name = data.name
    local_data = data.make_local()
    if container_name:
        local_data.name = f"{container_name}:{name}"
    else:
        local_data.name = f"{name}"
    return local_data


def add_namespace(datablock: bpy.types.ID, namespace: str):
    """Prefix the datablock name with `namespace:` if not prefixed yet.

    Datablocks like mesh data and materials can be shared by multiple
    objects, so this avoids prefixing them more than once.
    """
    prefix = f"{namespace}:"
    if not datablock.name.startswith(prefix):
        datablock.name = f"{prefix}{datablock.name}"


def create_blender_context(active: Optional[bpy.types.Object] = None,
                           selected: Optional[bpy.types.Object] = None,
                           window: Optional[bpy.types.Window] = None):
    """Create a new Blender context override.

    If `active` is provided it is set as the active object in the override.
    If `selected` is provided it is set as `selected_objects` in the override.

    This function first prefers a VIEW_3D area (best for most ops). If no
    VIEW_3D is available in the current layout, it falls back to the first
    available area/region with a 'WINDOW' region. When Blender is running in
    background/headless mode (no windows), return a minimal context containing
    scene/view_layer/active/selected so non-UI-dependent ops still work.
    """

    # Normalize selected to a list/tuple
    if not isinstance(selected, (list, tuple)):
        selected = [selected]

    def _region_context(win_, area_, region_):
        override_context = bpy.context.copy()
        override_context['window'] = win_
        override_context['screen'] = win_.screen
        override_context['area'] = area_
        override_context['region'] = region_
        override_context['scene'] = bpy.context.scene
        override_context['active_object'] = active
        override_context['selected_objects'] = selected
        override_context['view_layer'] = bpy.context.view_layer
        return override_context

    windows = [window] if window else bpy.context.window_manager.windows
    for win in windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                for region in area.regions:
                    if region.type == 'WINDOW':
                        return _region_context(win, area, region)

    # Second pass: use first area with a WINDOW region (any area type)
    for win in windows:
        for area in win.screen.areas:
            for region in area.regions:
                if region.type == 'WINDOW':
                    return _region_context(win, area, region)

    # Headless / background fallback: provide minimal context so non-UI ops
    # work. Some operators may require a full UI context and will raise
    # accordingly.
    override_context = bpy.context.copy()
    override_context['scene'] = bpy.context.scene
    override_context['view_layer'] = bpy.context.view_layer
    override_context['active_object'] = active
    override_context['selected_objects'] = selected
    return override_context


def get_parent_collection(collection):
    """Get the parent of the input collection"""
    check_list = [bpy.context.scene.collection]

    for c in check_list:
        if collection.name in c.children.keys():
            return c
        check_list.extend(c.children)

    return None


def get_local_collection_with_name(name):
    for collection in bpy.data.collections:
        if collection.name == name and collection.library is None:
            return collection
    return None


def deselect_all():
    """Deselect all objects in the scene.

    Blender gives context error if trying to deselect object that it isn't
    in object mode.
    """
    modes = []
    active = bpy.context.view_layer.objects.active

    for obj in bpy.data.objects:
        if obj.mode != 'OBJECT':
            modes.append((obj, obj.mode))
            bpy.context.view_layer.objects.active = obj
            context_override = create_blender_context(active=obj)
            with bpy.context.temp_override(**context_override):
                bpy.ops.object.mode_set(mode='OBJECT')

    context_override = create_blender_context()
    with bpy.context.temp_override(**context_override):
        bpy.ops.object.select_all(action='DESELECT')

    for p in modes:
        bpy.context.view_layer.objects.active = p[0]
        context_override = create_blender_context(active=p[0])
        with bpy.context.temp_override(**context_override):
            bpy.ops.object.mode_set(mode=p[1])

    bpy.context.view_layer.objects.active = active


@contextlib.contextmanager
def objects_in_object_mode(objects=None):
    """Context manager that switches objects to Object Mode temporarily.

    Blender's FBX exporter (`io_scene_fbx`) stores the mode of the view
    layer's *active* object before exporting and restores it afterwards with
    `bpy.ops.object.mode_set(mode=stored_mode)`.

    Because exporters are called from AYON with a context override whose
    active object is e.g. the asset group Empty, the operator validates that
    stored mode against the overridden active object, which does not support
    it, resulting in e.g.:

        TypeError: Converting py args to operator properties:
            enum "POSE" not found in ('OBJECT',)

    Making sure every object starts in Object Mode, so there is no mode to
    restore, avoids the error entirely. Original modes are restored when
    leaving the context.
    """
    active = bpy.context.view_layer.objects.active
    if active is None or active.mode == "OBJECT":
        # fast path: nothing to switch, skip iterating the scene
        yield
        return

    if objects is None:
        candidates = [
            obj for obj in bpy.context.view_layer.objects
            if obj is not None and obj.mode != "OBJECT"
        ]
    else:
        candidates = [
            obj for obj in objects if obj is not None and obj.mode != "OBJECT"
        ]

    if active not in candidates:
        # The active object drives the mode switch, so it always has to be
        # part of the candidates, also when it is not in `objects`.
        candidates.append(active)

    if objects is not None:
        # Blender switches every object sharing the mode of the active object,
        # e.g. all armatures in Pose Mode, so these have to be restored too.
        # This has to happen after the active object was added, otherwise the
        # objects which were switched along with it are not restored.
        affected_modes = {obj.mode for obj in candidates}
        candidates = [
            obj for obj in bpy.context.view_layer.objects
            if obj is not None and obj.mode in affected_modes
        ]

    original_modes = [(obj.name, obj.mode) for obj in candidates]
    # Only two sets of objects can change selection while switching modes: the
    # ones which are selected now (they get deselected) and the candidates (they
    # get selected), so keeping just those is enough to restore it.
    # `bpy.context.selected_objects` is not available in every context the
    # extractors run in, so the view layer is scanned instead.
    selection = {}
    for obj in bpy.context.view_layer.objects:
        if obj is None:
            continue
        try:
            is_selected = obj.select_get()
        except RuntimeError:
            continue
        if is_selected:
            selection[obj.name] = True
    for obj in candidates:
        selection.setdefault(obj.name, False)
    active_name = active.name

    by_mode = {}
    for name, mode in original_modes:
        by_mode.setdefault(mode, []).append(name)

    def _switch(names, mode):
        group = [obj for obj in (bpy.data.objects.get(n) for n in names)
                 if obj is not None]
        if not group:
            return
        editable = []
        for obj in group:
            if obj.hide_viewport or obj.hide_get():
                continue
            try:
                obj.select_set(True)
            except RuntimeError:
                continue
            editable.append(obj)
        if not editable:
            return
        # `mode_set` acts on the whole selection, not only on the active object,
        # so the objects of the other mode groups have to be deselected first.
        # Otherwise they are dragged into this mode change and e.g. undo a mode
        # which was already restored. Only these objects can be selected here:
        # everything else which was selected was deselected on entry.
        for name in selection:
            obj = bpy.data.objects.get(name)
            if obj is None:
                continue
            try:
                obj.select_set(False)
            except RuntimeError:
                continue
        for obj in editable:
            try:
                obj.select_set(True)
            except RuntimeError:
                continue
        bpy.context.view_layer.objects.active = editable[0]
        override = create_blender_context(active=editable[0], selected=editable)
        with bpy.context.temp_override(**override):
            try:
                bpy.ops.object.mode_set(mode=mode)
            except RuntimeError:
                return

    try:
        for _mode, names in by_mode.items():
            _switch(names, "OBJECT")
        yield
    finally:
        for mode, names in by_mode.items():
            _switch(names, mode)
        for name, is_selected in selection.items():
            obj = bpy.data.objects.get(name)
            if obj is not None:
                try:
                    obj.select_set(is_selected)
                except RuntimeError:
                    continue

        restored_active = bpy.data.objects.get(active_name)
        if restored_active is not None:
            bpy.context.view_layer.objects.active = restored_active


class BlenderInstancePlugin(pyblish.api.InstancePlugin):
    settings_category = "blender"


class BlenderContextPlugin(pyblish.api.ContextPlugin):
    settings_category = "blender"


class BlenderExtractor(Extractor):
    settings_category = "blender"


class BlenderCreator(Creator):
    """Base class for Blender Creator plug-ins."""
    skip_instances = False
    settings_category = "blender"
    create_as_asset_group = False

    @staticmethod
    def cache_instance_data(shared_data):
        """Cache instances for Creators shared data.

        Create `blender_cached_instances` key when needed in shared data and
        fill it with all collected instances from the scene under its
        respective creator identifiers.

        If legacy instances are detected in the scene, create
        `blender_cached_legacy_instances` key and fill it with
        all legacy products from this family as a value.  # key or value?

        Args:
            shared_data(Dict[str, Any]): Shared data.

        """
        if "blender_cached_instances" not in shared_data:
            cache = {}
            cache_legacy = {}
            convert_avalon_instances()
            ayon_instances = bpy.data.collections.get(AYON_INSTANCES)
            ayon_instance_objs = (
                ayon_instances.objects if ayon_instances else []
            )

            # Consider any node tree objects as well
            node_tree_objects = []
            node_tree = get_scene_node_tree()
            if node_tree:
                node_tree_objects = node_tree.nodes

            for obj_or_col in itertools.chain(
                    ayon_instance_objs,
                    bpy.data.collections,
                    node_tree_objects
            ):
                ayon_prop = get_ayon_property(obj_or_col)
                if not ayon_prop:
                    continue

                if ayon_prop.get('id') not in {
                    AYON_INSTANCE_ID, AVALON_INSTANCE_ID
                }:
                    continue

                creator_id = ayon_prop.get("creator_identifier")
                if creator_id and "openpype" in creator_id:
                    creator_id = creator_id.replace("openpype", "ayon")
                    ayon_prop["creator_identifier"] = creator_id

                if creator_id:
                    # Creator instance
                    cache.setdefault(creator_id, []).append(obj_or_col)
                else:
                    # Legacy creator instance
                    family = ayon_prop.get('family')
                    cache_legacy.setdefault(family, []).append(obj_or_col)

            shared_data["blender_cached_instances"] = cache
            shared_data["blender_cached_legacy_instances"] = cache_legacy
        return shared_data

    def create(
        self, product_name: str, instance_data: dict, pre_create_data: dict
    ):
        """Override abstract method from Creator.
        Create new instance and store it.

        Args:
            product_name (str): Product name of created instance.
            instance_data (dict): Instance base data.
            pre_create_data (dict): Data based on pre creation attributes.
                Those may affect how creator works.
        """
        # Get Instance Container or create it if it does not exist
        ayon_instances = self._ensure_ayon_instances_collection()

        # Create asset group
        folder_name = instance_data["folderPath"].split("/")[-1]

        name = prepare_scene_name(folder_name, product_name)
        if self.create_as_asset_group:
            # Create instance as empty
            instance_node = bpy.data.objects.new(name=name, object_data=None)
            instance_node.empty_display_type = 'SINGLE_ARROW'
            ayon_instances.objects.link(instance_node)
        else:
            # Create instance collection
            instance_node = bpy.data.collections.new(name=name)
            ayon_instances.children.link(instance_node)

        self.set_instance_data(product_name, instance_data)

        # Mimic families override like `self.read` does
        instance_data["families"] = self.get_publish_families()
        product_type = instance_data.get("productType")
        if not product_type:
            product_type = self.product_base_type
        instance = CreatedInstance(
            product_base_type=self.product_base_type,
            product_type=product_type,
            product_name=product_name,
            data=instance_data,
            creator=self,
            transient_data={"instance_node": instance_node}
        )
        self._add_instance_to_context(instance)

        self.imprint(instance_node, instance_data)

        return instance_node

    def collect_instances(self):
        """Override abstract method from BlenderCreator.
        Collect existing instances related to this creator plugin."""

        # Cache instances in shared data
        self.cache_instance_data(self.collection_shared_data)

        # Get cached instances
        cached_instances = self.collection_shared_data.get(
            "blender_cached_instances"
        )
        if not cached_instances:
            return

        # Process only instances that were created by this creator
        for instance_node in cached_instances.get(self.identifier, []):
            instance_data = self.read(instance_node)

            # Create instance object from existing data
            instance = CreatedInstance.from_existing(
                instance_data=instance_data,
                creator=self,
                transient_data={"instance_node": instance_node}
            )

            # Add instance to create context
            self._add_instance_to_context(instance)

    def update_instances(self, update_list):
        """Override abstract method from BlenderCreator.
        Store changes of existing instances so they can be recollected.

        Args:
            update_list(List[UpdateData]): Changed instances
                and their changes, as a list of tuples.
        """

        for created_instance, changes in update_list:
            data = created_instance.data_to_store()
            node = created_instance.transient_data["instance_node"]
            if not node:
                # We can't update if we don't know the node
                self.log.error(
                    f"Unable to update instance {created_instance} "
                    f"without instance node."
                )
                continue

            # Rename the instance node in the scene if product
            #   or folder changed.
            # Do not rename the instance if the family is workfile, as the
            # workfile instance is included in the AYON_CONTAINER collection.
            if (
                "productName" in changes.changed_keys
                or "folderPath" in changes.changed_keys
            ) and created_instance.product_base_type != "workfile":
                folder_name = data["folderPath"].split("/")[-1]
                name = prepare_scene_name(
                    folder_name, data["productName"]
                )
                node.name = name

            self.imprint(node, data)

    def remove_instances(self, instances: List[CreatedInstance]):
        for instance in instances:
            node = instance.transient_data["instance_node"]

            # Remove collection node and its children
            if isinstance(node, bpy.types.Collection):
                # Keep child collections in the scene if only used by the
                # instance collection
                scene_collection = bpy.context.scene.collection
                for child in node.children:
                    if child.users - int(child.use_fake_user) == 1:
                        scene_collection.children.link(child)
                # Keep directly linked objects in the scene
                for obj in node.objects:
                    if len(obj.users_collection) == 1:
                        if obj.name not in bpy.context.scene.collection.objects:
                            bpy.context.scene.collection.objects.link(obj)

                bpy.data.collections.remove(node)

            # Remove object node
            elif isinstance(node, bpy.types.Object):
                bpy.data.objects.remove(node)

            # Remove compositor node
            elif isinstance(node, bpy.types.CompositorNode):
                node_tree = get_scene_node_tree()
                node_tree.nodes.remove(node)

            self._remove_instance_from_context(instance)

    def set_instance_data(
        self,
        product_name: str,
        instance_data: dict
    ):
        """Fill instance data with required items.

        Args:
            product_name (str): Product name of created instance.
            instance_data (dict): Instance base data.
            instance_node (bpy.types.ID): Instance node in blender scene.
        """
        if not instance_data:
            instance_data = {}

        instance_data.update(
            {
                "id": AYON_INSTANCE_ID,
                "creator_identifier": self.identifier,
                "productName": product_name,
            }
        )

    def _ensure_ayon_instances_collection(self) -> bpy.types.Collection:
        """Create AYON Instances collections that contains created instances.

        Returns:
            bpy.types.Collection: AYON Instances collection
        """
        node = bpy.data.collections.get(AYON_INSTANCES)
        if node:
            # Already exists, return it
            return node

        node = bpy.data.collections.new(AYON_INSTANCES)
        node.color_tag = "COLOR_04"
        node.use_fake_user = True
        bpy.context.scene.collection.children.link(node)
        return node

    def get_pre_create_attr_defs(self):
        return [
            BoolDef("use_selection",
                    label="Use selection",
                    default=True)
        ]

    def imprint(self, node, data: dict):
        """Imprint data to the instance node.

        This can be overridden by a sub-class to store certain data of the
        instance in a different way, e.g. in a custom property or the 'mute'
        state of a node.
        """
        data.pop("families", None)
        imprint(node, data)

    def read(self, node) -> dict:
        """Read data from the instance node.

        The `data` dictionary is the readily stored
        """
        ayon_property = node.get(AYON_PROPERTY)
        if not ayon_property:
            return {}

        data = ayon_property.to_dict()
        data["families"] = self.get_publish_families()
        return data

    def get_publish_families(self) -> list[str]:
        return [self.product_base_type]


class BlenderLoader(LoaderPlugin):
    """A basic AssetLoader for Blender

    This will implement the basic logic for linking/appending assets
    into another Blender scene.

    The `update` method should be implemented by a subclass, because
    it's different for different types (e.g. model, rig, animation,
    etc.).
    """
    settings_category = "blender"

    @staticmethod
    def _get_instance_empty(instance_name: str, nodes: List) -> Optional[bpy.types.Object]:
        """Get the 'instance empty' that holds the collection instance."""
        for node in nodes:
            if not isinstance(node, bpy.types.Object):
                continue
            if (node.type == 'EMPTY' and node.instance_type == 'COLLECTION'
                    and node.instance_collection and node.name == instance_name):
                return node
        return None

    @staticmethod
    def _get_instance_collection(instance_name: str, nodes: List) -> Optional[bpy.types.Collection]:
        """Get the 'instance collection' (container) for this asset."""
        for node in nodes:
            if not isinstance(node, bpy.types.Collection):
                continue
            if node.name == instance_name:
                return node
        return None

    @staticmethod
    def _get_library_from_container(container: bpy.types.Collection) -> bpy.types.Library:
        """Find the library file from the container.

        It traverses the objects from this collection, checks if there is only
        1 library from which the objects come from and returns the library.

        Warning:
            No nested collections are supported at the moment!
        """
        assert not container.children, "Nested collections are not supported."
        assert container.objects, "The collection doesn't contain any objects."
        libraries = set()
        for obj in container.objects:
            assert obj.library, f"'{obj.name}' is not linked."
            libraries.add(obj.library)

        assert len(
            libraries) == 1, "'{container.name}' contains objects from more then 1 library."

        return list(libraries)[0]

    def process_asset(self,
                      context: dict,
                      name: str,
                      namespace: Optional[str] = None,
                      options: Optional[Dict] = None):
        """Must be implemented by a subclass"""
        raise NotImplementedError("Must be implemented by a subclass")

    def load(self,
             context: dict,
             name: Optional[str] = None,
             namespace: Optional[str] = None,
             options: Optional[Dict] = None) -> Optional[bpy.types.Collection]:
        """ Run the loader on Blender main thread"""
        mti = MainThreadItem(self._load, context, name, namespace, options)
        execute_in_main_thread(mti)

    def _load(self,
              context: dict,
              name: Optional[str] = None,
              namespace: Optional[str] = None,
              options: Optional[Dict] = None
    ) -> Optional[bpy.types.Collection]:
        """Load asset via database

        Arguments:
            context: Full parenthood of representation to load
            name: Use pre-defined name
            namespace: Use pre-defined namespace
            options: Additional settings dictionary
        """
        # TODO: make it possible to add the asset several times by
        # just re-using the collection
        filepath = self.filepath_from_context(context)
        assert Path(filepath).exists(), f"{filepath} doesn't exist."

        folder_name = context["folder"]["name"]
        product_name = context["product"]["name"]
        unique_number = get_unique_number(
            folder_name, product_name
        )
        namespace = namespace or f"{folder_name}_{unique_number}"
        name = name or prepare_scene_name(
            folder_name, product_name, unique_number
        )

        return self.process_asset(
            context=context,
            name=name,
            namespace=namespace,
            options=options,
        )

    def exec_update(self, container: Dict, context: Dict):
        """Must be implemented by a subclass"""
        raise NotImplementedError("Must be implemented by a subclass")

    def update(self, container: Dict, context: Dict):
        """ Run the update on Blender main thread"""
        mti = MainThreadItem(self.exec_update, container, context)
        execute_in_main_thread(mti)

    def exec_remove(self, container: Dict) -> bool:
        """Must be implemented by a subclass"""
        raise NotImplementedError("Must be implemented by a subclass")

    def remove(self, container: Dict) -> bool:
        """ Run the remove on Blender main thread"""
        mti = MainThreadItem(self.exec_remove, container)
        execute_in_main_thread(mti)

    def switch(self, container, context):
        # Support switch in scene inventory
        self.update(container, context)


class BlenderLoadPlugin(LoadPlugin):
    """Base class for Blender load plugins.

    A container is a node with AYON container metadata, identified by its
        name. The scene is listed once for all plugins, see
        'collect_containers'. Each operation is one undo step, see
        'operation_scope'.
    """
    skip_discovery = True
    settings_category = "blender"
    icon = {"type": "awesome-font", "name": "code-fork", "color": "orange"}

    @contextlib.contextmanager
    def operation_scope(self, operation: str):
        """Make each load operation one undo step, named after it.

        Python changes to the scene are not undo steps by themselves, they
            would be undone together with the next step of the user.
            'undo_push' needs a window, which e.g. a timer that opened a
            file has no longer in its context. A failed push is logged, it
            must not fail the finished operation.
        """
        try:
            yield
        finally:
            message = f"AYON {operation}"
            override = {}
            windows = bpy.context.window_manager.windows
            if bpy.context.window is None and windows:
                override["window"] = windows[0]
            try:
                with bpy.context.temp_override(**override):
                    bpy.ops.ed.undo_push(message=message)
            except RuntimeError:
                self.log.warning(
                    "Failed to push undo step '%s'", message, exc_info=True
                )

    def get_filepath(self, context: RepresentationContext) -> str:
        """Path of the representation, which must exist."""
        path = self.filepath_from_context(context)
        if not os.path.exists(path):
            raise LoadError(f"{path} doesn't exist.")
        return path

    def get_container_names(self, item: LoadItem) -> tuple[str, str]:
        """Namespace and group name of a new container.

        The group name is unique among the containers in the scene, so is
            the namespace unless the 'namespace' option asks for one, e.g. a
            layout naming its elements.

        Returns:
            tuple[str, str]: Namespace and group name.

        """
        context = item.context
        folder_name = context.folder_entity["name"]
        product_name = context.product_name
        unique_number = get_unique_number(folder_name, product_name)
        namespace = (
            item.options.get("namespace") or f"{folder_name}_{unique_number}"
        )
        group_name = prepare_scene_name(
            folder_name, product_name, unique_number
        )
        return namespace, group_name

    def get_create_context(self) -> CreateContext:
        """CreateContext shared by the plugins of the current operation.

        Creating one discovers all creators and publish plugins, so it is
            created once per operation, e.g. for animation instances of
            rigs.
        """
        data = self.load_context.operation_shared_data
        create_context = data.get("create_context")
        if create_context is None:
            create_context = CreateContext(self.load_context.host)
            data["create_context"] = create_context
        return create_context

    def collect_containers(self) -> list[ContainerItem]:
        return [
            self.container_from_record(record)
            for record in self.get_container_records()
        ]

    def get_container_records(self) -> list[dict[str, Any]]:
        """'ls()' records of the containers of this plugin.

        The scene is listed once per collection for all plugins.
        """
        data = self.load_context.collection_shared_data
        records_by_loader = data.get("blender_containers")
        if records_by_loader is None:
            records_by_loader = collections.defaultdict(list)
            for record in ls():
                records_by_loader[record.get("loader")].append(record)
            data["blender_containers"] = records_by_loader
        return records_by_loader.get(self.identifier, [])

    def container_from_record(
        self,
        record: dict[str, Any],
        scene_identifier: Optional[str] = None,
    ) -> ContainerItem:
        """Container of an 'ls()' record.

        The node is kept as 'node', the record as 'host_record' for
            inventory actions.

        Args:
            record (dict[str, Any]): Record of the container's node.
            scene_identifier (Optional[str]): Identifier, when the node's
                name is not unique in the scene.

        Returns:
            ContainerItem: Container of the node.

        """
        return ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=scene_identifier or record["objectName"],
            project_name=(
                record.get("project_name")
                or self.load_context.get_project_name()
            ),
            representation_id=record["representation"],
            label=record["name"],
            namespace=record["namespace"],
            version_locked=bool(record.get("version_locked")),
            transient_data={"node": record["node"], "host_record": record},
        )

    def container_from_node(self, node) -> ContainerItem:
        """Container of a node with container metadata."""
        return self.container_from_record(parse_container(node))

    def containerise(
        self,
        context: RepresentationContext,
        name: str,
        namespace: str,
        nodes: List,
        suffix: str = "CON",
    ) -> ContainerItem:
        """Bundle nodes into a container collection of this plugin."""
        node = containerise(
            name=name,
            namespace=namespace,
            nodes=nodes,
            context=context.to_legacy_dict(),
            loader=self.identifier,
            suffix=suffix,
        )
        return self.container_from_node(node)

    def remove_datablocks_batch(
        self,
        containers: list[ContainerItem],
        get_datablocks: Callable[[ContainerItem], Iterable[bpy.types.ID]],
    ) -> list[LoadItemResult]:
        """Remove the datablocks of containers at once.

        Blender scans the whole file to clear the usages of removed
            datablocks, once for each 'bpy.data.batch_remove' call.

        Args:
            containers (list[ContainerItem]): Containers to remove.
            get_datablocks (Callable): Datablocks to remove for a container.

        Returns:
            list[LoadItemResult]: Result per container.

        """
        results = []
        datablocks = set()
        for container in containers:
            try:
                datablocks.update(get_datablocks(container))
            except Exception as exc:
                self.log.warning("Remove failed", exc_info=True)
                results.append(LoadItemResult.from_exception(container, exc))
                continue
            results.append(LoadItemResult(container))

        datablocks.discard(None)
        if datablocks:
            bpy.data.batch_remove(datablocks)
        return results
