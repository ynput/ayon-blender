import os
import sys
import traceback
from functools import partial
from typing import Callable, Dict, Iterator, List, Optional, Union

import bpy

import pyblish.api

from ayon_core.host import (
    ContextChangeData,
    ContextChangeReason,
    HostBase,
    IWorkfileHost,
    IPublishHost,
    ILoadHost
)
from ayon_core.pipeline import (
    register_creator_plugin_path,
    register_inventory_action_path,
    register_workfile_build_plugin_path,
    deregister_creator_plugin_path,
    deregister_workfile_build_plugin_path,
    deregister_inventory_action_path,
    AYON_CONTAINER_ID,
    AVALON_CONTAINER_ID,
    get_current_project_name
)
from ayon_core.pipeline.context_tools import (
    get_current_task_entity
)
from ayon_core.pipeline.load import (
    deregister_load_plugin_path,
    register_load_plugin_path,
)
from ayon_core.lib import (
    Logger,
    register_event_callback,
    emit_event,
    filter_profiles
)
from ayon_core.settings import get_project_settings
# TODO: Import directly once 'package.py' requires an ayon-core version
#   with task in-use notification (ynput/ayon-core#2160). Until then the
#   addon also works with older ayon-core versions.
try:
    from ayon_core.host import ITaskInUseHost
    from ayon_core.pipeline.workfile.task_usage import (
        install_task_usage_tracker,
    )
    HAS_TASK_IN_USE = True
except ImportError:
    class ITaskInUseHost:
        """Interface is not available in older ayon-core versions."""

    HAS_TASK_IN_USE = False

from ayon_blender import BLENDER_ADDON_ROOT

from . import colorspace
from . import lib
from . import ops

from .constants import (
    AVALON_INSTANCES,
    AYON_INSTANCES,
    AVALON_CONTAINERS,
    AYON_CONTAINERS,
    AVALON_PROPERTY,
    AYON_PROPERTY,
    IS_HEADLESS
)
from .lib import search_replace_render_paths

from .workio import (
    new_file,
    open_file,
    save_file,
    current_file,
    has_unsaved_changes,
    file_extensions,
)

PLUGINS_DIR = os.path.join(BLENDER_ADDON_ROOT, "plugins")
PUBLISH_PATH = os.path.join(PLUGINS_DIR, "publish")
LOAD_PATH = os.path.join(PLUGINS_DIR, "load")
CREATE_PATH = os.path.join(PLUGINS_DIR, "create")
INVENTORY_ACTION_PATH = os.path.join(PLUGINS_DIR, "inventory")
WORKFILE_BUILD_PATH = os.path.join(PLUGINS_DIR, "workfile_build")

ORIGINAL_EXCEPTHOOK = sys.excepthook


log = Logger.get_logger(__name__)

CONTAINER_REQUIRED_KEYS = (
    "schema",
    "id",
    "name",
    "namespace",
    "loader",
    "representation",
)

_is_opening_workfile_template = False
_build_template_timers: Dict[bool, Callable] = {}


class BlenderHost(
    HostBase, IWorkfileHost, IPublishHost, ILoadHost, ITaskInUseHost
):
    name = "blender"
    supports_new_workfile = True

    def get_app_information(self):
        from ayon_core.host import ApplicationInformation

        return ApplicationInformation(
            app_name="Blender",
            app_version=bpy.app.version_string,
        )

    def install(self):
        """Override install method from HostBase.
        Install Blender host functionality."""
        install()
        if HAS_TASK_IN_USE and not IS_HEADLESS:
            install_task_usage_tracker(self)

    def get_containers(self) -> Iterator:
        """List containers from active Blender scene."""
        return ls()

    def get_workfile_extensions(self) -> List[str]:
        """Override get_workfile_extensions method from IWorkfileHost.
        Get workfile possible extensions.

        Returns:
            List[str]: Workfile extensions.
        """
        return file_extensions()

    def save_workfile(self, dst_path: str = None):
        """Override save_workfile method from IWorkfileHost.
        Save currently opened workfile.

        Args:
            dst_path (str): Where the current scene should be saved. Or use
                current path if `None` is passed.
        """
        save_file(dst_path if dst_path else bpy.data.filepath)

    def open_workfile(self, filepath: str):
        """Override open_workfile method from IWorkfileHost.
        Open workfile at specified filepath in the host.

        Args:
            filepath (str): Path to workfile.
        """
        open_file(filepath)

    def create_new_workfile(self, new_workfile_context):
        """Override create_new_workfile method from IWorkfileHost.
        Start a new workfile from the Blender startup file.

        The 'load_post' handler applies the current context settings to the
        new scene, so the context must be changed before this is called.

        Args:
            new_workfile_context (NewWorkfileContext): Context of the new
                workfile.
        """
        new_file()

    def get_current_workfile(self) -> str:
        """Override get_current_workfile method from IWorkfileHost.
        Retrieve currently opened workfile path.

        Returns:
            str: Path to currently opened workfile.
        """
        return current_file()

    def workfile_has_unsaved_changes(self) -> bool:
        """Override wokfile_has_unsaved_changes method from IWorkfileHost.
        Returns True if opened workfile has no unsaved changes.

        Returns:
            bool: True if scene is saved and False if it has unsaved
                modifications.
        """
        return has_unsaved_changes()

    def get_context_data(self) -> dict:
        """Override abstract method from IPublishHost.
        Get global data related to creation-publishing from workfile.

        Returns:
            dict: Context data stored using 'update_context_data'.
        """
        property = bpy.context.scene.get(AYON_PROPERTY)
        if property:
            return property.to_dict()
        return {}

    def update_context_data(self, data: dict, changes: dict):
        """Override abstract method from IPublishHost.
        Store global context data to workfile.

        Args:
            data (dict): New data as are.
            changes (dict): Only data that has been changed. Each value has
                tuple with '(<old>, <new>)' value.
        """
        bpy.context.scene[AYON_PROPERTY] = data

    def _after_context_change(self, context_change_data: ContextChangeData):
        """Offer to match the scene to the new context when saving into it.

        Args:
            context_change_data (ContextChangeData): Object with information
                about context change.
        """
        super()._after_context_change(context_change_data)
        if IS_HEADLESS:
            return

        if context_change_data.reason == ContextChangeReason.workfile_save:
            lib.prompt_reset_context()


def pype_excepthook_handler(*args):
    traceback.print_exception(*args)


def install():
    """Install Blender configuration for AYON."""
    sys.excepthook = pype_excepthook_handler

    pyblish.api.register_host("blender")
    pyblish.api.register_plugin_path(str(PUBLISH_PATH))

    register_load_plugin_path(str(LOAD_PATH))
    register_creator_plugin_path(str(CREATE_PATH))
    register_inventory_action_path(str(INVENTORY_ACTION_PATH))
    register_workfile_build_plugin_path(str(WORKFILE_BUILD_PATH))

    if lib.get_blender_version() < (5, 0, 0):
        # User script directories had issues in custom management in older
        # Blender releases - appending user scripts within AYON was a
        # workaround only in-place to solve that issue.
        lib.append_user_scripts()
    lib.set_app_templates_path()

    register_event_callback("new", on_new)
    register_event_callback("open", on_open)
    register_event_callback("before.save", on_before_save)

    _register_callbacks()

    if not IS_HEADLESS:
        ops.register()

        # should be performed after registering the plugin
        _deferred_build_workfile_from_template(on_app_launched=True)


def uninstall():
    """Uninstall Blender configuration for AYON."""
    sys.excepthook = ORIGINAL_EXCEPTHOOK

    pyblish.api.deregister_host("blender")
    pyblish.api.deregister_plugin_path(str(PUBLISH_PATH))

    deregister_load_plugin_path(str(LOAD_PATH))
    deregister_creator_plugin_path(str(CREATE_PATH))
    deregister_inventory_action_path(str(INVENTORY_ACTION_PATH))
    deregister_workfile_build_plugin_path(str(WORKFILE_BUILD_PATH))

    if not IS_HEADLESS:
        ops.unregister()


def show_message(title, message):
    from ayon_core.tools.utils import show_message_dialog
    from .ops import BlenderApplication

    BlenderApplication.get_app()

    show_message_dialog(
        title=title,
        message=message,
        level="warning")


def message_window(title, message):
    from .ops import (
        MainThreadItem,
        execute_in_main_thread,
        _process_app_events
    )

    mti = MainThreadItem(show_message, title, message)
    execute_in_main_thread(mti)
    _process_app_events()


def get_frame_range(task_entity=None) -> Union[Dict[str, int], None]:
    """Get the task entity's frame range and handles

    Args:
        task_entity (Optional[dict]): Task Entity.
            When not provided defaults to current context task.

    Returns:
        Union[Dict[str, int], None]: Dictionary with
            frame start, frame end, handle start, handle end.
    """
    # Set frame start/end
    if task_entity is None:
        task_entity = get_current_task_entity(fields={"attrib"})
    task_attributes = task_entity["attrib"]
    frame_start = int(task_attributes["frameStart"])
    frame_end = int(task_attributes["frameEnd"])
    handle_start = int(task_attributes["handleStart"])
    handle_end = int(task_attributes["handleEnd"])
    frame_start_handle = frame_start - handle_start
    frame_end_handle = frame_end + handle_end

    return {
        "frameStart": frame_start,
        "frameEnd": frame_end,
        "handleStart": handle_start,
        "handleEnd": handle_end,
        "frameStartHandle": frame_start_handle,
        "frameEndHandle": frame_end_handle,
    }


def set_context_settings(frame_range: bool = True,
                         resolution: bool = True,
                         scene_units: bool = False,
                         colorspace: bool = False):
    """Set context settings for the current scene.

    Args:
        frame_range (bool): Set frame range context variable.
        resolution (bool): Set resolution context variable.
        scene_units (bool): Set scene units context variable.
        colorspace (bool): Set the workfile color management from settings.
    """
    task_entity = get_current_task_entity()
    if not task_entity:
        # No task entity found, nothing to set
        return
    if frame_range:
        set_frame_range(task_entity)
    if resolution:
        set_resolution(task_entity)
    if scene_units:
        set_unit_scale_from_settings(scene_units=scene_units)
    if colorspace:
        set_colorspace_from_settings()


def set_frame_range(entity: dict):
    scene = bpy.context.scene

    # Default scene settings
    frame_start = scene.frame_start
    frame_end = scene.frame_end
    fps = scene.render.fps / scene.render.fps_base

    if not entity:
        return

    attrib = entity["attrib"]
    if attrib.get("frameStart"):
        frame_start = attrib.get("frameStart")
    if attrib.get("frameEnd"):
        frame_end = attrib.get("frameEnd")
    if attrib.get("fps"):
        fps = attrib.get("fps")

    # Should handles be included, defined by settings
    settings = get_project_settings(get_current_project_name())
    task_type = entity.get("taskType")
    include_handles_settings = settings["blender"]["include_handles"]
    include_handles = include_handles_settings["include_handles_default"]
    profile = filter_profiles(
        include_handles_settings["profiles"],
        key_values={
            "task_types": task_type,
            "task_names": entity["name"]
        }
    )
    if profile:
        include_handles = profile["include_handles"]
    if include_handles:
        frame_start -= int(attrib.get("handleStart", 0))
        frame_end += int(attrib.get("handleEnd", 0))

    scene.frame_start = frame_start
    scene.frame_end = frame_end
    scene.render.fps = round(fps)
    scene.render.fps_base = round(fps) / fps


def set_resolution(entity: dict):
    scene = bpy.context.scene

    # Default scene settings
    resolution_x = scene.render.resolution_x
    resolution_y = scene.render.resolution_y

    if not entity:
        return

    attrib = entity["attrib"]
    if attrib.get("resolutionWidth"):
        resolution_x = attrib.get("resolutionWidth")
    if attrib.get("resolutionHeight"):
        resolution_y = attrib.get("resolutionHeight")

    scene.render.resolution_x = resolution_x
    scene.render.resolution_y = resolution_y


def set_unit_scale_from_settings(blender_settings=None, scene_units=False):
    if blender_settings is None:
        blender_settings = get_blender_settings()
    unit_scale_settings = blender_settings.get("unit_scale_settings")
    unit_scale_enabled = unit_scale_settings.get("enabled")
    if unit_scale_enabled or scene_units:
        unit_scale = unit_scale_settings["base_file_unit_scale"]
        bpy.context.scene.unit_settings.scale_length = unit_scale


def set_colorspace_from_settings(blender_settings=None):
    if blender_settings is None:
        blender_settings = get_blender_settings()
    workfile_settings = blender_settings["imageio"]["workfile"]
    if not workfile_settings["enabled"]:
        return
    colorspace.set_scene_colorspace(
        bpy.context.scene,
        display=workfile_settings["display"],
        view=workfile_settings["view"],
        look=workfile_settings["look"],
        working_space=workfile_settings["working_space"],
        sequencer_colorspace=workfile_settings["sequencer_colorspace"],
        exposure=workfile_settings["exposure"],
        gamma=workfile_settings["gamma"],
    )


def get_blender_settings(project_name=None) -> Dict:
    if not project_name:
        project_name = get_current_project_name()
    return get_project_settings(project_name).get("blender")


def on_new():
    settings = get_blender_settings()
    set_resolution_startup = settings.get("set_resolution_startup")
    set_frames_startup = settings.get("set_frames_startup")

    task_entity = get_current_task_entity()

    if set_resolution_startup:
        set_resolution(task_entity)
    if set_frames_startup:
        set_frame_range(task_entity)

    set_unit_scale_from_settings(blender_settings=settings)
    set_colorspace_from_settings(blender_settings=settings)

    if not IS_HEADLESS:
        _deferred_build_workfile_from_template()


def _build_from_template_timer(on_app_launched: bool = False) -> Optional[float]:
    """Build first workfile from template after Blender startup settles.

    Running this during load_post/homefile initialization can be unstable,
    so defer execution and retry until context is ready.

    Args:
        on_app_launched (bool): Whether this is being called on application
            launch or on new file creation.
    Returns:
        Optional[float]: Return None to stop the timer, or a float to retry
            after that many seconds.
    """
    # Import here to avoid circular imports at module level
    from .workfile_template_builder import (
        trigger_on_app_launch,
        trigger_on_new_file,
    )
    window_manager = getattr(bpy.context, "window_manager", None)
    scene = getattr(bpy.context, "scene", None)
    if not window_manager or not scene:
        return 0.1

    global _is_opening_workfile_template
    try:
        _is_opening_workfile_template = True
        if on_app_launched:
            trigger_on_app_launch()
        else:
            trigger_on_new_file()

    except Exception:
        log.warning(
            "Failed to create first workfile from template on new file.",
            exc_info=True,
        )

    finally:
        _is_opening_workfile_template = False

    return None


def _deferred_build_workfile_from_template(on_app_launched: bool = False) -> None:
    """Schedule deferred workfile template creation once.

    Args:
        on_app_launched (bool): Whether this is being called on application
            launch or on new file creation.
    """
    timer = _build_template_timers.get(on_app_launched)
    if timer is not None and bpy.app.timers.is_registered(timer):
        return

    timer = partial(
        _build_from_template_timer, on_app_launched=on_app_launched
    )
    _build_template_timers[on_app_launched] = timer
    bpy.app.timers.register(timer, first_interval=0.1)


def on_open():
    project = os.environ.get("AYON_PROJECT_NAME")
    settings = get_blender_settings(project)

    set_resolution_startup = settings.get("set_resolution_startup")
    set_frames_startup = settings.get("set_frames_startup")

    task_entity = get_current_task_entity()

    if set_resolution_startup:
        set_resolution(task_entity)
    if set_frames_startup:
        set_frame_range(task_entity)

    if settings["imageio"]["workfile"]["apply_on_opening"]:
        set_colorspace_from_settings(blender_settings=settings)

    unit_scale_settings = settings.get("unit_scale_settings")
    unit_scale_enabled = unit_scale_settings.get("enabled")
    apply_on_opening = unit_scale_settings.get("apply_on_opening")
    if unit_scale_enabled and apply_on_opening:
        unit_scale = unit_scale_settings.get("base_file_unit_scale")
        prev_unit_scale = bpy.context.scene.unit_settings.scale_length

        if unit_scale != prev_unit_scale:
            bpy.context.scene.unit_settings.scale_length = unit_scale

            message_window(
                "Base file unit scale changed",
                "Base file unit scale changed to match the project settings.")


def on_before_save(event):
    """Handle the event before saving a Blender file.

    When saving to a new scene name, e.g. on incrementing the workfile then
    update the render paths to match the new scene name by replacing the old
    scene name with the new one in all render paths.
    """
    blend_path_before: str = bpy.data.filepath
    blend_path_after: str = event.get("filename")

    if not blend_path_before:
        # Saving from a new unsaved file, no need to check for changes.
        return

    blend_name_before: str = os.path.splitext(
        os.path.basename(blend_path_before))[0]
    blend_name_after: str = os.path.splitext(
        os.path.basename(blend_path_after))[0]
    if blend_name_before != blend_name_after:
        print(f"Detected scene name change from {blend_name_before} to "
              f"{blend_name_after}")
        # TODO: We may want to allow disabling this feature, especially after
        #  Blender 4.5+ supporting the `{blend_name}` in templates in render
        #  paths to avoid needing to hardcode the blender scene filename into
        #  those paths.
        # Update any render paths if they previously contained the scene name
        # Warning: if the scene name is `a` before and now `helloworld` then
        #  this may easily get out of hand by turning `asset` into
        #  `helloworldsset`, but since filenames tend to be longer and
        #  contain version numbers, this is not expected to happen often.
        search_replace_render_paths(blend_name_before, blend_name_after)


@bpy.app.handlers.persistent
def _on_save_pre(filename: str):
    emit_event("before.save", data={"filename": filename})


@bpy.app.handlers.persistent
def _on_save_post(*args):
    emit_event("save")


@bpy.app.handlers.persistent
def _on_load_post(*args):
    # Detect new file or opening an existing file
    if bpy.data.filepath:
        # Likely this was an open operation since it has a filepath
        emit_event("open")
    else:
        if not _is_opening_workfile_template:
            emit_event("new")

    ops.OpenFileCacher.post_load()


def _register_callbacks():
    """Register callbacks for certain events."""
    def _remove_handler(handlers: List, callback: Callable):
        """Remove the callback from the given handler list."""

        try:
            handlers.remove(callback)
        except ValueError:
            pass

    # TODO (jasper): implement on_init callback?

    # Be sure to remove existig ones first.
    _remove_handler(bpy.app.handlers.save_pre, _on_save_pre)
    _remove_handler(bpy.app.handlers.save_post, _on_save_post)
    _remove_handler(bpy.app.handlers.load_post, _on_load_post)

    bpy.app.handlers.save_pre.append(_on_save_pre)
    bpy.app.handlers.save_post.append(_on_save_post)
    bpy.app.handlers.load_post.append(_on_load_post)

    log.info("Installed event handler _on_save_pre...")
    log.info("Installed event handler _on_save_post...")
    log.info("Installed event handler _on_load_post...")


def _discover_gui() -> Optional[Callable]:
    """Return the most desirable of the currently registered GUIs"""

    # Prefer last registered
    guis = reversed(pyblish.api.registered_guis())

    for gui in guis:
        try:
            gui = __import__(gui).show
        except (ImportError, AttributeError):
            continue
        else:
            return gui

    return None


def get_ayon_property(node) -> Dict:
    property = node.get(AYON_PROPERTY)
    if not property:
        # Backwards compatibility: Update legacy
        # avalon property if found on the node
        property = node.get(AVALON_PROPERTY)
        if property:
            log.debug(
                f"Replacing {node.name}'s Avalon "
                f"property to {node.name}'s Ayon property"
            )
            node[AYON_PROPERTY] = property
            del node[AVALON_PROPERTY]
    return property.to_dict() if property else {}


def convert_avalon_instances():
    avalon_instances = bpy.data.collections.get(AVALON_INSTANCES)
    if not avalon_instances:
        return
    ayon_instances = bpy.data.collections.get(AYON_INSTANCES)
    if not ayon_instances:
        avalon_instances.name = AYON_INSTANCES
        return

    # Move the legacy instances into the AYON instances collection
    for instance_obj in avalon_instances.objects:
        if instance_obj.name not in ayon_instances.objects:
            ayon_instances.objects.link(instance_obj)
    for instance_collection in avalon_instances.children:
        if instance_collection.name not in ayon_instances.children:
            ayon_instances.children.link(instance_collection)

    # remove deprecated avalon references
    bpy.data.collections.remove(avalon_instances)


def add_to_ayon_container(
    container: Union[bpy.types.Collection, bpy.types.Object]
):
    """Add the container (object or collection) to the AYON container."""
    ayon_container = get_ayon_container()
    if isinstance(container, bpy.types.Collection):
        ayon_container.children.link(container)
    elif isinstance(container, bpy.types.Object):
        ayon_container.objects.link(container)


def get_ayon_container() -> bpy.types.Collection:
    """Get Ayon Container

    Returns:
         bpy.types.Collection: Ayon containers collection
    """
    ayon_container = bpy.data.collections.get(AYON_CONTAINERS)
    if ayon_container:
        return ayon_container

    # Backwards compatibility, check for legacy Avalon container
    avalon_container = bpy.data.collections.get(AVALON_CONTAINERS)
    if avalon_container:
        # Convert legacy Avalon container to Ayon container
        log.debug(
            "Converting legacy Avalon container to AYON container."
        )
        # Rename the collection
        avalon_container.name = AYON_CONTAINERS
        return avalon_container

    # Create a new AYON container if it does not exist
    return ensure_ayon_container()


def ensure_ayon_container() -> bpy.types.Collection:
    """Ensure AYON_CONTAINERS exists and is ready for use."""
    ayon_container = bpy.data.collections.get(AYON_CONTAINERS)
    if ayon_container:
        return ayon_container

    # Create and configure container
    ayon_container = bpy.data.collections.new(name=AYON_CONTAINERS)
    bpy.context.scene.collection.children.link(ayon_container)
    ayon_container.color_tag = "COLOR_02"
    ayon_container.use_fake_user = True
    return ayon_container


def metadata_update(node: bpy.types.bpy_struct_meta_idprop, data: Dict):
    """Imprint the node with metadata.

    Existing metadata will be updated.
    """

    if not node.get(AYON_PROPERTY):
        node[AYON_PROPERTY] = dict()
    for key, value in data.items():
        if value is None:
            continue
        node[AYON_PROPERTY][key] = value


def get_container_name(name: str,
                       namespace: str,
                       context: Dict,
                       suffix: str):
    """Function to get container name

    Args:
        name: Name of resulting assembly
        namespace: Namespace under which to host container
        context: Asset information
        suffix: Suffix of container

    Returns:
        The name of the container assembly
    """
    node_name = f"{context['folder']['name']}_{name}"
    if namespace:
        node_name = f"{namespace}:{node_name}"
    if suffix:
        node_name = f"{node_name}_{suffix}"

    return node_name



def containerise(name: str,
                 namespace: str,
                 nodes: List,
                 context: Dict,
                 loader: Optional[str] = None,
                 suffix: Optional[str] = "CON") -> bpy.types.Collection:
    """Bundle `nodes` into an assembly and imprint it with metadata

    Containerisation enables a tracking of version, author and origin
    for loaded assets.

    Arguments:
        name: Name of resulting assembly
        namespace: Namespace under which to host container
        nodes: Long names of nodes to containerise
        context: Asset information
        loader: Name of loader used to produce this container.
        suffix: Suffix of container, defaults to `_CON`.

    Returns:
        The container assembly

    """

    node_name = get_container_name(name, namespace, context, suffix)
    container = bpy.data.collections.new(name=node_name)
    # Link the children nodes
    for obj in nodes:
        if isinstance(obj, bpy.types.Object):
            container.objects.link(obj)
        elif isinstance(obj, bpy.types.Collection):
            container.children.link(obj)
        else:
            raise TypeError(f"Unsupported type {type(obj)} in nodes list.")

    data = {
        "schema": "ayon:container-3.0",
        "id": AYON_CONTAINER_ID,
        "name": name,
        "namespace": namespace or '',
        "loader": str(loader),
        "representation": context["representation"]["id"],
        "project_name": context["project"]["name"],
    }

    metadata_update(container, data)
    add_to_ayon_container(container)

    return container


def containerise_existing(
        container: bpy.types.Collection,
        name: str,
        namespace: str,
        context: Dict,
        loader: Optional[str] = None,
        suffix: Optional[str] = "CON") -> bpy.types.Collection:
    """Imprint or update container with metadata.

    Arguments:
        name: Name of resulting assembly
        namespace: Namespace under which to host container
        context: Asset information
        loader: Name of loader used to produce this container.
        suffix: Suffix of container, defaults to `_CON`.

    Returns:
        The container assembly
    """

    node_name = container.name
    if suffix:
        node_name = f"{node_name}_{suffix}"
    container.name = node_name
    data = {
        "schema": "ayon:container-3.0",
        "id": AYON_CONTAINER_ID,
        "name": name,
        "namespace": namespace or '',
        "loader": str(loader),
        "representation": context["representation"]["id"],
        "project_name": context["project"]["name"],
    }

    metadata_update(container, data)
    add_to_ayon_container(container)

    return container


def parse_container(container: bpy.types.Collection,
                    validate: bool = True) -> Optional[Dict]:
    """Return the container node's full container data.

    Args:
        container: A container node name.
        validate: Check that the container data contain all required
            keys.

    Returns:
        Optional[Dict]: The container data for this container node, or
            None if validation is enabled and required keys are missing.

    """

    data = lib.read(container)

    # Append transient data
    data["objectName"] = container.name
    data["node"] = container  # store parsed object for easy access in loader

    if validate:
        missing = [key for key in CONTAINER_REQUIRED_KEYS if key not in data]
        if missing:
            log.warning(
                "Container '%s' is missing required keys %s, skipping.",
                container.name, ", ".join(missing)
            )
            return None

    return data


def ls() -> Iterator:
    """List containers from active Blender scene.

    This is the host-equivalent of api.ls(), but instead of listing assets on
    disk, it lists assets already loaded in Blender; once loaded they are
    called containers.
    """
    container_ids = {
        AYON_CONTAINER_ID,
        # Backwards compatibility
        AVALON_CONTAINER_ID
    }

    for _attr, datablocks in lib.iter_bpy_prop_collection_idprop():
        for datablock in datablocks:
            ayon_prop = get_ayon_property(datablock)
            if ayon_prop.get("id") in container_ids:
                container = parse_container(datablock)
                if container:
                    yield container

    # Compositor nodes are not in `bpy.data`.
    node_tree = lib.get_scene_node_tree()
    if node_tree:
        for node in node_tree.nodes:
            ayon_prop = node.get(AYON_PROPERTY)
            if not ayon_prop:
                avalon_prop = node.get(AVALON_PROPERTY)
                if not avalon_prop:
                    continue
                else:
                    node[AYON_PROPERTY] = avalon_prop
                    ayon_prop = avalon_prop
                    del node[AVALON_PROPERTY]

            if ayon_prop.get("id") not in container_ids:
                continue

            container = parse_container(node)
            if container:
                yield container

    # Shader nodes are not available in a way that `lib.lsattr` can find.
    for material in bpy.data.materials:
        material_node_tree = material.node_tree
        if not material_node_tree:
            continue

        for shader_node in material_node_tree.nodes:
            ayon_shader_node = get_ayon_property(shader_node)
            if not ayon_shader_node:
                continue

            if ayon_shader_node.get("id") not in container_ids:
                continue

            container = parse_container(shader_node)
            if container:
                yield container


def publish():
    """Shorthand to publish from within host."""

    return pyblish.util.publish()
