
"""Blender Capture
Playblasting with independent viewport, camera and display options
"""
import contextlib
import bpy

from .constants import CAPTURE_OBJECT_TYPES
from .lib import maintained_time, get_blender_version
from .plugin import deselect_all, create_blender_context


def capture(
    camera=None,
    # deprecated legacy arguments
    width=None,
    # deprecated legacy arguments
    height=None,
    filename=None,
    start_frame=None,
    end_frame=None,
    step_frame=None,
    sound=None,
    isolate=None,
    maintain_aspect_ratio=None,
    overwrite=False,
    image_settings=None,
    display_options=None,
    # deprecated legacy arguments
    background_images=None,
    log=None,
    *,
    camera_options=None,
    resolution=None,
)-> str:
    """Playblast in an independent windows
    Arguments:
        camera (str, optional): Name of camera, defaults to "Camera"
        width (int, optional): Deprecated. Use `resolution` dictionary instead.
        height (int, optional): Deprecated. Use `resolution` dictionary instead.
        filename (str, optional): Name of output file path. Defaults to current
            render output path.
        start_frame (int, optional): Defaults to current start frame.
        end_frame (int, optional): Defaults to current end frame.
        step_frame (int, optional): Defaults to 1.
        sound (str, optional):  Specify the sound node to be used during
            playblast. When None (default) no sound will be used.
        isolate (list): List of nodes to isolate upon capturing
        maintain_aspect_ratio (bool, optional): Override whether to modify
            height to maintain aspect ratio.
        overwrite (bool, optional): Whether or not to overwrite if file
            already exists. If disabled and file exists and error will be
            raised.
        image_settings (dict, optional): Supplied image settings for render,
            using `ImageSettings`
        display_options (dict, optional): Supplied display options for render
            using `DisplayOptions`
        camera_options (dict, optional): Supplied camera options for render
            using `CameraOptions`
        background_images (list, optional): Deprecated. Use `camera_options` instead.
        log (logging.Logger, optional): Logger for capturing process.
        resolution (dict, optional): Supplied resolution settings for render,
            using `ResolutionSetting`
    """

    scene = bpy.context.scene
    camera = camera or "Camera"

    # Ensure camera exists.
    if camera not in scene.objects and camera != "AUTO":
        raise RuntimeError("Camera does not exist: {0}".format(camera))

    # Ensure resolution.
    resolution = resolution or {}
    # Translate legacy args into the new options if the caller passed them.
    if background_images is not None:
        camera_options = camera_options or {}
        camera_options["background_images"] = background_images
    legacy_dimensions_provided = bool(width and height)
    if width is not None:
        resolution["width"] = width
    if height is not None:
        resolution["height"] = height

    width = resolution.get("width", 0)
    if width == 0:
        width = scene.render.resolution_x
    height = resolution.get("height", 0)
    if height == 0:
        height = scene.render.resolution_y
    if maintain_aspect_ratio is None:
        maintain_aspect_ratio = resolution.get(
            "maintain_aspect_ratio", not legacy_dimensions_provided
        )
    if maintain_aspect_ratio:
        ratio = scene.render.resolution_x / scene.render.resolution_y
        height = round(width / ratio)

    # Get frame range.
    if start_frame is None:
        start_frame = scene.frame_start
    if end_frame is None:
        end_frame = scene.frame_end
    if step_frame is None:
        step_frame = 1
    frame_range = (start_frame, end_frame, step_frame)

    if filename is None:
        filename = scene.render.filepath

    render_options = {
        "filepath": "{}.".format(filename.rstrip(".")),
        "resolution_x": width,
        "resolution_y": height,
        "use_overwrite": overwrite,
    }

    image_settings = dict(image_settings or ImageSettings)
    if get_blender_version() >= (5, 0, 0):
        # Enforce `media_type` to match the file format
        is_video = image_settings.get("file_format") == "FFMPEG"
        image_settings["media_type"] = "VIDEO" if is_video else "IMAGE"

    with _independent_window() as window:

        applied_view(
            window,
            camera,
            isolate,
            display_options=display_options,
            camera_options=camera_options,
            log=log
        )

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                maintain_camera_settings(window, camera, camera_options=camera_options)
            )
            stack.enter_context(applied_frame_range(window, *frame_range))
            stack.enter_context(applied_render_options(window, render_options))
            stack.enter_context(applied_image_settings(window, image_settings))
            stack.enter_context(maintained_time())

            bpy.ops.render.opengl(
                animation=True,
                render_keyed_only=False,
                sequencer=False,
                write_still=False,
                view_context=True
            )

    return filename


ImageSettings = {
    "file_format": "FFMPEG",
    "color_mode": "RGB",
    "ffmpeg": {
        "format": "QUICKTIME",
        "use_autosplit": False,
        "codec": "H264",
        "constant_rate_factor": "MEDIUM",
        "gopsize": 18,
        "use_max_b_frames": False,
    },
}
LIGHT_TYPES = ("studio", "flat", "matcap")
SHADING_TYPES = ("solid", "wireframe", "material", "rendered")



def isolate_objects(window, objects):
    """Isolate selection"""
    deselect_all()

    # Only select objects that happen to be in the view layer to avoid
    # errors that object can't be selected because it is not in View Layer.
    view_layer_objects = window.view_layer.objects
    for obj in objects:
        if obj.name in view_layer_objects:
            obj.select_set(True)

    context = create_blender_context(selected=objects, window=window)

    with bpy.context.temp_override(**context):
        bpy.ops.view3d.view_axis(type="FRONT")
        bpy.ops.view3d.localview()

    deselect_all()


def _normalized_shading_options(shading_options):
    """Normalize shading options to ensure consistent keys and values.

    Before normalization:

        "shading": {
            "type": "material",
            "material": {
                "light": "studio",
                "studio": {
                    "studio_light": "Default"
                },
                "flat": {
                    "studio_light": "DEFAULT"
                },
                "matcap": {
                    "studio_light": "basic_bright.exr"
                }
            }
        }

    After normalization:

        "shading": {
            "type": "MATERIAL",
            "light": "STUDIO",
            "studio_light": "Default"
        }

    Args:
        shading_options (dict): The shading options to normalize.

    Returns:
        dict: The normalized shading options.
    """
    shading = dict(shading_options)

    shading_type = shading.get("type")
    if shading_type:
        shading_type = str(shading_type).upper()
        shading["type"] = shading_type

        type_options = shading.get(shading_type.lower())
        if isinstance(type_options, dict):
            light = type_options.get("light")
            if light:
                light = str(light).upper()
                shading["light"] = light
                light_options = type_options.get(light.lower())
                if isinstance(light_options, dict):
                    studio_light = light_options.get("studio_light")
                    if studio_light:
                        shading["studio_light"] = studio_light
            elif type_options.get("studio_light"):
                shading["studio_light"] = type_options["studio_light"]

    # Drop the nested per-type entries so the result matches "after"
    for key in SHADING_TYPES:
        shading.pop(key, None)

    resolved_type = str(shading.get("type") or "").upper()
    if resolved_type == "WIREFRAME":
        shading.pop("light", None)
        shading.pop("studio_light", None)
    elif (
        resolved_type == "SOLID"
        and str(shading.get("light") or "").upper() == "FLAT"
    ):
        shading.pop("studio_light", None)
    elif resolved_type in {"MATERIAL", "RENDERED"}:
        shading.pop("light", None)
        studio_light = shading.get("studio_light")
        if studio_light is not None and not str(studio_light).endswith(".exr"):
            shading.pop("studio_light", None)

    ordered = {}
    for key in ("type", "light", "studio_light"):
        if key in shading:
            ordered[key] = shading.pop(key)
    ordered.update(shading)
    return ordered


def restore_global_view(window):
    """Exit local view if active.

    Blender currently does not exit localview when closing windows.
    """

    types = {"MESH", "GPENCIL", "CAMERA"}
    objects = [obj for obj in window.scene.objects if obj.type in types]

    context = create_blender_context(selected=objects, window=window)

    with bpy.context.temp_override(**context):
        # Only toggle back if in local view
        if bpy.context.space_data.local_view:
            bpy.ops.view3d.localview()


def _apply_options(entity, options):
    for option, value in options.items():
        if isinstance(value, dict):
            _apply_options(getattr(entity, option), value)
        else:
            setattr(entity, option, value)


def applied_view(
        window,
        camera,
        isolate=None,
        display_options=None,
        camera_options=None,
        log=None
    ):
    """Apply view options to window."""
    area = window.screen.areas[0]
    area.ui_type = "VIEW_3D"
    space = area.spaces[0]
    space.shading.render_pass = "COMBINED"

    types = CAPTURE_OBJECT_TYPES | {"CAMERA"}
    objects = [obj for obj in window.scene.objects if obj.type in types]

    if camera == "AUTO":
        space.region_3d.view_perspective = "ORTHO"
        isolate_objects(window, isolate or objects)
    else:
        isolate_objects(window, isolate or objects)
        space.camera = window.scene.objects.get(camera)
        space.region_3d.view_perspective = "CAMERA"

    if isinstance(display_options, dict):
        display_options = dict(display_options)
        if isinstance(display_options.get("shading"), dict):
            display_options["shading"] = _normalized_shading_options(
                display_options["shading"]
            )
        _apply_options(space, display_options)
    # This would be removed after the transition
    # of the new capture preset
    else:
        space.shading.type = "SOLID"
        space.shading.color_type = "MATERIAL"
        space.show_gizmo = False
        space.overlay.show_overlays = False

    camera_options = camera_options or {}
    if camera_options.get("background_images"):
        if log:
            log.warning(
                "Overlay visibility must be enabled to display background images (image planes)."
            )
        space.overlay.show_overlays = True


@contextlib.contextmanager
def applied_frame_range(window, start, end, step):
    """Context manager for setting frame range."""
    # Store current frame range
    current_frame_start = window.scene.frame_start
    current_frame_end = window.scene.frame_end
    current_frame_step = window.scene.frame_step
    # Apply frame range
    window.scene.frame_start = start
    window.scene.frame_end = end
    window.scene.frame_step = step
    try:
        yield
    finally:
        # Restore frame range
        window.scene.frame_start = current_frame_start
        window.scene.frame_end = current_frame_end
        window.scene.frame_step = current_frame_step


@contextlib.contextmanager
def applied_render_options(window, options):
    """Context manager for setting render options."""
    render = window.scene.render

    # Store current settings
    original = {}
    for opt in options.copy():
        try:
            original[opt] = getattr(render, opt)
        except (ValueError, AttributeError):
            options.pop(opt)

    # Apply settings
    _apply_options(render, options)

    try:
        yield
    finally:
        # Restore previous settings
        _apply_options(render, original)


@contextlib.contextmanager
def applied_image_settings(window, options):
    """Context manager to override image settings."""

    options = (options or ImageSettings).copy()
    ffmpeg = options.pop("ffmpeg", {})
    render = window.scene.render

    # Enforce order to certain attributes, because the first value may
    # influence what can be set as the second value
    order = ["media_type", "file_format", "color_mode", "color_depth"]
    ordered_options = {
        key: options.pop(key) for key in order if key in options
    }
    ordered_options.update(options)
    options = ordered_options

    # Store current image settings
    original = {}
    for opt in options.copy():
        try:
            original[opt] = getattr(render.image_settings, opt)
        except (ValueError, AttributeError):
            options.pop(opt)

    # Store current ffmpeg settings
    original_ffmpeg = {}
    for opt in ffmpeg.copy():
        try:
            original_ffmpeg[opt] = getattr(render.ffmpeg, opt)
        except (ValueError, AttributeError):
            ffmpeg.pop(opt)

    # Apply image settings
    for opt, value in options.items():
        setattr(render.image_settings, opt, value)

    # Apply ffmpeg settings
    for opt, value in ffmpeg.items():
        setattr(render.ffmpeg, opt, value)

    try:
        yield
    finally:
        # Restore previous settings
        for opt, value in original.items():
            setattr(render.image_settings, opt, value)
        for opt, value in original_ffmpeg.items():
            setattr(render.ffmpeg, opt, value)


@contextlib.contextmanager
def maintain_camera_settings(window, camera, camera_options=None):
    """Context manager to override camera."""
    camera_options = camera_options or {}
    current_camera = window.scene.camera
    target_camera = window.scene.objects.get(camera)
    current_image_plane = None
    if target_camera:
        window.scene.camera = target_camera
        if hasattr(target_camera.data, "show_background_images"):
            current_image_plane = target_camera.data.show_background_images
            target_camera.data.show_background_images = camera_options.get(
                "background_images", current_image_plane
            )
    try:
        yield
    finally:
        window.scene.camera = current_camera
        if target_camera and current_image_plane is not None:
            target_camera.data.show_background_images = current_image_plane


@contextlib.contextmanager
def _independent_window():
    """Create capture-window context."""
    context = create_blender_context()
    current_windows = set(bpy.context.window_manager.windows)
    with bpy.context.temp_override(**context):
        bpy.ops.wm.window_new()
        window = list(
            set(bpy.context.window_manager.windows) - current_windows)[0]
        context["window"] = window
        try:
            yield window
        finally:
            restore_global_view(window)
            bpy.ops.wm.window_close()
