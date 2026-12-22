import contextlib
import hashlib
import importlib
import json
import logging
import copy
import os
import traceback
from typing import Dict, Iterable, List, Optional, Union

import addon_utils
import bpy
from ayon_core.lib import BoolDef, Logger, NumberDef, UILabelDef
from ayon_core.pipeline import registered_host
from ayon_core.pipeline.create import CreateContext
from ayon_core.lib.profiles_filtering import filter_profiles

from . import pipeline
from .constants import AYON_PROPERTY

log = Logger.get_logger(__name__)


def load_scripts(paths):
    """Copy of `load_scripts` from Blender's implementation.

    It is possible that this function will be changed in future and usage will
    be based on Blender version.

    This does not work in Blender 5+ due to `bpy_types` being unavailable. But
    usually this is not needed for Blender 5+ anyway, because it does allow
    better user scripts management through environment variables than older
    releases of Blender.
    """
    import bpy_types

    loaded_modules = set()

    previous_classes = [
        cls
        for cls in bpy.types.bpy_struct.__subclasses__()
    ]

    def register_module_call(mod):
        register = getattr(mod, "register", None)
        if register:
            try:
                register()
            except:  # noqa E722
                traceback.print_exc()
        else:
            print("\nWarning! '%s' has no register function, "
                  "this is now a requirement for registerable scripts" %
                  mod.__file__)

    def unregister_module_call(mod):
        unregister = getattr(mod, "unregister", None)
        if unregister:
            try:
                unregister()
            except:  # noqa E722
                traceback.print_exc()

    def test_reload(mod):
        # reloading this causes internal errors
        # because the classes from this module are stored internally
        # possibly to refresh internal references too but for now, best not to.
        if mod == bpy_types:
            return mod

        try:
            return importlib.reload(mod)
        except:  # noqa E722
            traceback.print_exc()

    def test_register(mod):
        if mod:
            register_module_call(mod)
            bpy.utils._global_loaded_modules.append(mod.__name__)

    from bpy_restrict_state import RestrictBlend

    with RestrictBlend():
        for base_path in paths:
            for path_subdir in bpy.utils._script_module_dirs:
                path = os.path.join(base_path, path_subdir)
                if not os.path.isdir(path):
                    continue

                bpy.utils._sys_path_ensure_prepend(path)

                # Only add to 'sys.modules' unless this is 'startup'.
                if path_subdir != "startup":
                    continue
                for mod in bpy.utils.modules_from_path(path, loaded_modules):
                    test_register(mod)

    addons_paths = []
    for base_path in paths:
        addons_path = os.path.join(base_path, "addons")
        if not os.path.exists(addons_path):
            continue
        addons_paths.append(addons_path)
        addons_module_path = os.path.join(addons_path, "modules")
        if os.path.exists(addons_module_path):
            bpy.utils._sys_path_ensure_prepend(addons_module_path)

    if addons_paths:
        # Fake addons
        origin_paths = addon_utils.paths

        def new_paths():
            paths = origin_paths() + addons_paths
            return paths

        addon_utils.paths = new_paths
        addon_utils.modules_refresh()

    # load template (if set)
    if any(bpy.utils.app_template_paths()):
        import bl_app_template_utils
        bl_app_template_utils.reset(reload_scripts=False)
        del bl_app_template_utils

    for cls in bpy.types.bpy_struct.__subclasses__():
        if cls in previous_classes:
            continue
        if not getattr(cls, "is_registered", False):
            continue
        for subcls in cls.__subclasses__():
            if not subcls.is_registered:
                print(
                    "Warning, unregistered class: %s(%s)" %
                    (subcls.__name__, cls.__name__)
                )


def append_user_scripts():
    """Apply user scripts to Blender.

    This was originally used for early Blender 4 versions due to requiring
    AYON to be sources from `BLENDER_USER_SCRIPTS` paths which unfortunately
    allowed only a single path, *and* it had the side effect of not loading the
    default user scripts anymore.

    In Blender 5+ this is irrelevant and instead additional Script Directories
    can be configured and used instead.
    """
    default_user_prefs = os.path.join(
        bpy.utils.resource_path('USER'),
        "scripts",
    )
    user_scripts = os.environ.get("AYON_BLENDER_USER_SCRIPTS") or default_user_prefs

    try:
        load_scripts(user_scripts.split(os.pathsep))
    except Exception:
        print("Couldn't load user scripts \"{}\"".format(user_scripts))
        traceback.print_exc()


def set_app_templates_path():
    # Blender requires the app templates to be in `BLENDER_USER_SCRIPTS`.
    # After running Blender, we set that variable to our custom path, so
    # that the user can use their custom app templates.

    # We look among the scripts paths for one of the paths that contains
    # the app templates. The path must contain the subfolder
    # `startup/bl_app_templates_user`.
    user_scripts = os.environ.get("AYON_BLENDER_USER_SCRIPTS")
    if not user_scripts:
        return

    paths = user_scripts.split(os.pathsep)
    app_templates_path = None
    for path in paths:
        if os.path.isdir(
                os.path.join(path, "startup", "bl_app_templates_user")):
            app_templates_path = path
            break

    if app_templates_path and os.path.isdir(app_templates_path):
        os.environ["BLENDER_USER_SCRIPTS"] = app_templates_path


def imprint(node: bpy.types.bpy_struct_meta_idprop, data: Dict):
    r"""Write `data` to `node` as userDefined attributes

    Arguments:
        node: Long name of node
        data: Dictionary of key/value pairs

    Example:
        >>> import bpy
        >>> def compute():
        ...   return 6
        ...
        >>> bpy.ops.mesh.primitive_cube_add()
        >>> cube = bpy.context.view_layer.objects.active
        >>> imprint(cube, {
        ...   "regularString": "myFamily",
        ...   "computedValue": lambda: compute()
        ... })
        ...
        >>> cube['ayon']['computedValue']
        6
    """

    imprint_data = dict()

    for key, value in data.items():
        if value is None:
            continue

        if callable(value):
            # Support values evaluated at imprint
            value = value()

        if not isinstance(value, (int, float, bool, str, list, dict)):
            raise TypeError(f"Unsupported type: {type(value)}")

        imprint_data[key] = value

    pipeline.metadata_update(node, imprint_data)


def lsattr(attr: str,
           value: Union[str, int, bool, List, Dict, None] = None) -> List:
    r"""Return nodes matching `attr` and `value`

    Arguments:
        attr: Name of Blender property
        value: Value of attribute. If none
            is provided, return all nodes with this attribute.

    Example:
        >>> lsattr("id", "myId")
        ...   [bpy.data.objects["myNode"]
        >>> lsattr("id")
        ...   [bpy.data.objects["myNode"], bpy.data.objects["myOtherNode"]]

    Returns:
        list
    """

    return lsattrs({attr: value})


def lsattrs(attrs: Dict) -> List:
    r"""Return nodes with the given attribute(s).

    Arguments:
        attrs: Name and value pairs of expected matches

    Example:
        >>> lsattrs({"age": 5})  # Return nodes with an `age` of 5
        # Return nodes with both `age` and `color` of 5 and blue
        >>> lsattrs({"age": 5, "color": "blue"})

    Returns a list.

    """

    # For now return all objects, not filtered by scene/collection/view_layer.
    matches = set()
    for _attr, datablocks in iter_bpy_prop_collection_idprop():
        for node in datablocks:
            ayon_prop = pipeline.get_ayon_property(node)
            if not ayon_prop:
                continue

            for attr, value in attrs.items():
                if (ayon_prop.get(attr)
                        and (value is None or ayon_prop.get(attr) == value)):
                    matches.add(node)
    return list(matches)


def read(node: bpy.types.bpy_struct_meta_idprop):
    """Return user-defined attributes from `node`"""

    data = dict(node.get(AYON_PROPERTY, {}))

    # Ignore hidden/internal data
    data = {
        key: value
        for key, value in data.items() if not key.startswith("_")
    }

    return data


def get_selected_collections():
    """
    Returns a list of the currently selected collections in the outliner.

    Raises:
        RuntimeError: If the outliner cannot be found in the main Blender
        window.

    Returns:
        list: A list of `bpy.types.Collection` objects that are currently
        selected in the outliner.
    """
    window = bpy.context.window or bpy.context.window_manager.windows[0]

    try:
        area = next(
            area for area in window.screen.areas
            if area.type == 'OUTLINER')
        region = next(
            region for region in area.regions
            if region.type == 'WINDOW')
    except StopIteration as e:
        raise RuntimeError("Could not find outliner. An outliner space "
                           "must be in the main Blender window.") from e

    with bpy.context.temp_override(
        window=window,
        area=area,
        region=region,
        screen=window.screen
    ):
        ids = bpy.context.selected_ids

    return [id for id in ids if isinstance(id, bpy.types.Collection)]


def get_selection(include_collections: bool = False) -> List[bpy.types.Object]:
    """
    Returns a list of selected objects in the current Blender scene.

    Args:
        include_collections (bool, optional): Whether to include selected
        collections in the result. Defaults to False.

    Returns:
        List[bpy.types.Object]: A list of selected objects.
    """
    selection = [obj for obj in bpy.context.scene.objects if obj.select_get()]

    if include_collections:
        selection.extend(get_selected_collections())

    return selection


def get_upstream_viewlayers(node: bpy.types.CompositorNodeOutputFile)-> set[str]:
    """Get view layer nodes connected to a CompositorNodeOutputFile node.

    Args:
        node (bpy.types.CompositorNodeOutputFile): The output file node to check.

    Returns:
        set[str]: A set of view layer names connected to the output file node.
    """
    if not hasattr(node, "inputs"):
        return set()
    return {
        node.layer for node in iter_viewlayer_nodes(node)
    }


def iter_viewlayer_nodes(node: bpy.types.CompositorNodeOutputFile):
    """
    Iterate through all Render Layers nodes connected to a File Output node.

    Traverses through all input connections, following through intermediate
    nodes (like Mix, Composite, etc.) to find all connected Render Layers nodes.
    Uses an iterative stack-based approach with a set to track processed nodes.

    Args:
        node: A CompositorNodeOutputFile node to find connected Render Layers
              nodes from

    Yields:
        bpy.types.CompositorNodeRLayers: Each connected Render Layers node
    """

    processed = set()
    # Stack contains a queue of nodes to process
    stack: list["bpy.types.CompositorNode"] = [node]

    while stack:
        current_node = stack.pop()

        # Skip if already processed
        if current_node in processed:
            continue

        processed.add(current_node)

        if current_node.type == "R_LAYERS":
            yield current_node
        else:
            # Add all input nodes to the stack for further traversal
            for input_socket in current_node.inputs:
                if input_socket.is_linked:
                    for link in input_socket.links:
                        stack.append(link.from_node)


def iter_images_in_node_tree(tree: bpy.types.NodeTree):
    """Iterate over all images in a node tree, including nested node groups.

    Args:
        tree (bpy.types.NodeTree): The node tree to iterate over.

    Yields:
        bpy.types.Image: Images found in the node tree.

    """
    nodes = list(tree.nodes)
    processed = set(nodes)
    for node in nodes:
        if (
            hasattr(node, "image") 
            and getattr(node, "image", None)
        ):
            yield node.image
        # Traverse down into node groups
        if (
            hasattr(node, "node_tree") 
            and getattr(node, "node_tree", None)
        ):
            children = node.node_tree.nodes
            nodes.extend(
                node for node in children
                if node not in processed
            )
            processed.update(children)


@contextlib.contextmanager
def make_material_image_paths_absolute(material_datablocks: set[bpy.types.Material]):
    """Make image paths in materials absolute during context.

    Args:
        material_datablocks (set[bpy.types.Material]): material datablocks to make
            image paths absolute for during context
    """
    original_image_paths = {}
    for material in material_datablocks:
        if not material.use_nodes:
            continue
        for image in iter_images_in_node_tree(material.node_tree):
            filepath = image.filepath
            original_image_paths[image] = filepath
            image.filepath = bpy.path.abspath(filepath)
    try:
        yield
    finally:
        for image, path in original_image_paths.items():
            image.filepath = path

@contextlib.contextmanager
def maintained_selection():
    r"""Maintain selection during context

    Example:
        >>> with maintained_selection():
        ...     # Modify selection
        ...     bpy.ops.object.select_all(action='DESELECT')
        >>> # Selection restored
    """

    previous_selection = get_selection()
    previous_active = bpy.context.view_layer.objects.active
    try:
        yield
    finally:
        # Clear the selection
        for node in get_selection():
            node.select_set(state=False)
        if previous_selection:
            for node in previous_selection:
                try:
                    node.select_set(state=True)
                except ReferenceError:
                    # This could happen if a selected node was deleted during
                    # the context.
                    log.exception("Failed to reselect")
                    continue
        try:
            bpy.context.view_layer.objects.active = previous_active
        except ReferenceError:
            # This could happen if the active node was deleted during the
            # context.
            log.exception("Failed to set active object.")


@contextlib.contextmanager
def maintained_time():
    """Maintain current frame during context."""
    current_time = bpy.context.scene.frame_current
    try:
        yield
    finally:
        bpy.context.scene.frame_current = current_time


def get_all_parents(obj):
    """Get all recursive parents of object.

    Arguments:
        obj (bpy.types.Object): Object to get all parents for.

    Returns:
        List[bpy.types.Object]: All parents of object

    """
    result = []
    while True:
        obj = obj.parent
        if not obj:
            break
        result.append(obj)
    return result


def get_objects_with_descendants(
    objects: Iterable[bpy.types.Object]
) -> set[bpy.types.Object]:
    """Return the objects including all their descendant objects.

    Blender only stores the parent on the child object, so this iterates
    `bpy.data.objects` once and walks up each object's parent chain to check
    whether it descends from any of the input objects. This is a single pass
    instead of a full scan per object as `Object.children` and
    `Object.children_recursive` would do.

    Arguments:
        objects (Iterable[bpy.types.Object]): Objects to get the
            descendants for.

    Returns:
        set[bpy.types.Object]: The input objects and all their descendants.
    """
    roots: set[bpy.types.Object] = set(objects)

    def _has_ancestor_in_roots(obj: bpy.types.Object) -> bool:
        parent = obj.parent
        while parent is not None:
            if parent in roots:
                return True
            parent = parent.parent
        return False

    descendants = {
        obj for obj in bpy.data.objects
        if obj not in roots and _has_ancestor_in_roots(obj)
    }
    return roots | descendants


def get_highest_root(objects):
    """Get the highest object (the least parents) among the objects.

    If multiple objects have the same amount of parents (or no parents) the
    first object found in the input iterable will be returned.

    Note that this will *not* return objects outside of the input list, as
    such it will not return the root of node from a child node. It is purely
    intended to find the highest object among a list of objects. To instead
    get the root from one object use, e.g. `get_all_parents(obj)[-1]`

    Arguments:
        objects (List[bpy.types.Object]): Objects to find the highest root in.

    Returns:
        Optional[bpy.types.Object]: First highest root found or None if no
            `bpy.types.Object` found in input list.

    """
    included_objects = {obj.name_full for obj in objects}
    num_parents_to_obj = {}
    for obj in objects:
        if isinstance(obj, bpy.types.Object):
            parents = get_all_parents(obj)
            # included parents
            parents = [parent for parent in parents if
                       parent.name_full in included_objects]
            if not parents:
                # A node without parents must be a highest root
                return obj

            num_parents_to_obj.setdefault(len(parents), obj)

    if not num_parents_to_obj:
        return

    minimum_parent = min(num_parents_to_obj)
    return num_parents_to_obj[minimum_parent]


def parent_to_asset_group(
    objects: List[bpy.types.Object],
    asset_group: bpy.types.Object
):
    """Parent the top-most of the objects to the asset group.

    Objects whose parent (or any ancestor) is also in `objects` keep their
    parent so the hierarchy is preserved. The world transform of each
    re-parented object is preserved.

    Arguments:
        objects (List[bpy.types.Object]): Objects to parent.
        asset_group (bpy.types.Object): The object to parent to.
    """
    objects = set(objects)
    for obj in objects:
        if any(parent in objects for parent in get_all_parents(obj)):
            continue
        matrix_world = obj.matrix_world.copy()
        obj.parent = asset_group
        obj.matrix_world = matrix_world


@contextlib.contextmanager
def attribute_overrides(
        obj,
        attribute_values
):
    """Apply attribute or property overrides during context.

    Supports nested/deep overrides, that is also why it does not use **kwargs
    as function arguments because it requires the keys to support dots (`.`).

    Example:
        >>> with attribute_overrides(scene, {
        ...     "render.fps": 30,
        ...     "frame_start": 1001}
        ... ):
        ...     print(scene.render.fps)
        ...     print(scene.frame_start)
        # 30
        # 1001

    Arguments:
        obj (Any): The object to set attributes and properties on.
        attribute_values: (dict[str, Any]): The property names mapped to the
            values that will be applied during the context.
    """
    if not attribute_values:
        # do nothing
        yield
        return

    # Helper functions to get and set nested keys on the scene object like
    # e.g. "scene.unit_settings.scale_length" or "scene.render.fps"
    # by doing `setattr_deep(scene, "unit_settings.scale_length", 10)`
    def getattr_deep(root, path):
        for key in path.split("."):
            root = getattr(root, key)
        return root

    def setattr_deep(root, path, value):
        keys = path.split(".")
        last_key = keys.pop()
        for key in keys:
            root = getattr(root, key)
        return setattr(root, last_key, value)

    # Get original values
    original = {
        key: getattr_deep(obj, key) for key in attribute_values
    }
    try:
        for key, value in attribute_values.items():
            setattr_deep(obj, key, value)
        yield
    finally:
        for key, value in original.items():
            setattr_deep(obj, key, value)


def collect_animation_defs(create_context, step=True, fps=False):
    """Get the basic animation attribute definitions for the publisher.

    Arguments:
        create_context (CreateContext): The context of publisher will be
            used to define the defaults for the attributes to use the current
            context's entity frame range as default values.
        step (bool): Whether to include `step` attribute definition.
        fps (bool): Whether to include `fps` attribute definition.

    Returns:
        List[NumberDef]: List of number attribute definitions.

    """

    # get scene values as defaults
    scene = bpy.context.scene
    # frame_start = scene.frame_start
    # frame_end = scene.frame_end
    # handle_start = 0
    # handle_end = 0

    # use task entity attributes to set defaults based on current context
    task_entity = create_context.get_current_task_entity()
    attrib: dict = task_entity["attrib"]
    frame_start = attrib["frameStart"]
    frame_end = attrib["frameEnd"]
    handle_start = attrib["handleStart"]
    handle_end = attrib["handleEnd"]

    # build attributes
    defs = [
        NumberDef("frameStart",
                  label="Frame Start",
                  default=frame_start,
                  decimals=0),
        NumberDef("frameEnd",
                  label="Frame End",
                  default=frame_end,
                  decimals=0),
        NumberDef("handleStart",
                  label="Handle Start",
                  tooltip="Frames added before frame start to use as handles.",
                  default=handle_start,
                  decimals=0),
        NumberDef("handleEnd",
                  label="Handle End",
                  tooltip="Frames added after frame end to use as handles.",
                  default=handle_end,
                  decimals=0),
    ]

    if step:
        defs.append(
            NumberDef(
                "step",
                label="Step size",
                tooltip="Number of frames to skip forward while rendering/"
                        "playing back each frame",
                default=1,
                decimals=0
            )
        )

    if fps:
        current_fps = scene.render.fps / scene.render.fps_base
        fps_def = NumberDef(
            "fps", label="FPS", default=current_fps, decimals=5
        )
        defs.append(fps_def)

    return defs


def add_cache_file(path: str) -> bpy.types.CacheFile:
    """Add new CacheFile datablock.

    bpy.ops.cachefile.open does not return the new cache file.
    As such, we need to query what was there before and using
    that find out what's new
    """
    before = set(bpy.data.cache_files)
    bpy.ops.cachefile.open(filepath=path)
    after = set(bpy.data.cache_files) - before
    new = list(after - before)
    assert len(new) == 1, f"A single CacheFile must be loaded, got: {new}"
    return new[-1]


def get_blender_version():
    """Get Blender Version
    """
    major, minor, subversion = bpy.app.version
    return major, minor, subversion


@contextlib.contextmanager
def strip_container_data(containers):
    """Remove container data during context
    """
    container_data = {}
    for container in containers:
        node = container["node"]
        # Deep copy: a shallow dict() keeps nested IDProperty groups that
        # point into the property deleted below, and writing them back
        # afterwards reads freed memory (crash in Blender 5.1 on Windows).
        container_data[node] = node.get(AYON_PROPERTY).to_dict()
        del node[AYON_PROPERTY]
    try:
        yield

    finally:
        for key, item in container_data.items():
            key[AYON_PROPERTY] = item


@contextlib.contextmanager
def strip_instance_data(node):
    """Remove instance data during context
    """
    # Deep copy, see `strip_container_data`
    previous = node.get(AYON_PROPERTY)
    previous_data = previous.to_dict() if previous is not None else {}
    try:
        node[AYON_PROPERTY]["active"] = False
        yield
    finally:
        node[AYON_PROPERTY] = previous_data


@contextlib.contextmanager
def strip_namespace(containers):
    """Strip namespace during context
    This context manager is only valid for blender version elder than 5.0.
    This would be deprecated after the blender 5.0.
    """
    if get_blender_version() >= (5, 0, 0):
        yield
        return

    nodes = [
        container["node"] for container in containers
    ]
    original_names = {}
    for node in nodes:
        if isinstance(node, bpy.types.Collection):
            children = node.children_recursive
        elif isinstance(node, bpy.types.Object):
            children = node.children
        elif isinstance(node, (bpy.types.Node, bpy.types.Action)):
            children = [node]
        else:
            raise TypeError(f"Unsupported type: {node} ({type(node)})")

        for child in children:
            original_name = child.name
            if ":" not in original_name:
                continue
            original_names[child] = original_name
            child.name = original_name.rsplit(":", 1)[-1]

    try:
        yield
    finally:
        for node, original_name in original_names.items():
            node.name = original_name


@contextlib.contextmanager
def packed_images(datablocks, logger=None):
    """Unpack packed images during context
    This will pack all unpacked images found in the given datablocks,
    and unpack them back when exiting the context.

    Args:
        datablocks (set): Datablocks to search for
            unpacked images.
        logger (logging.Logger): Logger to use for warnings if packing fails.

    """

    if logger is None:
        logger = log

    unpacked_node_images = set()
    for data in datablocks:
        if not (
            isinstance(data, bpy.types.Object) and data.type == 'MESH'
        ):
            continue
        for material_slot in data.material_slots:
            mat = material_slot.material
            if not (mat and mat.use_nodes):
                continue
            tree = mat.node_tree
            if tree.type != 'SHADER':
                continue
            for node in tree.nodes:
                if node.bl_idname != 'ShaderNodeTexImage':
                    continue
                if not node.image:
                    continue
                if node.image.packed_file is not None:
                    continue
                if node.image.source in {"SEQUENCE", "MOVIE"}:
                    logger.warning(
                        f"Image '{node.image.name}' not packed, Blender does"
                        " not support packing movies or image sequences."
                    )
                    continue

                try:
                    node.image.pack()
                except RuntimeError:
                    logger.warning(
                        f"Unable to pack node: {node}",
                        exc_info=True
                    )
                    continue
                unpacked_node_images.add(node.image)
    try:
        yield

    finally:
        for image in unpacked_node_images:
            image.unpack(method="REMOVE")


def search_replace_render_paths(src: str, dest: str) -> bool:
    """Search and replace render paths in the current scene.

    This function searches for all render paths in the current scene and
    replaces them with a new path defined by the user.

    Arguments:
        src (str): Search text to replace.
        dest (str): Replacement text for the search.

    Returns:
        bool: True if any changes were made, False otherwise.

    """
    changes = False

    # Scene
    path: str = bpy.context.scene.render.filepath
    new_path: str = path.replace(src, dest)
    if new_path != path:
        log.info(f"Updating scene render path from '{path}' to '{new_path}'")
        bpy.context.scene.render.filepath = new_path
        changes = True

    # Compositor File Output Nodes
    if get_blender_version() >= (5, 0, 0):
        node_path_attrs = ("directory", "file_name")
    else:
        node_path_attrs = ("base_path",)

    node_tree = get_scene_node_tree()
    if node_tree:
        for node in node_tree.nodes:
            if node.bl_idname != "CompositorNodeOutputFile":
                continue

            for attr in node_path_attrs:
                path: str = getattr(node, attr)
                new_path: str = path.replace(src, dest)
                if new_path == path:
                    continue

                log.info(
                    f"Updating compositor output file node {attr} render "
                    f"path from '{path}' to '{new_path}'"
                )
                setattr(node, attr, new_path)
                changes = True

    return changes


def get_scene_node_tree(ensure_exists=False):
    """Return the node tree

    Arguments:
        ensure_exists (bool): When enabled, make sure a compositor node tree is
            enabled and set.
    """
    if get_blender_version() >= (5, 0, 0):
        # Blender 5.0+
        if not bpy.context.scene.compositing_node_group and ensure_exists:
            # In Blender 5 if no comp node tree is set, create one
            tree = bpy.data.node_groups.new("Compositor Nodes",
                                            "CompositorNodeTree")
            bpy.context.scene.compositing_node_group = tree
            return tree

        return bpy.context.scene.compositing_node_group
    else:
        # Blender 4.0 and below
        if not bpy.context.scene.node_tree and ensure_exists:
            # Force enable compositor in Blender 4
            bpy.context.scene.use_nodes = True

        return bpy.context.scene.node_tree


def has_users(cache: bpy.types.CacheFile) -> bool:  # noqa: F811
    """Check if a cache file has users.

    Args:
        cache (bpy.types.CacheFile): Cache File from datablock

    Returns:
        bool: True if the cache has users, False otherwise.
    """
    if cache.users == 0:
        return False
    if cache.use_fake_user:
        return True
    # But there's an edge cases where
    # Blender still reports users but they
    # aren't actually there
    return bool(bpy.data.user_map(subset={cache})[cache])


def create_animation_instance(rig: Union[bpy.types.Collection, bpy.types.Object]):
    """Create animation instances for the given rigs.

    Args:
        rig (Union[bpy.types.Collection, bpy.types.Object]): Rig to create
        animation instances for.
    """
    creator_identifier = "io.ayon.creators.blender.animation"
    host = registered_host()
    create_context = CreateContext(host)

    create_context.create(
        creator_identifier=creator_identifier,
        variant=rig.name.split(':')[-1],
        pre_create_data={
            "use_selection": False,
            "asset_group": rig
        }
    )


def update_content_on_context_change():
    """
    This will update scene content to match new folder on context change
    """

    host = registered_host()
    create_context = CreateContext(host, discover_publish_plugins=False)
    task_entity = create_context.get_current_task_entity()

    instance_values = {
        "folderPath": create_context.get_current_folder_path(),
        "task": task_entity["name"],
    }
    creator_attribute_values = {
        "frameStart": float(task_entity["attrib"]["frameStart"]),
        "frameEnd": float(task_entity["attrib"]["frameEnd"]),
        "handleStart": float(task_entity["attrib"]["handleStart"]),
        "handleEnd": float(task_entity["attrib"]["handleEnd"]),
    }

    has_changes = False
    for instance in create_context.instances:
        for key, value in instance_values.items():
            if key not in instance or instance[key] == value:
                continue

            # Update instance value
            print(f"Updating {instance.product_name} {key} to: {value}")
            instance[key] = value
            has_changes = True

        creator_attributes = instance.creator_attributes
        for key, value in creator_attribute_values.items():
            if (
                    key not in creator_attributes
                    or creator_attributes[key] == value
            ):
                continue

            # Update instance creator attribute value
            print(f"Updating {instance.product_name} {key} to: {value}")
            creator_attributes[key] = value
            has_changes = True

    if has_changes:
        create_context.save_changes()


def prompt_reset_context():
    """Prompt the user which scene settings to match to the new context.

    Used when the workfile is saved into a different folder or task.
    """
    from qtpy import QtWidgets
    from ayon_core.tools.attribute_defs.dialog import (
        AttributeDefinitionsDialog
    )

    definitions = [
        UILabelDef(
            label=(
                "You are saving your workfile into a different folder or "
                "task.\n\n"
                "Would you like to update some settings to the new context?\n"
            )
        ),
        BoolDef(
            "frame_range",
            label="Frame Range",
            tooltip="Reset the scene frame range and FPS",
            default=True
        ),
        BoolDef(
            "resolution",
            label="Resolution",
            tooltip="Reset the render resolution",
            default=True
        ),
    ]
    if pipeline.get_blender_settings()["imageio"]["workfile"]["enabled"]:
        definitions.append(
            BoolDef(
                "colorspace",
                label="Colorspace",
                tooltip="Reset the scene color management",
                default=True
            )
        )
    definitions.append(
        BoolDef(
            "instances",
            label="Publish instances",
            tooltip="Update all publish instance's folder and task to match "
                    "the new folder and task",
            default=True
        )
    )

    dialog = AttributeDefinitionsDialog(
        definitions,
        title="Saving to different context",
        parent=QtWidgets.QApplication.activeWindow(),
    )
    accepted = dialog.exec_()
    options = dialog.get_values()
    dialog.deleteLater()
    if not accepted:
        return

    pipeline.set_context_settings(
        frame_range=options["frame_range"],
        resolution=options["resolution"],
        colorspace=options.get("colorspace", False),
    )
    if options["instances"]:
        update_content_on_context_change()


def iter_bpy_prop_collection_idprop():
    """Iterate over all Blender property collections.

    See:
        https://docs.blender.org/api/current/bpy.types.bpy_prop_collection_idprop.html
    """ # noqa
    data = bpy.data
    for attr in dir(data):
        prop = getattr(data, attr)
        if not isinstance(prop, bpy.types.bpy_prop_collection):
            continue

        # Check if this is `bpy_prop_collection_idprop` by checking for an
        # attribute this base class should expose that does not live
        # on bpy_prop_collection. In Blender 5.2+ `bpy.data.all_ids` attribute
        # was added which is a `bpy_prop_collection` but does not come with
        # the `remove` method for example which we want to skip here.
        if not hasattr(prop, "remove"):
            continue

        yield attr, prop


def clean_filename(filename: str) -> str:
    """Clean filename from characters which has reached more than maximum 63 characters.
    It would be removed after fully supporting blender 5.0, because blender 5.0 supports
    up to 255 characters for the name.

    Args:
        filename (str): The filename to clean.
    Returns:
        str: The cleaned filename.
    """
    digest = hashlib.sha1(filename.encode("utf-8")).hexdigest()[:8]
    return f"{filename[:54]}_{digest}"


def get_library_by_filepath(filepath: str) -> Optional[bpy.types.Library]:
    """Return the library datablock that was loaded from `filepath`.

    Args:
        filepath (str): The filepath of the library .blend file.

    Returns:
        Optional[bpy.types.Library]: The library, if found.
    """
    def _normalize(path: str) -> str:
        return os.path.normcase(os.path.normpath(bpy.path.abspath(path)))

    filepath = _normalize(filepath)
    for library in bpy.data.libraries:
        if _normalize(library.filepath) == filepath:
            return library
    return None


def _normalize_resolution_settings(preset: dict) -> dict:
    """Normalize resolution settings to ensure consistent keys and values.

    Args:
        preset (dict): The resolution preset to normalize.

    Returns:
        dict: The normalized resolution settings.
    """
    resolution = preset.get("resolution")
    width = resolution.get("width")
    height = resolution.get("height")
    maintain_aspect = resolution.get("maintain_aspect_ratio")
    if (
        maintain_aspect is not None
        and "maintain_aspect_ratio" not in preset
    ):
        preset["maintain_aspect_ratio"] = maintain_aspect
    if width is not None or height is not None:
        # blender requires minimum resolution of 4x4
        # it does not make sense to have a resolution smaller than 4x4
        if width < 4:
            width = 4
        if height < 4:
            height = 4
        preset["resolution"] = (width, height)
    else:
        preset.pop("resolution", None)

    preset["resolution"] = (int(resolution[0]), int(resolution[1]))
    return preset


def _normalize_image_settings(image_settings: dict) -> dict:
    """Flatten conditional image settings and drop incompatible keys."""
    if not isinstance(image_settings, dict):
        return {}

    normalized = copy.deepcopy(image_settings)
    nested_png = normalized.pop("png", None)
    nested_jpeg = normalized.pop("jpeg", None)

    raw_format = str(normalized.get("file_format") or "").lower()
    if raw_format in {"jpg", "jpeg"}:
        fmt = "JPEG"
    elif raw_format == "png":
        fmt = "PNG"
    elif raw_format:
        fmt = raw_format.upper()
    else:
        fmt = ""

    if fmt:
        normalized["file_format"] = fmt

    if fmt == "JPEG":
        if isinstance(nested_jpeg, dict):
            normalized.update(nested_jpeg)
        normalized.pop("compression", None)
        depth = normalized.get("color_depth")
        if depth is not None and str(depth) != "8":
            normalized.pop("color_depth", None)
        if normalized.get("color_mode") == "RGBA":
            normalized["color_mode"] = "RGB"
    elif fmt == "PNG":
        if isinstance(nested_png, dict):
            normalized.update(nested_png)
        normalized.pop("quality", None)
        if str(normalized.get("color_depth") or "") == "32":
            normalized["color_depth"] = "16"

    return normalized


def get_capture_preset(
    task_name: str,
    task_type: str,
    product_name: str,
    product_base_type: str,
    project_settings: dict,
    class_name: str,
    log: Optional["logging.Logger"] = None,
) -> dict:
    """Get capture preset for playblasting.
    If `product_base_type` is provided, it will be used as an additional
    filtering criterion. Logic for transitioning from old style capture preset
    to new capture preset profiles.

    Args:
        task_name (str): Task name.
        task_type (str): Task type.
        product_name (str): Product name.
        product_base_type (str): Product base type.
        project_settings (dict): Project settings.
        class_name (str): Class name for the plugin settings.
        log (logging.Logger, optional): Logging object.
    Returns:
        dict: The capture preset for playblasting.
    """
    if log is None:
        log = Logger.get_logger(__name__)

    capture_preset = None
    filtering_criteria = {
        "task_names": task_name,
        "task_types": task_type,
        "product_names": product_name,
        "product_base_types": product_base_type,
    }

    plugin_settings = project_settings["blender"]["publish"][class_name]
    # Get profiles from plugin settings
    profiles = plugin_settings.get("profiles") or []
    profile = {}
    if profiles:
        profile = filter_profiles(
            profiles,
            key_values=filtering_criteria,
            logger=log,
        ) or {}
        presets = profile.get("presets") or {}
        if presets:
            capture_preset = copy.deepcopy(presets)
            capture_preset["image_settings"] = _normalize_image_settings(
                capture_preset.get("image_settings") or {}
            )
            capture_preset = add_additional_presets(
                capture_preset, log=log
            )
            capture_preset["image_settings"] = _normalize_image_settings(
                capture_preset.get("image_settings") or {}
            )
            capture_preset = _normalize_resolution_settings(capture_preset)
        else:
            log.warning(
                f"No matching profile found for {class_name}; "
                "falling back to deprecated presets."
            )
    else:
        log.warning(
            f"No profiles present for {class_name}; "
            "falling back to deprecated presets."
        )

    # backward compatible fallback for capture preset
    if capture_preset is None:
        log.warning("Fallback to backward compatible capture preset.")
        raw_presets = plugin_settings.get("presets") or "{}"
        try:
            serialized_preset = json.loads(raw_presets)
        except (TypeError, ValueError):
            log.warning("Failed to parse deprecated capture presets JSON.")
            serialized_preset = {}
        if not isinstance(serialized_preset, dict):
            serialized_preset = {}
        if class_name == "ExtractPlayblast":
            capture_preset = serialized_preset.get("default")
        elif class_name == "ExtractThumbnail":
            fallback_base_type = next(
                iter(profile.get("product_base_types") or []),
                product_base_type if product_base_type != "review" else "model",
            )
            capture_preset = serialized_preset.get(fallback_base_type)
        else:
            raise RuntimeError(f"Unsupported class_name: {class_name}")
        if isinstance(capture_preset, dict):
            capture_preset = copy.deepcopy(capture_preset)
            if "image_settings" in capture_preset:
                capture_preset["image_settings"] = _normalize_image_settings(
                    capture_preset["image_settings"]
                )
            # Translate legacy width, height, and background_images keys.
            capture_preset = _normalize_legacy_settings(capture_preset)

            capture_preset = _normalize_resolution_settings(capture_preset)

    return capture_preset or {}


def _normalize_legacy_settings(capture_preset: dict) -> dict:
    """
    Normalize legacy width, height, and
    background image settings in the capture preset.
    This function is for maintaining backward compatibility with older
    capture presets that used separate width, height,
    and background image settings. Remove this function after users
    have migrated to the new format.

    Args:
        capture_preset (dict): Capture preset dictionary containing settings.

    Returns:
        dict: Updated capture preset with normalized legacy settings.
    """
    legacy_width = capture_preset.pop("width", None)
    legacy_height = capture_preset.pop("height", None)
    if legacy_width is not None or legacy_height is not None:
        if "resolution" not in capture_preset:
            capture_preset["resolution"] = (
                legacy_width or 0,
                legacy_height or 0,
            )
        if (
            legacy_width
            and legacy_height
            and "maintain_aspect_ratio" not in capture_preset
        ):
            capture_preset["maintain_aspect_ratio"] = False
    legacy_bg = capture_preset.pop("background_images", None)
    if legacy_bg is not None:
        camera_options = dict(
            capture_preset.get("camera_options") or {}
        )
        camera_options.setdefault("background_images", legacy_bg)
        capture_preset["camera_options"] = camera_options

    return capture_preset


def add_additional_presets(
    capture_preset: dict,
    log: Optional["logging.Logger"] = None,
) -> dict:
    """Update additional presets in playblast/thumbnail settings if present.

    Args:
        capture_preset (dict): Capture preset dictionary containing settings.
        log (logging.Logger, optional): Logger for parse warnings.

    Returns:
        dict: Updated capture preset with additional presets applied.
    """
    additional_presets = capture_preset.pop("additional_presets", None)
    if not additional_presets:
        return capture_preset

    if isinstance(additional_presets, str):
        stripped = additional_presets.strip()
        if not stripped:
            return capture_preset
        try:
            presets = json.loads(stripped)
        except (TypeError, ValueError):
            if log is not None:
                log.warning("Failed to parse additional_presets JSON.")
            return capture_preset
    elif isinstance(additional_presets, dict):
        presets = additional_presets
    else:
        return capture_preset

    if not isinstance(presets, dict) or not presets:
        return capture_preset

    def deep_update(original: dict, updates: dict) -> dict:
        """Recursively merge updates into original dict."""
        for key, value in updates.items():
            if (
                key in original
                and isinstance(original[key], dict)
                and isinstance(value, dict)
            ):
                deep_update(original[key], value)
            else:
                original[key] = value
        return original

    return deep_update(capture_preset, presets)
