"""Benchmark the load API against the legacy loaders in Blender.

Loads, lists, updates and removes N containers per loader with:
- legacy: the loader of a git ref (default 'origin/develop'), called the
    way the loader tool calls it, then the queued main thread calls run.
- new: the load plugin of this checkout through 'LoadContext'.

Both load the same published files of the project: Alembic pointcache
    (CacheModelLoader), blend camera (BlendLoader, BlendLinkLoader) and a
    generated rig (BlendLoader, animation instance per rig). Each container
    gets its own folder name, all containers of a loader use the same file,
    updates go to the file of the next version. Updates and removes call
    the loaders only, server queries of the scene inventory are not part of
    the numbers.

Runs headless, see 'load_api_session.py' for the arguments:

    blender --background --factory-startup
        --python tests/client/ayon_blender/benchmark_load_api.py -- ...
        --count 100
"""
from __future__ import annotations

import os
import sys
import tempfile

import bpy

sys.path.insert(0, os.path.dirname(__file__))
import load_api_session as session  # noqa: E402

FOLDER = "/apps/blender"


def count_containers(host):
    return len(list(host.get_containers()))


def make_rig_file(directory):
    armature = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", armature)
    mesh = bpy.data.meshes.new("body")
    body = bpy.data.objects.new("body", mesh)
    body.parent = rig
    path = os.path.join(directory, "rig.blend")
    bpy.data.libraries.write(path, {rig, body}, fake_user=True)
    return path


def main():
    args = session.parse_args(
        __doc__,
        lambda parser: (
            parser.add_argument("--count", type=int, default=100),
            parser.add_argument("--rig-count", type=int, default=20),
        ),
    )
    host = session.install(args)

    from ayon_core.pipeline import get_current_project_name
    from ayon_core.pipeline.load import (
        LoadContext,
        LoadItem,
        load_with_repre_context,
    )
    from ayon_core.settings import get_project_settings

    temp_dir = tempfile.mkdtemp(prefix="ayon_blender_load_bench_")
    settings = get_project_settings(get_current_project_name())

    def contexts(product_name, repre_name):
        return session.find_contexts(
            args.project, FOLDER, product_name, repre_name
        )

    pointcache = contexts("pointcacheMain", "abc")
    camera = contexts("cameraMain", "blend")
    model = contexts("modelMain", "blend")[-1]
    rig_path = make_rig_file(temp_dir)
    session.reset_scene()

    # (label, legacy module, plugin identifier, load contexts, update
    #   contexts, path override, count)
    cases = [
        ("CacheModelLoader abc", "load_cache.py", "CacheModelLoader",
         pointcache[0], pointcache[1], None, args.count),
        ("BlendLoader blend", "load_blend.py", "BlendLoader",
         camera[0], camera[1], None, args.count),
        ("BlendLinkLoader blend", "load_blend_link.py", "BlendLinkLoader",
         camera[0], camera[1], None, args.count),
        ("BlendLoader rig", "load_blend.py", "BlendLoader",
         session.copy_context(model, product_base_type="rig",
                              product_name="rigMain"),
         None, rig_path, args.rig_count),
    ]

    timings = session.Timings()
    summary = []
    for (label, module_name, identifier, load_context_base,
            update_context_base, path, count) in cases:
        load_contexts = [
            session.copy_context(load_context_base, folder_name=f"asset{i}")
            for i in range(count)
        ]
        update_contexts = []
        if update_context_base is not None:
            update_contexts = [
                session.copy_context(
                    update_context_base, folder_name=f"asset{i}"
                )
                for i in range(count)
            ]

        module = session.import_legacy_plugin(
            args.legacy_ref,
            f"client/ayon_blender/plugins/load/{module_name}",
            temp_dir,
        )
        legacy_cls = getattr(module, identifier)
        legacy_cls.apply_settings(settings)
        if path:
            legacy_cls.filepath_from_context = classmethod(
                lambda cls, context, path=path: path
            )

        def legacy_load(contexts):
            for context in contexts:
                load_with_repre_context(legacy_cls, context.to_legacy_dict())
            session.run_main_thread_items()

        def new_context():
            load_context = LoadContext(host)
            load_context.get_plugins()
            if path:
                load_context.get_plugin(identifier).filepath_from_context = (
                    lambda context: path
                )
            return load_context

        # Warm up importers and caches of both sides
        legacy_load(load_contexts[:1])
        session.reset_scene()
        new_context().load_representations(
            identifier, [LoadItem(load_contexts[0])]
        )
        session.reset_scene()

        row = {"label": f"{label} x{count}"}
        print(f"\n=== {row['label']}", flush=True)

        def measure(key, func):
            result = timings.measure(f"{key} {count}", func)
            row[key] = timings.rows[-1][1]
            return result

        # Legacy
        measure("legacy load", lambda: legacy_load(load_contexts))
        assert count_containers(host) == count
        records = measure("legacy list", lambda: list(host.get_containers()))
        if update_contexts:
            def legacy_update():
                for record, context in zip(records, update_contexts):
                    legacy_cls().update(record, context.to_legacy_dict())
                session.run_main_thread_items()

            measure("legacy update", legacy_update)
            records = list(host.get_containers())

        def legacy_remove():
            for record in records:
                legacy_cls().remove(record)
            session.run_main_thread_items()

        measure("legacy remove", legacy_remove)
        assert count_containers(host) == 0
        session.reset_scene()

        # New
        load_context = new_context()
        result = measure(
            "new load",
            lambda: load_context.load_representations(
                identifier, [LoadItem(context) for context in load_contexts]
            ),
        )
        assert result.success, result.errors[0].traceback
        assert count_containers(host) == count
        # Part of each new operation, see 'BlenderLoadPlugin.operation_scope'
        measure(
            "undo push",
            lambda: bpy.ops.ed.undo_push(message="AYON load benchmark"),
        )

        def collect():
            load_context.reset_containers()
            return list(load_context.get_containers().values())

        containers = measure("new list", collect)
        assert len(containers) == count
        if update_contexts:
            result = measure(
                "new update",
                lambda: load_context.change_representations(
                    list(zip(containers, update_contexts))
                ),
            )
            assert result.success, result.errors[0].traceback
            containers = collect()
        result = measure(
            "new remove", lambda: load_context.remove_containers(containers)
        )
        assert result.success, result.errors[0].traceback
        assert count_containers(host) == 0
        session.reset_scene()
        summary.append(row)

    print(f"\nBlender {bpy.app.version_string}, legacy {args.legacy_ref}")
    print(f"{'case':28} {'step':7} {'legacy':>9} {'new':>9} {'ratio':>7}")
    for row in summary:
        for step in ("load", "list", "update", "remove"):
            legacy = row.get(f"legacy {step}")
            new = row.get(f"new {step}")
            if legacy is None or new is None:
                continue
            print(
                f"{row['label']:28} {step:7} {legacy:8.3f}s {new:8.3f}s"
                f" {legacy / new:6.1f}x"
            )
        print(f"{row['label']:28} one undo push {row['undo push']:.3f}s")


main()
