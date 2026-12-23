"""Check the Blender load plugins through the load API in Blender.

Each check loads, lists, updates and removes containers of
    published representations of the project and checks the scene. Runs
    headless, see 'load_api_session.py' for the arguments:

    blender --background --factory-startup
        --python tests/client/ayon_blender/check_load_plugins.py -- ...

Representations of '/apps/blender' and a few other folders of the 'test'
    project are used. Rig, action and layout products are not published
    there, so those are generated in a temporary folder and loaded with
    contexts of other products.

'AudioLoader' needs a window: run Blender without '--background', e.g.
    with '--no-window-focus' and '--only AudioLoader', the checks run once
    the window is ready and Blender quits.

Exits with code 1 when a check fails, headless.
"""
from __future__ import annotations

import collections
import contextlib
import os
import sys
import tempfile
import traceback
import json
import wave

import bpy

sys.path.insert(0, os.path.dirname(__file__))
import load_api_session as session  # noqa: E402

FOLDER = "/apps/blender"

# Datablocks that must be gone after removing all containers
CLEAN_ATTRS = ("objects", "collections", "libraries")
INFO_ATTRS = (
    "meshes", "materials", "cameras", "actions", "images", "cache_files",
    "node_groups", "armatures", "sounds", "scenes",
)


class CheckFailed(Exception):
    pass


class Skipped(Exception):
    pass


def snapshot() -> dict[str, set[str]]:
    from ayon_blender.api.constants import AYON_CONTAINERS, AYON_INSTANCES

    output = {}
    for attr in CLEAN_ATTRS + INFO_ATTRS:
        names = {datablock.name_full for datablock in getattr(bpy.data, attr)}
        if attr == "collections":
            names -= {AYON_CONTAINERS, AYON_INSTANCES}
        output[attr] = names
    return output


def expect(condition, message):
    if not condition:
        raise CheckFailed(message)


def expect_success(result, what):
    if result.success:
        return
    lines = [f"{what} failed:"]
    for item_result in result.errors:
        lines.append(f"  {item_result.error}")
        if item_result.traceback:
            lines.append(item_result.traceback)
    raise CheckFailed("\n".join(lines))


def scene_records():
    from ayon_core.pipeline import registered_host

    return list(registered_host().get_containers())


class Checker:
    def __init__(self, args, host):
        self.args = args
        self.host = host
        self.project = args.project
        self.results = []
        self.temp_dir = tempfile.mkdtemp(prefix="ayon_blender_load_api_")
        self._contexts = {}
        self._window_contexts = None

    # Helpers
    def load_context(self):
        from ayon_core.pipeline.load import LoadContext

        return LoadContext(self.host)

    def contexts(self, product_name, repre_name, folder_path=FOLDER):
        key = (folder_path, product_name, repre_name)
        if key not in self._contexts:
            self._contexts[key] = session.find_contexts(
                self.project, folder_path, product_name, repre_name
            )
        contexts = self._contexts[key]
        expect(
            contexts,
            f"No published '{repre_name}' of {folder_path} {product_name}"
        )
        return contexts

    def override_filepaths(self, load_context, identifier, paths_by_repre_id):
        plugin = load_context.get_plugin(identifier)
        original = plugin.filepath_from_context

        def filepath_from_context(context):
            path = paths_by_repre_id.get(context.representation_id)
            return path or original(context)

        plugin.filepath_from_context = filepath_from_context

    def reset_scene(self):
        """Reset the scene during a check, keeping a window in the context.

        Loading the home file clears the window of the current context.
        """
        session.reset_scene()
        self._window_contexts.enter_context(session.window_context())

    def run(self, name, func):
        session.reset_scene()
        print(f"\n=== {name}", flush=True)
        try:
            with contextlib.ExitStack() as self._window_contexts:
                self._window_contexts.enter_context(session.window_context())
                notes = func()
        except Skipped as exc:
            print(f"SKIP {name} {exc}", flush=True)
            self.results.append((name, "SKIP", str(exc)))
            return
        except Exception as exc:
            if isinstance(exc, CheckFailed):
                message = str(exc)
            else:
                message = traceback.format_exc()
            print(f"FAIL {name}\n{message}", flush=True)
            self.results.append((name, "FAIL", message))
            return
        print(f"PASS {name} {notes or ''}", flush=True)
        self.results.append((name, "PASS", notes or ""))

    def check_cycle(
        self,
        identifier,
        contexts,
        options=None,
        update_index=1,
        allowed_leftovers=(),
    ):
        """Load, list, update and remove containers of contexts[0].

        Returns:
            str: Notes about datablocks left after removing.

        """
        from ayon_core.pipeline.load import LoadItem

        baseline = snapshot()
        load_context = self.load_context()
        result = load_context.load_representations(
            identifier,
            [LoadItem(contexts[0], options=dict(options or {}))],
        )
        expect_success(result, "Load")
        expect(result.containers, "Load returned no containers")

        records = scene_records()
        expect(
            all(record["loader"] == identifier for record in records),
            f"Unexpected loaders {[r['loader'] for r in records]}"
        )
        expect(len(records) == len(result.containers),
               f"Scene lists {len(records)} containers")

        # A new load context lists the containers from the scene
        load_context = self.load_context()
        containers = list(load_context.get_containers().values())
        expect(
            {c.id for c in containers}
            == {c.id for c in result.containers},
            "Listed containers differ from loaded containers"
        )
        container = containers[0]
        expect(
            container.representation_id == contexts[0].representation_id,
            "Listed container has another representation"
        )
        expect(container.load_plugin_identifier == identifier,
               "Listed container has another plugin")

        notes = []
        if len(contexts) > update_index:
            target = contexts[update_index]
            result = load_context.update_containers(
                containers, int(target.version_entity["version"])
            )
            expect_success(result, "Update")
            # The load context lists containers an update replaced
            containers = list(load_context.get_containers().values())
            expect(
                [c.representation_id for c in containers]
                == [target.representation_id],
                "Updated container doesn't have the new representation"
            )
            for container in containers:
                try:
                    container.transient_data["node"].name
                except ReferenceError:
                    raise CheckFailed(
                        f"Updated container '{container.id}' holds a"
                        " removed node"
                    )
            # The scene metadata points to the new representation
            expect(
                [r["representation"] for r in scene_records()]
                == [target.representation_id],
                "Updated container doesn't store the new representation"
            )
        else:
            notes.append("update not checked: one version published")

        result = load_context.remove_containers(containers)
        expect_success(result, "Remove")
        expect(not scene_records(), "Containers left after remove")
        expect(not load_context.get_containers(),
               "Load context still lists removed containers")
        notes.append(self.compare_clean(baseline, allowed_leftovers))
        return "; ".join(note for note in notes if note)

    def compare_clean(self, baseline, allowed_leftovers=()):
        current = snapshot()
        failed = []
        info = []
        for attr, names in current.items():
            leftovers = names - baseline[attr]
            if not leftovers:
                continue
            text = f"{attr}: {sorted(leftovers)}"
            if attr in CLEAN_ATTRS and attr not in allowed_leftovers:
                failed.append(text)
            else:
                info.append(text)
        expect(not failed, "Left after remove: " + ", ".join(failed))
        if info:
            return "left orphan data " + ", ".join(info)
        return ""

    # Checks per plugin
    def check_cache(self):
        return self.check_cycle(
            "CacheModelLoader", self.contexts("pointcacheMain", "abc")
        )

    def check_abc_camera(self):
        return self.check_cycle(
            "AbcCameraLoader", self.contexts("cameraMain", "abc")
        )

    def check_fbx_camera(self):
        return self.check_cycle(
            "FbxCameraLoader", self.contexts("cameraMain", "fbx")
        )

    def check_fbx_model(self):
        return self.check_cycle(
            "FbxModelLoader",
            self.contexts("modelInnodeQA", "fbx", "/film/sh020"),
        )

    def check_blend(self):
        return self.check_cycle(
            "BlendLoader", self.contexts("cameraMain", "blend")
        )

    def check_blend_link(self):
        return self.check_cycle(
            "BlendLinkLoader", self.contexts("cameraMain", "blend")
        )

    def check_blend_link_flat(self):
        return self.check_cycle(
            "BlendLinkLoaderFlat", self.contexts("blendSceneMain", "blend")
        )

    def check_blend_scene(self):
        # Early versions were published by older integrations
        contexts = self.contexts("blendSceneMain", "blend")
        return self.check_cycle("BlendSceneLoader", contexts[-2:])

    def check_look(self):
        # Early versions were published without materials
        contexts = self.contexts("lookMain", "blend")
        return self.check_cycle("BlendLookLoader", contexts[-2:])

    def check_look_merge(self):
        """Updating a look to a loaded library merges the containers.

        The update returns the container it merged into.
        """
        from ayon_core.pipeline.load import LoadItem

        contexts = self.contexts("lookMain", "blend")[-2:]
        load_context = self.load_context()
        result = load_context.load_representations(
            "BlendLookLoader", [LoadItem(context) for context in contexts]
        )
        expect_success(result, "Load")
        old_container, other_container = result.containers
        result = load_context.change_representations(
            [(old_container, contexts[1])]
        )
        expect_success(result, "Update")
        expect(len(scene_records()) == 1, "Containers weren't merged")
        expect(
            [container.id for container in result.containers]
            == [other_container.id],
            "Update didn't return the container it merged into"
        )
        expect(len(load_context.get_containers()) == 1,
               "Load context lists the merged container")
        result = load_context.remove_containers(
            list(load_context.get_containers().values())
        )
        expect_success(result, "Remove")
        return ""

    def check_image_compositor(self):
        return self.check_cycle(
            "LoadImageCompositor",
            self.contexts("imagefooBar", "exr", "/apps/nuke"),
        )

    def check_image_shader(self):
        """Images loaded together into a new material share it."""
        from ayon_core.pipeline.load import LoadItem

        contexts = self.contexts("imagefooBar", "exr", "/apps/nuke")
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        cube.select_set(True)
        baseline = snapshot()
        materials_before = set(bpy.data.materials)

        load_context = self.load_context()
        options = {"material_slot": "create_new"}
        result = load_context.load_representations(
            "LoadImageShaderEditor",
            [LoadItem(context, options=dict(options))
             for context in contexts[:2]],
        )
        expect_success(result, "Load")
        new_materials = set(bpy.data.materials) - materials_before
        expect(len(new_materials) == 1,
               f"Expected one new material, got {len(new_materials)}")
        material = next(iter(new_materials))
        expect(len(cube.data.materials) == 1, "Material not assigned")
        records = scene_records()
        expect(len(records) == 2, f"Scene lists {len(records)} containers")

        load_context = self.load_context()
        containers = list(load_context.get_containers().values())
        result = load_context.update_containers(containers[:1], -1)
        expect_success(result, "Update")
        result = load_context.remove_containers(
            list(self.load_context().get_containers().values())
        )
        expect_success(result, "Remove")
        expect(not scene_records(), "Containers left after remove")
        bpy.data.materials.remove(material)
        return self.compare_clean(baseline)

    def check_image_shader_materials(self):
        """Image nodes of the same name in two materials are two containers.

        Each updates separately.
        """
        from ayon_core.pipeline.load import LoadItem

        contexts = self.contexts("imagefooBar", "exr", "/apps/nuke")
        context = contexts[0]
        load_context = self.load_context()
        for location in (0, 3):
            bpy.ops.mesh.primitive_cube_add(location=(location, 0, 0))
            bpy.ops.object.select_all(action="DESELECT")
            bpy.context.active_object.select_set(True)
            expect_success(
                load_context.load_representations(
                    "LoadImageShaderEditor",
                    [LoadItem(context, options={"material_slot": "create_new"})],
                ),
                "Load",
            )
        names = {record["objectName"] for record in scene_records()}
        expect(len(names) == 1, f"Expected one node name, got {names}")
        expect(len(load_context.get_containers()) == 2,
               "Load context lists one of two loaded containers")
        containers = sorted(
            self.load_context().get_containers().values(),
            key=lambda container: container.id,
        )
        ids = [container.id for container in containers]
        expect(
            ids == sorted(
                f"{material.name}/{next(iter(names))}"
                for material in bpy.data.materials
            ),
            f"Unexpected container ids {ids}",
        )
        expect_success(
            load_context.change_representations(
                [(containers[0], contexts[-1])]
            ),
            "Update",
        )
        images = [
            container.transient_data["node"].image.filepath
            for container in containers
        ]
        expect(images[0] != images[1], "Update changed both image nodes")
        representations = sorted(
            container.representation_id
            for container in self.load_context().get_containers().values()
        )
        expect(
            representations == sorted([
                context.representation_id, contexts[-1].representation_id
            ]),
            "Update changed both containers",
        )
        expect_success(load_context.remove_containers(containers), "Remove")
        expect(not scene_records(), "Containers left after remove")

    def check_audio(self):
        """Load, update and remove audio of generated wav files.

        The published wav files are not on disk. 'update_containers' needs
            the published file, so the update goes through
            'change_representations'.
        """
        from ayon_core.pipeline.load import LoadItem

        if bpy.app.background:
            raise Skipped("needs a window, run Blender without --background")
        contexts = session.find_contexts(
            self.project, "/prtest/sq01/Video_1sq01sh010", "audioMain", "wav",
            with_files=False,
        )[:2]
        paths = {
            context.representation_id: self.make_wav_file(
                f"audio_v{index + 1}.wav"
            )
            for index, context in enumerate(contexts)
        }
        baseline = snapshot()
        load_context = self.load_context()
        self.override_filepaths(load_context, "AudioLoader", paths)
        result = load_context.load_representations(
            "AudioLoader", [LoadItem(contexts[0])]
        )
        expect_success(result, "Load")
        result = load_context.change_representations(
            [(result.containers[0], contexts[1])]
        )
        expect_success(result, "Update")
        records = scene_records()
        expect(
            [(r["representation"], r["libpath"]) for r in records]
            == [(contexts[1].representation_id,
                 paths[contexts[1].representation_id])],
            "Updated container doesn't load the new file",
        )
        expect_success(
            load_context.remove_containers(result.containers), "Remove"
        )
        expect(not scene_records(), "Containers left after remove")
        return self.compare_clean(baseline)

    def make_wav_file(self, filename):
        path = os.path.join(self.temp_dir, filename)
        with wave.open(path, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(48000)
            stream.writeframes(bytes(2 * 48000))
        return path

    def check_workfile(self):
        from ayon_core.pipeline.load import LoadItem

        context = self.contexts("workfileLighting", "blend")[0]
        scenes_before = set(bpy.data.scenes)
        result = self.load_context().load_representations(
            "AppendBlendLoader", [LoadItem(context)]
        )
        expect_success(result, "Load")
        expect(not result.containers, "Workfile append is not managed")
        expect(set(bpy.data.scenes) - scenes_before, "No scene appended")

    def write_blend(self, filename, datablocks):
        path = os.path.join(self.temp_dir, filename)
        bpy.data.libraries.write(path, set(datablocks), fake_user=True)
        return path

    def make_rig_file(self, filename):
        armature = bpy.data.armatures.new("rig")
        rig = bpy.data.objects.new("rig", armature)
        mesh = bpy.data.meshes.new("body")
        body = bpy.data.objects.new("body", mesh)
        body.parent = rig
        path = self.write_blend(filename, {rig, body})
        bpy.data.objects.remove(body)
        bpy.data.objects.remove(rig)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature)
        return path

    def check_rig(self):
        """Rigs get an animation instance, one CreateContext per batch."""
        from ayon_core.pipeline.load import LoadItem
        from ayon_blender.api import plugin as plugin_api

        base = self.contexts("modelMain", "blend")[-1]
        contexts = [
            session.copy_context(
                base, product_name=f"rig{name}", product_base_type="rig"
            )
            for name in ("Main", "Other")
        ]
        path = self.make_rig_file("rig.blend")
        baseline = snapshot()

        created = []
        create_context_cls = plugin_api.CreateContext

        class CountedCreateContext(create_context_cls):
            def __init__(self, *args, **kwargs):
                created.append(1)
                super().__init__(*args, **kwargs)

        plugin_api.CreateContext = CountedCreateContext
        try:
            load_context = self.load_context()
            self.override_filepaths(
                load_context, "BlendLoader",
                {base.representation_id: path}
            )
            result = load_context.load_representations(
                "BlendLoader",
                [LoadItem(context) for context in contexts],
            )
        finally:
            plugin_api.CreateContext = create_context_cls
        expect_success(result, "Load")
        expect(len(created) == 1,
               f"Created {len(created)} CreateContexts for one batch")
        instances = bpy.data.collections.get("AYON_INSTANCES")
        animation_instances = list(instances.children) if instances else []
        expect(len(animation_instances) == 2,
               f"Expected 2 animation instances, got {animation_instances}")

        load_context = self.load_context()
        result = load_context.remove_containers(
            list(load_context.get_containers().values())
        )
        expect_success(result, "Remove")
        expect(not instances.children, "Animation instances left")
        return self.compare_clean(baseline)

    def make_action_file(self, filename, frames):
        action = bpy.data.actions.new("walk")
        holder = bpy.data.objects.new("holder", None)
        holder.animation_data_create()
        holder.animation_data.action = action
        for frame in frames:
            holder.location.x = frame
            holder.keyframe_insert("location", index=0, frame=frame)
        path = self.write_blend(filename, {action})
        bpy.data.objects.remove(holder)
        bpy.data.actions.remove(action)
        return path

    def check_action(self):
        from ayon_core.pipeline.load import LoadItem
        from ayon_blender.api.constants import AYON_PROPERTY

        base = self.contexts("modelMain", "blend")[-1]
        contexts = [
            session.copy_context(
                base, product_name="actionMain", product_base_type="action"
            ),
            session.copy_context(
                self.contexts("cameraMain", "blend")[-1],
                product_name="actionMain", product_base_type="action",
            ),
        ]
        paths = {
            contexts[0].representation_id:
                self.make_action_file("action_v1.blend", (1, 10)),
            contexts[1].representation_id:
                self.make_action_file("action_v2.blend", (1, 20)),
        }
        baseline = snapshot()
        load_context = self.load_context()
        self.override_filepaths(load_context, "BlendActionLoader", paths)
        result = load_context.load_representations(
            "BlendActionLoader", [LoadItem(contexts[0])]
        )
        expect_success(result, "Load")
        container = result.containers[0]
        collection = container.transient_data["node"]
        action = collection[AYON_PROPERTY]["action"]
        expect(action.library is not None, "Action is not linked")

        result = load_context.change_representations(
            [(container, contexts[1])]
        )
        expect_success(result, "Update")
        # Reloading the library replaces the action datablock
        frames = collection[AYON_PROPERTY]["action"].frame_range[1]
        expect(frames == 20, f"Action not reloaded, ends at {frames}")

        result = load_context.remove_containers([container])
        expect_success(result, "Remove")
        expect(not scene_records(), "Containers left after remove")
        return self.compare_clean(
            baseline,
            # Removing the action keeps its library and the empty holding it
            allowed_leftovers=("libraries", "objects"),
        )

    def check_layout(self):
        """Layout loads its elements through the load context."""
        from ayon_core.pipeline.load import LoadItem

        layout_contexts = self.contexts("layoutMain", "json", "/apps/maya")
        model = self.contexts("modelMain", "blend")[-1]
        camera = self.contexts("cameraMain", "blend")[-1]
        paths = {}
        for index, context in enumerate(layout_contexts[:2]):
            elements = [
                {
                    "reference": model.representation_id,
                    "product_base_type": "model",
                    "instance_name": f"model_{number}",
                    "transform": None,
                }
                for number in range(2 + index)
            ]
            elements.append({
                "reference": camera.representation_id,
                "product_base_type": "camera",
                "instance_name": "camera",
            })
            path = os.path.join(self.temp_dir, f"layout_v{index + 1}.json")
            with open(path, "w") as stream:
                json.dump(elements, stream)
            paths[context.representation_id] = path

        load_context = self.load_context()
        plugin = load_context.get_plugin("JsonLayoutLoader")
        self.override_filepaths(load_context, "JsonLayoutLoader", paths)
        # The loader maps elements to plugins that don't exist anymore
        plugin._get_loader_identifier = {"model": "BlendLoader"}.get
        loaded = []
        load = load_context.get_plugin("BlendLoader").load

        def counted_load(items):
            loaded.append(len(items))
            return load(items)

        load_context.get_plugin("BlendLoader").load = counted_load
        result = load_context.load_representations(
            "JsonLayoutLoader", [LoadItem(layout_contexts[0])]
        )
        expect_success(result, "Load")
        expect(loaded == [2], f"Elements loaded in batches {loaded}")
        loaders = sorted(record["loader"] for record in scene_records())
        expect(
            loaders == ["BlendLoader", "BlendLoader", "JsonLayoutLoader"],
            f"Unexpected containers {loaders}"
        )
        expect(
            len(load_context.get_containers()) == 3,
            "Load context doesn't list the element containers"
        )
        namespaces = sorted(
            record["namespace"] for record in scene_records()
            if record["loader"] == "BlendLoader"
        )
        expect(namespaces == ["model_0", "model_1"],
               f"Element namespaces {namespaces} aren't the instance names")
        notes = (
            "elements aren't parented to the layout, BlendLoader ignores"
            " the 'parent' option (as on develop)"
        )
        result = load_context.remove_containers(
            list(load_context.get_containers().values())
        )
        expect_success(result, "Remove")
        expect(not scene_records(), "Containers left after remove")
        return notes

    def check_scene_inventory(self):
        """The scene inventory lists, updates and removes.

        Image nodes of the same name in two materials are two items that
            update separately. 'LockVersions' locks a container through its
            host record, the update skips it.
        """
        from ayon_core.pipeline import discover_inventory_actions
        from ayon_core.pipeline.load import LoadItem
        from ayon_core.tools.sceneinventory import SceneInventoryController

        cache = self.contexts("pointcacheMain", "abc")
        camera = self.contexts("cameraMain", "abc")
        images = self.contexts("imagefooBar", "exr", "/apps/nuke")
        cubes = []
        for location in (0, 3):
            bpy.ops.mesh.primitive_cube_add(location=(location, 0, 0))
            cubes.append(bpy.context.active_object)
        baseline = snapshot()
        materials_before = set(bpy.data.materials)
        load_context = self.load_context()
        for identifier, context in (
            ("CacheModelLoader", cache[0]),
            ("AbcCameraLoader", camera[0]),
        ):
            expect_success(
                load_context.load_representations(
                    identifier, [LoadItem(context)]
                ),
                f"Load {identifier}",
            )
        options = {"material_slot": "create_new"}
        for cube in cubes:
            bpy.ops.object.select_all(action="DESELECT")
            cube.select_set(True)
            expect_success(
                load_context.load_representations(
                    "LoadImageShaderEditor",
                    [LoadItem(images[0], options=dict(options))],
                ),
                "Load LoadImageShaderEditor",
            )

        controller = SceneInventoryController(self.host)

        def items_by_loader():
            controller.reset()
            output = collections.defaultdict(list)
            for item in controller.get_container_items():
                output[item.loader_name].append(item)
            for items in output.values():
                items.sort(key=lambda item: item.item_id)
            return output

        items = items_by_loader()
        counts = {loader: len(items) for loader, items in items.items()}
        expect(
            counts == {
                "CacheModelLoader": 1,
                "AbcCameraLoader": 1,
                "LoadImageShaderEditor": 2,
            },
            f"Scene inventory lists {counts}",
        )
        cache_id = items["CacheModelLoader"][0].item_id
        camera_id = items["AbcCameraLoader"][0].item_id
        image_ids = [item.item_id for item in items["LoadImageShaderEditor"]]
        expected_image_ids = sorted(
            f"{material.name}/Image Texture"
            for material in set(bpy.data.materials) - materials_before
        )
        expect(image_ids == expected_image_ids,
               f"Image items {image_ids}, expected {expected_image_ids}")

        actions = {
            action.__name__: action
            for action in discover_inventory_actions()
        }
        lock = actions["LockVersions"]()
        records = controller.get_containers_by_item_ids([cache_id])
        expect(
            list(records) == [cache_id]
            and lock.is_compatible(records[cache_id]),
            "LockVersions isn't offered for the cache container",
        )
        lock.process(list(records.values()))
        items = items_by_loader()
        expect(items["CacheModelLoader"][0].version_locked,
               "LockVersions didn't lock the cache container")

        errors = controller.update_containers(
            [cache_id, image_ids[0]],
            [
                int(cache[1].version_entity["version"]),
                int(images[-1].version_entity["version"]),
            ],
        )
        expect(not errors, f"Update failed: {errors}")
        items = items_by_loader()
        found = {
            item.item_id: item.representation_id
            for loader_items in items.values()
            for item in loader_items
        }
        expected = {
            cache_id: cache[0].representation_id,
            camera_id: camera[0].representation_id,
            image_ids[0]: images[-1].representation_id,
            image_ids[1]: images[0].representation_id,
        }
        expect(found == expected,
               "Update changed other items than the unlocked image item")

        errors = controller.remove_containers([
            item.item_id
            for loader_items in items.values()
            for item in loader_items
        ])
        expect(not errors, f"Remove failed: {errors}")
        expect(not scene_records(), "Containers left after remove")
        controller.reset()
        expect(not controller.get_container_items(),
               "Scene inventory lists removed containers")
        for material in set(bpy.data.materials) - materials_before:
            bpy.data.materials.remove(material)
        return self.compare_clean(baseline)

    def check_change_representation(self):
        """Update to another product and to another representation.

        The plugin that loaded a container updates it, as the Switch
            Folder dialog does.
        """
        from ayon_core.pipeline.load import (
            LoadItem,
            get_representation_path_from_context,
        )

        cache = self.contexts("pointcacheMain", "abc")[-1]
        model = self.contexts("modelMain", "abc")[-1]
        model_usd = next(
            context for context in self.contexts("modelMain", "usd")
            if context.version_entity["id"] == model.version_entity["id"]
        )
        baseline = snapshot()
        load_context = self.load_context()
        result = load_context.load_representations(
            "CacheModelLoader", [LoadItem(cache), LoadItem(model)]
        )
        expect_success(result, "Load")
        targets = [model, model_usd]
        result = load_context.change_representations(
            zip(result.containers, targets)
        )
        expect_success(result, "Change representations")

        expected = [context.representation_id for context in targets]
        expect(
            [c.representation_id for c in result.containers] == expected,
            "Changed containers don't have the new representations",
        )
        records = {
            record["representation"]: record for record in scene_records()
        }
        expect(sorted(records) == sorted(expected),
               "Scene metadata doesn't store the new representations")
        notes = []
        for container, context in zip(result.containers, targets):
            record = records[context.representation_id]
            expect(
                os.path.normpath(record["libpath"])
                == os.path.normpath(get_representation_path_from_context(
                    context.to_legacy_dict()
                )),
                f"'{container.id}' still loads {record['libpath']}",
            )
            if record["name"] != context.product_name:
                notes.append(
                    f"'{container.id}' keeps product name"
                    f" '{record['name']}' and label '{container.label}'"
                    f" after the update to {context.product_name}"
                )
        expect_success(
            load_context.remove_containers(result.containers), "Remove"
        )
        notes.append(self.compare_clean(baseline))
        return "; ".join(note for note in notes if note)

    def check_undo(self):
        """A load, an update and a remove are one undo step each.

        Each operation changes several containers, the update and the
            remove through several plugins. One undo reverts the whole
            operation and nothing before it. Libraries linked in the
            undone step and their data stay, also with Blender's own
            'wm.link', so only local data are compared.
        """
        from ayon_core.pipeline.load import LoadItem

        if bpy.app.background:
            raise Skipped("needs a window, run Blender without --background")

        cache = self.contexts("pointcacheMain", "abc")
        camera = self.contexts("cameraMain", "blend")
        caches = [
            session.copy_context(context, folder_name=folder_name)
            for context in cache[:1]
            for folder_name in ("cacheA", "cacheB")
        ]

        def state():
            records = sorted(
                (record["loader"], record["representation"],
                 record.get("libpath"))
                for record in scene_records()
            )
            local = {
                attr: {
                    datablock.name_full
                    for datablock in getattr(bpy.data, attr)
                    if datablock.library is None
                }
                for attr in CLEAN_ATTRS + INFO_ATTRS
                if attr != "libraries"
            }
            libraries = {library.name for library in bpy.data.libraries}
            return records, local, libraries

        notes = []

        def expect_undo(before, what):
            after = state()
            bpy.ops.ed.undo()
            current = state()
            expect(current[0] == before[0],
                   f"Undo of the {what} left containers {current[0]}")
            changed = {
                attr: (
                    sorted(names - before[1][attr]),
                    sorted(before[1][attr] - names),
                )
                for attr, names in current[1].items()
                if names != before[1][attr]
            }
            expect(not changed,
                   f"Undo of the {what} left data (added, missing): {changed}")
            kept = sorted(current[2] - before[2])
            if kept:
                notes.append(f"undo of the {what} kept libraries {kept}")
            return after

        bpy.ops.ed.undo_push(message="before load")
        empty = state()
        expect_success(
            self.load_context().load_representations(
                "CacheModelLoader", [LoadItem(context) for context in caches]
            ),
            "Load",
        )
        loaded = expect_undo(empty, "load")
        expect(len(loaded[0]) == 2, f"Loaded {loaded[0]}")

        load_context = self.load_context()
        for identifier, contexts in (
            ("CacheModelLoader", caches),
            ("BlendLinkLoader", camera[:1]),
            ("BlendLoader", camera[:1]),
        ):
            expect_success(
                load_context.load_representations(
                    identifier, [LoadItem(context) for context in contexts]
                ),
                f"Load {identifier}",
            )
        loaded = state()

        load_context = self.load_context()
        containers = [
            container
            for container in load_context.get_containers().values()
            if container.load_plugin_identifier != "BlendLoader"
        ]
        versions = {
            "CacheModelLoader": int(cache[1].version_entity["version"]),
            "BlendLinkLoader": int(camera[1].version_entity["version"]),
        }
        expect_success(
            load_context.update_containers(
                containers,
                [
                    versions[container.load_plugin_identifier]
                    for container in containers
                ],
            ),
            "Update",
        )
        updated = expect_undo(loaded, "update")
        expect(updated[0] != loaded[0], "Update changed nothing")

        load_context = self.load_context()
        expect_success(
            load_context.remove_containers(
                list(load_context.get_containers().values())
            ),
            "Remove",
        )
        removed = expect_undo(loaded, "remove")
        expect(not removed[0], f"Remove left {removed[0]}")
        return "; ".join(notes)

    def check_legacy_containers(self):
        """Containers loaded by develop's loaders work with new plugins."""
        from ayon_core.pipeline import get_current_project_name
        from ayon_core.settings import get_project_settings
        from ayon_core.pipeline.load import (
            LoadItem,
            load_with_repre_context,
        )

        def select_cube():
            bpy.ops.mesh.primitive_cube_add()
            bpy.context.active_object.select_set(True)

        cases = (
            ("load_cache.py", "CacheModelLoader",
             self.contexts("pointcacheMain", "abc"), None),
            ("load_camera_abc.py", "AbcCameraLoader",
             self.contexts("cameraMain", "abc"), None),
            ("load_blend.py", "BlendLoader",
             self.contexts("cameraMain", "blend"), None),
            ("load_blend_link.py", "BlendLinkLoader",
             self.contexts("cameraMain", "blend"), None),
            # Develop stored no scene identifier
            ("load_image_shader.py", "LoadImageShaderEditor",
             self.contexts("imagefooBar", "exr", "/apps/nuke"), select_cube),
        )
        settings = get_project_settings(get_current_project_name())
        notes = []
        for filename, identifier, contexts, setup in cases:
            module = session.import_legacy_plugin(
                self.args.legacy_ref,
                f"client/ayon_blender/plugins/load/{filename}",
                self.temp_dir,
            )
            loader_cls = getattr(module, identifier)
            loader_cls.apply_settings(settings)

            self.reset_scene()
            if setup:
                setup()
            expect_success(
                self.load_context().load_representations(
                    identifier, [LoadItem(contexts[0])]
                ),
                f"Load {identifier}",
            )
            new_record = scene_records()[0]

            self.reset_scene()
            if setup:
                setup()
            baseline = snapshot()
            load_with_repre_context(loader_cls, contexts[0].to_legacy_dict())
            session.run_main_thread_items()
            records = scene_records()
            expect(len(records) == 1, f"Legacy {identifier} loaded nothing")
            legacy_record = records[0]
            ignored = {"node", "objectName", "members", "options", "library"}
            for key in (set(legacy_record) | set(new_record)) - ignored:
                expect(
                    legacy_record.get(key) == new_record.get(key),
                    f"{identifier} '{key}': legacy"
                    f" {legacy_record.get(key)!r}"
                    f" new {new_record.get(key)!r}"
                )

            load_context = self.load_context()
            containers = list(load_context.get_containers().values())
            expect(len(containers) == 1, "Legacy container not listed")
            expect(containers[0].load_plugin_identifier == identifier,
                   "Legacy container listed with another plugin")
            if len(contexts) > 1:
                expect_success(
                    load_context.update_containers(
                        containers, int(contexts[1].version_entity["version"])
                    ),
                    f"Update legacy {identifier}",
                )
            expect_success(
                load_context.remove_containers(
                    list(self.load_context().get_containers().values())
                ),
                f"Remove legacy {identifier}",
            )
            note = self.compare_clean(baseline)
            if note:
                notes.append(f"{identifier} {note}")
        return "; ".join(notes)


def main():
    args = session.parse_args(
        __doc__,
        lambda parser: parser.add_argument(
            "--only", nargs="*", help="Names of checks to run"
        ),
    )
    host = session.install(args)
    checker = Checker(args, host)
    checks = [
        ("CacheModelLoader", checker.check_cache),
        ("AbcCameraLoader", checker.check_abc_camera),
        ("FbxCameraLoader", checker.check_fbx_camera),
        ("FbxModelLoader", checker.check_fbx_model),
        ("BlendLoader", checker.check_blend),
        ("BlendLoader rig", checker.check_rig),
        ("BlendLinkLoader", checker.check_blend_link),
        ("BlendLinkLoaderFlat", checker.check_blend_link_flat),
        ("BlendSceneLoader", checker.check_blend_scene),
        ("BlendLookLoader", checker.check_look),
        ("BlendLookLoader merge", checker.check_look_merge),
        ("BlendActionLoader", checker.check_action),
        ("LoadImageCompositor", checker.check_image_compositor),
        ("LoadImageShaderEditor", checker.check_image_shader),
        ("LoadImageShaderEditor materials",
         checker.check_image_shader_materials),
        ("AudioLoader", checker.check_audio),
        ("AppendBlendLoader", checker.check_workfile),
        ("JsonLayoutLoader", checker.check_layout),
        ("Scene inventory", checker.check_scene_inventory),
        ("Change representation", checker.check_change_representation),
        ("Undo", checker.check_undo),
        ("Legacy containers", checker.check_legacy_containers),
    ]

    def run_checks():
        for name, func in checks:
            if args.only and name not in args.only:
                continue
            checker.run(name, func)

        print(f"\nBlender {bpy.app.version_string}")
        for name, status, notes in checker.results:
            first_line = notes.splitlines()[0] if notes else ""
            print(f"{status} {name} {first_line}")
        counts = collections.Counter(
            status for _, status, _ in checker.results
        )
        print(
            f"{counts['PASS']}/{len(checker.results)} checks passed,"
            f" {counts['SKIP']} skipped",
            flush=True,
        )
        return 1 if counts["FAIL"] else 0

    if bpy.app.background:
        sys.exit(run_checks())

    # With a window the checks run once the window is ready
    def run_and_quit():
        run_checks()
        with session.window_context():
            bpy.ops.wm.quit_blender()

    bpy.app.timers.register(run_and_quit, first_interval=1.0)


main()
