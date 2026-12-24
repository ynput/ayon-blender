"""Shared setup of the load API scripts that run inside Blender.

The scripts run headless with the ayon-core client of the load API branch:

    blender --background --factory-startup --python <script> --
        --ayon-core <ayon-core>/client
        --site-packages <ayon-core>/.venv/Lib/site-packages
        [--site-packages <AYON dependency package>/dependencies]
        --project <project name>

Needs AYON_SERVER_URL, AYON_API_KEY, AYON_BUNDLE_NAME, AYON_FOLDER_PATH
and AYON_TASK_NAME in the environment.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import os
import subprocess
import sys
import time

import bpy

REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..")
)


def parse_args(description: str, add_arguments=None) -> argparse.Namespace:
    """Arguments after '--' of the Blender command line."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--ayon-core", required=True)
    parser.add_argument("--site-packages", action="append", default=[])
    parser.add_argument("--project", required=True)
    parser.add_argument("--legacy-ref", default="origin/develop")
    if add_arguments is not None:
        add_arguments(parser)
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return parser.parse_args(argv)


def install(args: argparse.Namespace):
    """Install the Blender host of this checkout.

    Returns:
        BlenderHost: Installed host.

    """
    sys.path.insert(0, os.path.join(REPO_ROOT, "client"))
    sys.path.insert(
        0, os.path.join(args.ayon_core, "ayon_core", "vendor", "python")
    )
    sys.path.insert(0, args.ayon_core)
    # Blender's own packages, e.g. its PySide6, come first
    sys.path.extend(args.site_packages)
    os.environ["AYON_PROJECT_NAME"] = args.project
    # Set by the launcher, the AYON menu of a Blender window needs it
    os.environ.setdefault("AYON_MENU_LABEL", "AYON")

    from ayon_core.pipeline import install_host
    from ayon_blender.api import BlenderHost

    host = BlenderHost()
    install_host(host)
    return host


def window_context():
    """Context of the first window, as operators run from the UI have.

    Timers run without window, headless Blender has no window.
    """
    windows = bpy.context.window_manager.windows
    if bpy.context.window is not None or not windows:
        return contextlib.nullcontext()
    window = windows[0]
    return bpy.context.temp_override(window=window, screen=window.screen)


def reset_scene():
    bpy.ops.wm.read_homefile(use_empty=True)


def find_contexts(project_name: str, folder_path: str, product_name: str,
                  representation_name: str, with_files: bool = True) -> list:
    """Contexts of a representation of all versions, oldest first.

    Hero versions are skipped, so are representations without file unless
        'with_files' is False.

    Returns:
        list[RepresentationContext]: Contexts by version.

    """
    import ayon_api
    from ayon_core.pipeline.load import (
        RepresentationContext,
        get_representation_contexts,
        get_representation_path_from_context,
    )

    folder = ayon_api.get_folder_by_path(project_name, folder_path)
    product = ayon_api.get_product_by_name(
        project_name, product_name, folder["id"]
    )
    versions = {
        version["id"]: version
        for version in ayon_api.get_versions(
            project_name, product_ids=[product["id"]]
        )
        if version["version"] > 0
    }
    repres = list(ayon_api.get_representations(
        project_name,
        version_ids=set(versions),
        representation_names={representation_name},
    ))
    contexts = []
    for context in get_representation_contexts(
        project_name, repres
    ).values():
        if not with_files or os.path.exists(
            get_representation_path_from_context(context)
        ):
            contexts.append(RepresentationContext.from_legacy_dict(context))
    contexts.sort(key=lambda context: context.version_entity["version"])
    return contexts


def copy_context(
    context,
    folder_name: str | None = None,
    product_name: str | None = None,
    product_base_type: str | None = None,
):
    """Copy of a context as another folder or product.

    The representation and its file stay the same.

    Returns:
        RepresentationContext: Changed copy.

    """
    from ayon_core.pipeline.load import RepresentationContext

    data = context.to_legacy_dict()
    if folder_name:
        data["folder"] = dict(
            data["folder"],
            name=folder_name,
            path=data["folder"]["path"].rsplit("/", 1)[0] + "/" + folder_name,
        )
    if product_name:
        data["product"] = dict(data["product"], name=product_name)
    if product_base_type:
        data["product"] = dict(
            data["product"],
            productType=product_base_type,
            productBaseType=product_base_type,
        )
    return RepresentationContext.from_legacy_dict(data)


def import_legacy_plugin(ref: str, path: str, directory: str):
    """Import a load plugin module of a git ref, e.g. develop's loader.

    Args:
        ref (str): Git ref, e.g. 'origin/develop'.
        path (str): Path of the module in the repository.
        directory (str): Directory to write the module to.

    Returns:
        module: Imported module.

    """
    content = subprocess.check_output(
        ["git", "-C", REPO_ROOT, "show", f"{ref}:{path}"]
    )
    name = "legacy_" + os.path.splitext(os.path.basename(path))[0]
    filepath = os.path.join(directory, name + ".py")
    with open(filepath, "wb") as stream:
        stream.write(content)
    spec = importlib.util.spec_from_file_location(name, filepath)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_main_thread_items():
    """Run the calls legacy loaders queued for the main thread.

    Legacy 'BlenderLoader' queues load, update and remove for a timer of the
        Qt tools, which does not run headless.
    """
    from ayon_blender.api.ops import GlobalClass

    while GlobalClass.main_thread_callbacks:
        item = GlobalClass.main_thread_callbacks.popleft()
        item.execute()
        if item.exception is not item.not_set:
            raise item.exception[1].with_traceback(item.exception[2])


class Timings:
    def __init__(self):
        self.rows = []

    def measure(self, label, func):
        start = time.perf_counter()
        result = func()
        seconds = time.perf_counter() - start
        self.rows.append((label, seconds))
        print(f"{label}: {seconds:.3f}s", flush=True)
        return result
