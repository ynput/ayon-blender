"""Check the data load plugins store on loaded content.

Runs inside Blender with an ayon-core client, the audio check only without
'--background':

    blender --background --factory-startup --python <this script> --
        --ayon-core <ayon-core>/client
        --site-packages <ayon-core>/.venv/Lib/site-packages
        [--site-packages <AYON dependency package>/dependencies]
        --project <project name>

Needs AYON_SERVER_URL, AYON_API_KEY, AYON_BUNDLE_NAME, AYON_FOLDER_PATH
and AYON_TASK_NAME in the environment, and publishes of the products in
'CASES' with files on disk.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import traceback

import bpy

REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..")
)
PLUGINS_DIR = os.path.join(REPO_ROOT, "client", "ayon_blender", "plugins")

# Loader, folder path, product name, representation name
CASES = [
    ("CacheModelLoader", "/apps/blender", "pointcacheMain", "abc"),
    ("AbcCameraLoader", "/apps/blender", "cameraMain", "abc"),
    ("FbxCameraLoader", "/apps/blender", "cameraMain", "fbx"),
    ("FbxModelLoader", "/film/sh020", "modelInnodeQA", "fbx"),
    ("BlendLoader", "/apps/blender", "cameraMain", "blend"),
    ("BlendSceneLoader", "/apps/blender", "blendSceneMain", "blend"),
]
DROPPED_KEYS = {"objectName", "libpath", "lib_container", "container_name"}
# Loaders that skip an update to the version that is loaded
SKIP_LOADED_VERSION = {
    "CacheModelLoader", "AbcCameraLoader", "FbxCameraLoader", "FbxModelLoader",
    "AudioLoader",
}
# Loaders of content that reads the loaded file
READS_FILE = {"CacheModelLoader", "AbcCameraLoader", "AudioLoader"}
# Static Alembic content only reads its file with a cache reader
LOAD_OPTIONS = {"CacheModelLoader": {"always_add_cache_reader": True}}


class CheckFailed(Exception):
    pass


class Skipped(Exception):
    pass


def expect(condition, message):
    if not condition:
        raise CheckFailed(message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ayon-core", required=True)
    parser.add_argument("--site-packages", action="append", default=[])
    parser.add_argument("--project", required=True)
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return parser.parse_args(argv)


def install(args: argparse.Namespace):
    sys.path.insert(0, os.path.join(REPO_ROOT, "client"))
    sys.path.insert(
        0, os.path.join(args.ayon_core, "ayon_core", "vendor", "python")
    )
    sys.path.insert(0, args.ayon_core)
    sys.path.extend(args.site_packages)
    os.environ["AYON_PROJECT_NAME"] = args.project
    # Set by the launcher, the AYON menu of a Blender window needs it
    os.environ.setdefault("AYON_MENU_LABEL", "AYON")

    from ayon_core.pipeline import install_host
    from ayon_blender.api import BlenderHost

    host = BlenderHost()
    install_host(host)
    return host


def run_main_thread_items():
    """Run the calls 'BlenderLoader' queued for the Qt timer.

    The timer does not run headless.
    """
    from ayon_blender.api.ops import GlobalClass

    while GlobalClass.main_thread_callbacks:
        item = GlobalClass.main_thread_callbacks.popleft()
        item.execute()
        if item.exception is not item.not_set:
            raise item.exception[1].with_traceback(item.exception[2])


def find_contexts(project_name, folder_path, product_name, repre_name,
                  with_files=True):
    """Contexts of a representation of all versions, oldest first.

    Representations without file are skipped unless 'with_files' is False.
    """
    import ayon_api
    from ayon_core.pipeline.load import (
        get_representation_contexts,
        get_representation_path_from_context,
    )

    folder = ayon_api.get_folder_by_path(project_name, folder_path)
    product = ayon_api.get_product_by_name(
        project_name, product_name, folder["id"]
    )
    version_ids = {
        version["id"]
        for version in ayon_api.get_versions(
            project_name, product_ids=[product["id"]]
        )
        if version["version"] > 0
    }
    repres = list(ayon_api.get_representations(
        project_name,
        version_ids=version_ids,
        representation_names={repre_name},
    ))
    contexts = [
        context
        for context in get_representation_contexts(
            project_name, repres
        ).values()
        if not with_files
        or os.path.exists(get_representation_path_from_context(context))
    ]
    contexts.sort(key=lambda context: context["version"]["version"])
    return contexts


def get_loader(name):
    from ayon_core.pipeline.load import discover_loader_plugins

    for loader in discover_loader_plugins():
        if loader.__name__ == name:
            return loader
    raise CheckFailed(f"Load plugin {name} not found")


WINDOW_CONTEXT = contextlib.ExitStack()


def reset_scene():
    """Empty the scene.

    In a Blender window operators get the window context back, which
        reading the home file clears.
    """
    WINDOW_CONTEXT.close()
    bpy.ops.wm.read_homefile(use_empty=True)
    windows = bpy.context.window_manager.windows
    if bpy.context.window is None and windows:
        WINDOW_CONTEXT.enter_context(bpy.context.temp_override(
            window=windows[0], screen=windows[0].screen
        ))


def single_container(host):
    containers = list(host.get_containers())
    expect(len(containers) == 1, f"Listed {len(containers)} containers")
    return containers[0]


def check_stored_data(container):
    from ayon_blender.api.pipeline import AYON_PROPERTY

    node = container["node"]
    stored = node[AYON_PROPERTY].to_dict()
    expect(
        not DROPPED_KEYS & set(stored),
        f"Stored {sorted(DROPPED_KEYS & set(stored))}"
    )
    expect(
        container["objectName"] == node.name,
        f"Listed objectName {container['objectName']!r}, node {node.name!r}"
    )
    tagged = [
        obj.name for obj in bpy.data.objects
        if obj is not node
        and DROPPED_KEYS & set(obj.get(AYON_PROPERTY, {}).keys())
    ]
    expect(not tagged, f"Objects with dropped keys: {tagged}")


def session_uids():
    return {
        datablock.session_uid
        for datablocks in (bpy.data.objects, bpy.data.meshes,
                           bpy.data.cameras, bpy.data.cache_files,
                           bpy.data.sounds)
        for datablock in datablocks
    }


def read_datablocks():
    """Cache files and sounds the scene reads."""
    datablocks = set()
    for obj in bpy.data.objects:
        for cache_user in (*obj.modifiers, *obj.constraints):
            if getattr(cache_user, "cache_file", None):
                datablocks.add(cache_user.cache_file)
    for scene in bpy.data.scenes:
        if scene.sequence_editor:
            datablocks.update(
                strip.sound for strip in scene.sequence_editor.strips_all
                if strip.type == "SOUND"
            )
    return datablocks


def normalize(path):
    return os.path.normcase(os.path.normpath(bpy.path.abspath(path)))


def check_loader(host, project_name, temp_dir, loader_name, folder_path,
                 product_name, repre_name):
    contexts = find_contexts(
        project_name, folder_path, product_name, repre_name
    )
    expect(len(contexts) >= 2, f"Found {len(contexts)} versions with files")
    check_cycle(host, get_loader(loader_name), *contexts[-2:], temp_dir)


def check_audio(host, project_name, temp_dir):
    """Check the audio loader with generated wav files.

    The published wav files are not on disk.
    """
    import wave
    from unittest import mock

    from ayon_core.pipeline.load import LoaderPlugin, utils

    if bpy.app.background:
        raise Skipped("needs a window, run Blender without --background")
    contexts = find_contexts(
        project_name, "/prtest/sq01/Video_1sq01sh010", "audioMain", "wav",
        with_files=False,
    )[-2:]
    paths = {}
    for index, context in enumerate(contexts):
        path = os.path.join(temp_dir, f"audio_{index}.wav")
        with wave.open(path, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(48000)
            stream.writeframes(bytes(2 * 48000))
        paths[context["representation"]["id"]] = path

    def get_path(context):
        return paths[context["representation"]["id"]]

    # Core discovers the plugin classes again to update
    with mock.patch.object(
        LoaderPlugin, "filepath_from_context",
        classmethod(lambda cls, context: get_path(context)),
    ), mock.patch.object(
        utils, "get_representation_path_from_context", get_path
    ):
        check_cycle(host, get_loader("AudioLoader"), *contexts, temp_dir)


def check_cycle(host, loader, first, second, temp_dir):
    """Load first, update to second, to second again, back to first, remove.

    Content that reads its file is also loaded from a copy of second and
        updated to second.
    """
    from unittest import mock

    from ayon_core.pipeline.load import (
        LoaderPlugin,
        load_container,
        remove_container,
        update_container,
        utils,
    )
    from ayon_blender.api.pipeline import AYON_PROPERTY

    reset_scene()
    load_container(
        loader,
        first["representation"],
        options=LOAD_OPTIONS.get(loader.__name__),
    )
    run_main_thread_items()
    container = single_container(host)
    check_stored_data(container)

    update_container(container, second["version"]["version"])
    run_main_thread_items()
    container = single_container(host)
    expect(
        container["representation"] == second["representation"]["id"],
        "Update to the second version kept the first"
    )
    check_stored_data(container)

    if loader.__name__ in SKIP_LOADED_VERSION:
        before = session_uids()
        update_container(container, second["version"]["version"])
        run_main_thread_items()
        container = single_container(host)
        expect(
            session_uids() == before, "Update to the same version reloaded"
        )

    if loader.__name__ in READS_FILE:
        # As if loaded with another project root
        published = utils.get_representation_path_from_context(second)
        moved_dir = os.path.join(temp_dir, "moved", loader.__name__)
        os.makedirs(moved_dir)
        moved = shutil.copy(published, moved_dir)
        remove_container(container)
        run_main_thread_items()
        with mock.patch.object(
            LoaderPlugin, "filepath_from_context",
            classmethod(lambda cls, context: moved),
        ):
            load_container(
                loader,
                second["representation"],
                options=LOAD_OPTIONS.get(loader.__name__),
            )
            run_main_thread_items()
        container = single_container(host)
        read = {normalize(datablock.filepath)
                for datablock in read_datablocks()}
        expect(read == {normalize(moved)}, f"Loaded the copy, reads {read}")

        update_container(container, second["version"]["version"])
        run_main_thread_items()
        container = single_container(host)
        read = {normalize(datablock.filepath)
                for datablock in read_datablocks()}
        expect(
            read == {normalize(published)},
            f"Update of the copy to the same version reads {read}"
        )

    # A container stored before the keys were dropped
    node = container["node"]
    node[AYON_PROPERTY]["libpath"] = "C:/old/path/file.ext"
    node[AYON_PROPERTY]["objectName"] = "old_name"
    update_container(container, first["version"]["version"])
    run_main_thread_items()
    container = single_container(host)
    expect(
        container["representation"] == first["representation"]["id"],
        "Update of an old container kept its version"
    )
    expect(
        container["objectName"] == container["node"].name,
        "Old container listed with its stored objectName"
    )

    remove_container(container)
    run_main_thread_items()
    expect(not list(host.get_containers()), "Remove left the container")


def check_layout_extractor(host, project_name, temp_dir):
    """Extract a layout of two loaded assets to JSON."""
    import pyblish.api
    from ayon_core.pipeline.load import load_container

    reset_scene()
    layout = bpy.data.objects.new("layoutMain", None)
    bpy.context.scene.collection.objects.link(layout)
    for loader_name, folder_path, product_name, repre_name in (
        CASES[0], CASES[4]
    ):
        context = find_contexts(
            project_name, folder_path, product_name, repre_name
        )[-1]
        load_container(get_loader(loader_name), context["representation"])
        run_main_thread_items()
    for container in host.get_containers():
        container["node"].parent = layout

    spec = importlib.util.spec_from_file_location(
        "extract_layout",
        os.path.join(PLUGINS_DIR, "publish", "extract_layout.py"),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    context = pyblish.api.Context()
    context.data["projectName"] = project_name
    instance = context.create_instance("layoutMain", family="layout")
    instance.data.update({
        "transientData": {"instance_node": layout},
        "folderEntity": {"name": "blender"},
        "productName": "layoutMain",
        "stagingDir": temp_dir,
    })
    module.ExtractLayout().process(instance)

    with open(os.path.join(temp_dir, "blender_layoutMain.json")) as stream:
        elements = json.load(stream)
    expect(len(elements) == 2, f"Extracted {len(elements)} elements")
    for element in elements:
        expect("file_path" not in element, "Extracted file_path")
        expect(
            element["instance_name"] in bpy.data.objects,
            f"Instance {element['instance_name']!r} is not in the scene"
        )
        expect(element.get("asset_name"), "Extracted no asset_name")


def main():
    args = parse_args()
    host = install(args)
    temp_dir = tempfile.mkdtemp(prefix="ayon_blender_container_data_")
    checks = [
        (
            case[0],
            lambda case=case: check_loader(
                host, args.project, temp_dir, *case
            ),
        )
        for case in CASES
    ]
    checks.append((
        "AudioLoader",
        lambda: check_audio(host, args.project, temp_dir),
    ))
    checks.append((
        "Layout extractor",
        lambda: check_layout_extractor(host, args.project, temp_dir),
    ))

    failed = skipped = 0
    for label, check in checks:
        try:
            check()
        except Skipped as exc:
            skipped += 1
            print(f"SKIP {label}: {exc}", flush=True)
        except CheckFailed as exc:
            failed += 1
            print(f"FAIL {label}: {exc}", flush=True)
        except Exception:
            failed += 1
            print(f"FAIL {label}:\n{traceback.format_exc()}", flush=True)
        else:
            print(f"PASS {label}", flush=True)
    WINDOW_CONTEXT.close()
    shutil.rmtree(temp_dir)
    print(
        f"{len(checks) - failed - skipped}/{len(checks)} passed,"
        f" {skipped} skipped",
        flush=True,
    )
    sys.exit(1 if failed else 0)


try:
    main()
except Exception:
    # Quit a Blender window too
    traceback.print_exc()
    sys.exit(1)
