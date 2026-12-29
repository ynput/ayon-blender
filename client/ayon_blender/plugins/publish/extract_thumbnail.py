import os
import glob

import pyblish.api
from ayon_core.pipeline import publish
from ayon_core.pipeline.publish import PublishError
from ayon_blender.api import capture, plugin
from ayon_blender.api.lib import maintained_time, get_capture_preset

import bpy


class ExtractThumbnail(
    plugin.BlenderExtractor, publish.OptionalPyblishPluginMixin
):
    """Extract viewport thumbnail.

    Takes review camera and creates a thumbnail based on viewport
    capture.

    """

    label = "Extract Thumbnail"
    hosts = ["blender"]
    families = ["review.playblast"]
    optional = True
    order = pyblish.api.ExtractorOrder + 0.01

    def process(self, instance):
        if not self.is_active(instance.data):
            return

        self.log.debug("Extracting capture..")

        if instance.data.get("thumbnailSource"):
            self.log.debug("Thumbnail source found, skipping...")
            return

        # Use a dedicated subdirectory so thumbnail capture does not overwrite
        # the first frame of ExtractPlayblast in the shared staging directory.
        stagingdir = os.path.join(self.staging_dir(instance), "thumbnail")
        os.makedirs(stagingdir, exist_ok=True)
        folder_name = instance.data["folderEntity"]["name"]
        product_name = instance.data["productName"]
        filename = f"{folder_name}_{product_name}_thumbnail"

        path = os.path.join(stagingdir, filename)

        self.log.debug(f"Outputting images to {path}")

        camera = instance.data.get("review_camera", "AUTO")
        start = instance.data.get("frameStart", bpy.context.scene.frame_start)
        isolate = instance.data.get("isolate", None)

        task_data = instance.data["anatomyData"].get("task", {})
        preset = get_capture_preset(
            task_name=task_data.get("name"),
            task_type=task_data.get("type"),
            product_name=instance.data["productName"],
            product_base_type=instance.data["productBaseType"],
            project_settings=instance.context.data["project_settings"],
            class_name=self.__class__.__name__,
            log=self.log
        )
        # additional required parameters for playblast
        preset.update({
            "camera": camera,
            "start_frame": start,
            "end_frame": start,
            "filename": path,
            "overwrite": True,
            "isolate": isolate,
            "log": self.log,
        })

        # This would be removed after the transition of
        # the new capture preset system.
        if not preset.get("image_settings"):
            preset.setdefault(
                "image_settings",
                {
                    "file_format": "PNG",
                    "color_mode": "RGB",
                    "color_depth": "8",
                    "compression": 15,
                },
            )
        file_format = preset["image_settings"].get("file_format", "PNG").upper()
        if file_format not in {"PNG", "JPEG"}:
            raise PublishError(
                f"Thumbnail image format must be PNG or JPEG, got {file_format}"
            )

        extensions = ("png",) if file_format == "PNG" else ("jpg", "jpeg")
        with maintained_time():
            path = capture(**preset)

        output_path = self._fix_output_path(path, extensions)
        if not output_path:
            raise PublishError("Playblast did not produce a thumbnail output.")
        thumbnail = os.path.basename(output_path)
        extension = os.path.splitext(thumbnail)[1].lstrip(".").lower()

        self.log.debug(f"thumbnail: {thumbnail}")

        instance.data.setdefault("representations", [])

        representation = {
            "name": "thumbnail",
            "ext": extension,
            "files": thumbnail,
            "stagingDir": stagingdir,
            "thumbnail": True
        }
        instance.data["representations"].append(representation)

    def _fix_output_path(self, filepath, extensions):
        """Workaround to return correct filepath.

        To workaround this we just glob.glob() for any file extensions and
        assume the latest modified file is the correct file and return it.

        """
        # Catch cancelled playblast
        if filepath is None:
            self.log.warning(
                "Playblast did not result in output path. "
                "Playblast is probably interrupted."
            )
            return None

        if not os.path.exists(filepath):
            escaped_filepath = glob.escape(filepath)
            files = [
                filename
                for extension in extensions
                for filename in glob.glob(f"{escaped_filepath}.*.{extension}")
            ]

            if not files:
                raise RuntimeError(f"Couldn't find playblast from: {filepath}")
            filepath = max(files, key=os.path.getmtime)

        return filepath
