"""Preserve local material slot assignments when a container is updated.

Loading a published file **by appending it** (e.g. 'Append Blend' or 'Load
FBX') re-creates the objects from the representation on every update. The
artists' locally assigned materials are lost in the process because the newly
appended objects only carry the materials that were published in the new
version. See https://github.com/ynput/ayon-blender/issues/109

The loaders use the helpers in this module to:

1. record the material slot layout of a freshly loaded container, the
   *baseline*, and store it along the container metadata;
2. on update, compare the current layout to that baseline and keep only the
   slots that were changed locally, the *overrides*;
3. apply those overrides back onto the objects of the newly loaded version.

Keeping only the changed slots means slots that the artist never touched keep
following the published file, so material changes coming from a new version
still come through.

A material counts as published when the recorded baseline assigns it to a
slot. Anything else was assigned locally, including datablocks Blender
duplicated on the artist's behalf, e.g. `my_model_01_model:wood.001`. Those
copies therefore need to be excluded from the datablocks a loader removes
before the new version is imported, see :func:`get_preserved_material_names`
and :func:`get_members_still_in_use`.

Containers loaded before this feature existed have no baseline. For those the
slots are compared by name prefix instead, which cannot tell a duplicated
published material apart from a published one. Containers loaded without a
namespace have no prefix to compare, so their local assignments are not
detected. They get a baseline recorded on their next update and are handled
exactly from then on.

The baseline is stored in the container as a JSON string, see
:func:`get_material_baseline`. A nested dict keyed by object name cannot be
used: Blender limits ID property keys to 63 characters while object names can
be longer since Blender 5.0, and nested ID property groups are left dangling
when container data is shallow-copied and removed, e.g. while publishing.

An empty slot is represented by an empty string.
"""

from __future__ import annotations

from collections.abc import Iterable
import json
import logging
from typing import Any

import bpy

log = logging.getLogger(__name__)

# Datablock types that a locally duplicated material can reference and that a
# loader may remove together with the container. Objects and meshes are
# deliberately excluded: they are always removed with the container, and
# Blender reports the scene as a user of every object, which would otherwise
# keep the whole container around.
_DEPENDENCY_TYPES = tuple(
    datablock_type
    for datablock_type in (
        getattr(bpy.types, name, None)
        for name in ("Material", "Image", "NodeTree", "Texture", "Text")
    )
    if datablock_type is not None
)
_NO_DATA_MUTATION = (None, -1, ())


def get_material_layout(
    objects: Iterable[bpy.types.Object],
) -> dict[str, list]:
    """Return the material slot layout of the given objects.

    Arguments:
        objects (Iterable[bpy.types.Object]): Objects to get the layout of.

    Returns:
        dict[str, list]: Object name mapped to its material slots ordered by
            slot index. Every slot is a dict with the `material` name (empty
            string for an empty slot) and the `link` type (`DATA` or
            `OBJECT`). Material-capable objects without slots are included as
            empty lists.
    """
    layout: dict[str, list] = {}
    for obj in objects:
        if not _supports_materials(obj):
            continue
        slots = [
            {
                "material": slot.material.name if slot.material else "",
                "link": slot.link,
            }
            for slot in obj.material_slots
        ]
        layout[obj.name] = slots
    return layout


def get_material_baseline(objects: Iterable[bpy.types.Object]) -> str:
    """Return the material layout of `objects` to store in the container.

    Arguments:
        objects (Iterable[bpy.types.Object]): Objects of the container.

    Returns:
        str: The layout of :func:`get_material_layout` as a JSON string.
            Read it back with :func:`parse_material_baseline`.
    """
    return json.dumps(get_material_layout(objects))


def parse_material_baseline(value: Any) -> dict[str, list] | None:
    """Return the material layout stored with :func:`get_material_baseline`.

    Arguments:
        value (Any): The `material_baseline` value of the container data.

    Returns:
        dict[str, list] | None: The layout, or `None` when the container
            has no (valid) baseline, e.g. because it was loaded before
            baselines were recorded.
    """
    if value is None:
        return None

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            log.warning("Ignoring invalid material baseline.")
            return None
    elif hasattr(value, "to_dict"):
        # Nested ID property group, as written by development builds that
        # stored the layout as a dict
        value = value.to_dict()

    if not isinstance(value, dict):
        return None
    return value


def get_material_overrides(
    current_layout: dict[str, list],
    baseline_layout: dict[str, list] | None = None,
    container_name: str | None = None,
    logger: logging.Logger | None = None,
) -> dict[str, dict]:
    """Return the material slot changes that were made locally.

    Arguments:
        current_layout (dict[str, list]): Layout of the objects as they are
            in the current scene, see :func:`get_material_layout`.
        baseline_layout (dict[str, list] | None): Layout recorded when the
            container was (last) loaded, see :func:`parse_material_baseline`.
            When `None`, e.g. for containers loaded before this feature
            existed, the slots are assumed to be local overrides when they
            don't reference a material that was loaded with the container.
        container_name (str | None): Name of the container, used as the
            fallback for when no `baseline_layout` is available. Materials
            loaded with the container are prefixed with this name. When the
            container's objects don't carry the prefix either, no overrides
            are returned because published and local materials can't be told
            apart.
        logger (logging.Logger | None): Logger to report that with.

    Returns:
        dict[str, dict]: Object name mapped to a dict with the `slots` that
            differ from the baseline (slot index mapped to its slot data) and
            the `slot_count` to restore, which is `None` when the artist did
            not change the amount of slots.
    """
    overrides: dict[str, dict] = {}

    if baseline_layout is None:
        # No baseline recorded for the container. Fall back to telling
        # locally assigned materials apart by their name prefix. That only
        # works when the container was loaded with a namespace, e.g. not for
        # caches loaded with `add_namespace` disabled. Every material would
        # look local then and mask the published changes on every update.
        prefix = f"{container_name}:" if container_name else None
        if not prefix or not any(
            obj_name.startswith(prefix) for obj_name in current_layout
        ):
            if prefix and current_layout:
                (logger or log).info(
                    "Local material assignments of '%s' can't be detected "
                    "because it was loaded without a namespace before "
                    "material baselines were recorded. Its materials follow "
                    "the loaded version, local assignments are kept on later "
                    "updates.",
                    container_name,
                )
            return overrides

        for obj_name, current in current_layout.items():
            slots = {
                index: slot
                for index, slot in enumerate(current)
                if slot["material"] and not slot["material"].startswith(prefix)
            }

            if slots:
                overrides[obj_name] = {"slots": slots, "slot_count": None}
        return overrides

    # Objects that are not in the baseline were added or renamed locally. The
    # new version does not re-create them, so there is nothing to restore.
    for obj_name, baseline in baseline_layout.items():
        current = current_layout.get(obj_name)
        if current is None:
            # Objects without slots are recorded as an empty list, so a
            # missing entry means the object was deleted or renamed locally.
            # There is nothing to restore for it.
            continue

        # Compare slot by slot so that slots the artist did not touch keep
        # following the published file, even when the amount of slots differs.
        # Slots beyond the baseline are slots the artist added.
        slots = {
            index: slot
            for index, slot in enumerate(current)
            if (
                index >= len(baseline)
                or _normalize_slot(slot) != _normalize_slot(baseline[index])
            )
        }

        slot_count = None
        if len(current) < len(baseline):
            # Slots were removed locally, so restore that amount as well.
            slot_count = len(current)

        if slots or slot_count is not None:
            overrides[obj_name] = {"slots": slots, "slot_count": slot_count}

    return overrides


def collect_material_update_data(
    objects: Iterable[bpy.types.Object],
    baseline_value: Any,
    container_name: str | None = None,
    logger: logging.Logger | None = None,
) -> tuple[dict[str, list] | None, dict[str, dict]]:
    """Parse baseline metadata and collect local material slot overrides."""
    material_baseline = parse_material_baseline(baseline_value)
    material_overrides = get_material_overrides(
        current_layout=get_material_layout(objects),
        baseline_layout=material_baseline,
        container_name=container_name,
        logger=logger,
    )
    return material_baseline, material_overrides


def restore_material_overrides(
    objects: Iterable[bpy.types.Object],
    overrides: dict[str, dict],
    logger: logging.Logger | None = None,
) -> str:
    """Record the new published baseline and reapply local overrides."""
    # Capture the new baseline *before* restoring local overrides so the
    # baseline keeps describing the published materials.
    material_baseline = get_material_baseline(objects)
    apply_material_overrides(overrides, logger=logger)
    return material_baseline


def apply_material_overrides(
    overrides: dict[str, dict],
    logger: logging.Logger | None = None,
) -> list[str]:
    """Apply material slot overrides to the objects in the current file.

    Missing materials are skipped with a warning, so that an override on a
    material that is not published in the new version does not fail the whole
    update.

    Arguments:
        overrides (dict[str, dict]): Overrides to apply, as returned by
            :func:`get_material_overrides`.
        logger (logging.Logger | None): Logger to report problems with.

    Returns:
        list[str]: Names of the objects that could not be found.
    """
    if not overrides:
        return []

    logger = logger or log
    missing_objects: list[str] = []

    initial_slot_counts = {}
    for obj_name in overrides:
        obj = bpy.data.objects.get(obj_name)
        if obj is not None and _supports_materials(obj):
            initial_slot_counts.setdefault(obj.data, len(obj.data.materials))

    for obj_name, override in overrides.items():
        slots = override.get("slots") or {}
        slot_count = override.get("slot_count")

        obj = bpy.data.objects.get(obj_name)
        if obj is None:
            # Only warn when there was an assignment to restore. A pure slot
            # count override for an object that no longer exists is expected
            # and harmless.
            if slots:
                logger.warning(
                    "Unable to restore material overrides: object '%s' no "
                    "longer exists in the loaded version.",
                    obj_name,
                )
                missing_objects.append(obj_name)
            continue

        if not _supports_materials(obj):
            continue

        if obj.data.users > 1:
            initial_count = initial_slot_counts[obj.data]
            target_sig = _data_override_signature(
                overrides[obj_name], initial_count
            )
            if target_sig != _NO_DATA_MUTATION:
                users = [
                    other for other in bpy.data.objects
                    if other.data == obj.data
                ]
                has_non_object_users = obj.data.users > len(users)
                has_conflict = has_non_object_users or any(
                    other.name not in overrides
                    or _data_override_signature(
                        overrides[other.name], initial_count
                    ) != target_sig
                    for other in users
                )
                if has_conflict:
                    obj.data = obj.data.copy()

        if slot_count is not None:
            _remove_material_slots_after(obj, slot_count)

        # Apply in slot order so that slots which have to be appended are
        # created in the right order.
        for index in sorted(slots, key=int):
            _apply_slot_override(
                obj, int(index), slots[index], obj_name, logger
            )

    return missing_objects


def get_preserved_material_names(
    overrides: dict[str, dict],
    baseline_layout: dict[str, list] | None = None,
) -> set:
    """Return the names of the materials that must survive the update.

    Loaders that remove the materials of the container before importing the
    new version use this to avoid deleting materials the artist assigned or
    duplicated locally. Materials the published file assigns to a slot are
    excluded, because those are re-created by the import itself; keeping them
    would only result in the new ones being suffixed with e.g. `.001`.

    Arguments:
        overrides (dict[str, dict]): Overrides, as returned by
            :func:`get_material_overrides`.
        baseline_layout (dict[str, list] | None): Layout of the container
            as it was loaded. Materials assigned by it are considered
            published. When `None`, all override materials are kept.

    Returns:
        set: Names of the materials to preserve.
    """
    published = _get_published_material_names(baseline_layout)

    return {
        slot_data["material"]
        for override in overrides.values()
        for slot_data in (override.get("slots") or {}).values()
        if slot_data.get("material")
        and slot_data["material"] not in published
    }


def get_published_materials(
    objects: Iterable[bpy.types.Object],
    baseline_layout: dict[str, list] | None,
) -> set:
    """Return the published materials of a container that can be removed.

    Loaders that keep the materials of the old version while importing the
    new one, like the USD loader, should remove these first. Otherwise the
    new materials get a suffixed name, e.g. `my_model_01_model:wood.001`,
    and overrides that use a published material are restored with the old
    datablock instead of the newly loaded one.

    Only materials that the baseline lists as published are returned, so
    materials the artist created or duplicated are never removed. Linked
    materials and materials that are still used outside of the container are
    skipped as well.

    Arguments:
        objects (Iterable[bpy.types.Object]): Objects of the container.
        baseline_layout (dict[str, list] | None): Layout of the container
            as it was loaded. Without it nothing is returned, because a
            duplicated published material can't be told apart from a
            published one.

    Returns:
        set: The materials to remove.
    """
    if baseline_layout is None:
        return set()

    published = _get_published_material_names(baseline_layout)
    materials = {
        material for material in bpy.data.materials
        if material.name in published and material.library is None
    }
    if not materials:
        return set()

    objects = set(objects)
    container = objects | {obj.data for obj in objects if obj.data is not None}
    return materials - get_members_still_in_use(container | materials)


def get_members_still_in_use(members: set) -> set:
    """Return the container members that are still used outside the container.

    Loaders remove every datablock that was loaded with the container. A
    material the artist duplicated and edited locally is not part of the
    container though, so removing its dependencies such as images and node
    groups would leave that copy broken. Those dependencies are returned here
    so the caller can keep them.

    Arguments:
        members (set): Datablocks that are about to be removed.

    Returns:
        set: The members that have a user outside of `members`.
    """
    dependencies = {
        member for member in members
        if isinstance(member, _DEPENDENCY_TYPES)
    }
    if not dependencies:
        return set()

    user_map = bpy.data.user_map(subset=dependencies)
    preserved = set()
    while True:
        removable = members - preserved
        needed = {
            member for member, users in user_map.items()
            if set(users) - removable
        }
        if needed <= preserved:
            return preserved
        preserved.update(needed)


def _get_published_material_names(
    baseline_layout: dict[str, list] | None,
) -> set:
    """Return the names of the materials the baseline assigns to a slot."""
    published = {
        _normalize_slot(slot)["material"]
        for slots in (baseline_layout or {}).values()
        for slot in slots
    }
    published.discard("")
    return published


def _apply_slot_override(obj, index, slot_data, obj_name, logger):
    """Apply a single material slot override to `obj`."""
    material_name = slot_data.get("material") or ""
    material = None
    if material_name:
        material = bpy.data.materials.get(material_name)
        if material is None:
            logger.warning(
                "Unable to restore material '%s' on '%s': the material does "
                "not exist in the loaded version.",
                material_name,
                obj_name,
            )
            return

    # Make sure the slot exists on the newly loaded object, e.g. when the
    # artist had added extra slots to the object.
    while len(obj.material_slots) <= index:
        obj.data.materials.append(None)

    slot = obj.material_slots[index]
    link = slot_data.get("link") or "DATA"
    if slot.link != link:
        # Set the link type before the material to write the material to the
        # object instead of to the mesh data.
        slot.link = link
    if slot.material != material:
        slot.material = material


def _remove_material_slots_after(obj, count: int):
    """Remove the material slots of `obj` with an index of `count` and up."""
    materials = obj.data.materials
    if count <= 0:
        # Popping the last material leaves an empty slot behind in Blender,
        # clearing removes them all.
        materials.clear()
        return
    while len(materials) > count:
        materials.pop(index=len(materials) - 1)


def _data_override_signature(
    override: dict, initial_slot_count: int
) -> tuple:
    """Return a signature of changes `override` makes to `obj.data`."""
    slots = override.get("slots") or {}
    slot_count = override.get("slot_count")
    effective_remove = (
        slot_count
        if slot_count is not None and slot_count < initial_slot_count
        else None
    )

    max_added_index = -1
    data_slots = []
    for index in sorted(slots, key=int):
        slot_index = int(index)
        slot_data = slots[index]
        material_name = slot_data.get("material") or ""
        if material_name and bpy.data.materials.get(material_name) is None:
            continue
        if slot_index >= initial_slot_count:
            max_added_index = max(max_added_index, slot_index)
        if (slot_data.get("link") or "DATA") == "DATA":
            data_slots.append((slot_index, material_name))

    return (effective_remove, max_added_index, tuple(data_slots))


def _supports_materials(obj: Any) -> bool:
    """Return whether the object has material slots to manage."""
    data = getattr(obj, "data", None)
    return data is not None and hasattr(data, "materials")


def _normalize_slot(slot: dict) -> dict:
    """Normalize slot data read back from the container metadata."""
    return {
        "material": str(slot.get("material") or ""),
        "link": str(slot.get("link") or "DATA"),
    }
