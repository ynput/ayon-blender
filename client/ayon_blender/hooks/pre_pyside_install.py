from __future__ import annotations

import os
import re
import subprocess
import hashlib
from platform import system

from ayon_applications import LaunchTypes, PreLaunchHook
from ayon_core.lib import get_launcher_local_dir


# Blender's version folder is named after its version, e.g. "5.2". Some
# installations (and wrapper setups) use the full version, e.g. "5.2.2".
# Kept in one place so it is easy to adjust when Blender changes the naming.
VERSION_FOLDER_RE = re.compile(r"^(\d+)\.(\d+)(?:\.\d+)?$")


def get_path_hash(path: str) -> str:
    return hashlib.sha256(
        path.encode("utf-8")
    ).hexdigest()[:8]


class InstallPySideToBlender(PreLaunchHook):
    """Install Qt bindings to 'application_packages' within AYON's local storage.

    Prelaunch hook does 4 things:
    1.) Blender's Python packages are pushed to the beginning of PYTHONPATH.
    2.) Check if Blender has installed Qt bindings. Return if found.
    3.) Add hashed 'application_packages' dir after Blender's packages and
        check if Qt bindings are importable from it. Return if found.
    4.) Install Qt bindings into 'application_packages'.

    For pipeline implementation is required to have Qt bindings available on PYTHONPATH.
    """

    app_groups = {"blender"}
    launch_types = {LaunchTypes.local}

    def execute(self):
        # Prelaunch hook is not crucial
        if not self.data["project_settings"]["blender"]["hooks"].get(
                "install_pyside", True):
            self.log.debug("Skipping execution of %s.",
                           self.__class__.__name__)
            return
        try:
            self.inner_execute()
        except Exception:
            self.log.warning(
                "Processing of %s crashed.", self.__class__.__name__,
                exc_info=True,
            )

    def find_versions_dir(self, executable: str) -> str | None:
        """Find the directory that contains Blender's version folder.

        The configured application executable is not necessarily the Blender
        binary, it can be a wrapper script or a symlink. The version folder
        (e.g. '5.2') is detected by looking for a '<version>' folder with a
        'python' directory next to the executable, in its direct children and
        in its parent directories. The closest location wins, so a version
        folder of an unrelated application higher up in the tree can be
        picked up as a last resort.

        Args:
            executable (str): Path of the configured application executable.

        Returns:
            str | None: Directory containing Blender's version folder or None
                when no folder with Blender's python was found.
        """
        # Ordered candidates, closest location first.
        candidates = []
        executable_dir = os.path.dirname(executable)
        if system().lower() == "darwin":
            # On macOS the version folders live next to the executable folder
            # in "Contents/Resources".
            candidates.append(
                os.path.join(os.path.dirname(executable_dir), "Resources")
            )
        candidates.append(executable_dir)
        # Direct children of the executable's directory cover an installation
        # nested one level below a wrapper placed in the application root.
        # The directory is checked first because the executable path can be
        # empty or point to a folder that does not exist (e.g. a stale
        # application path), which would make the listing raise.
        if os.path.isdir(executable_dir):
            for entry in os.scandir(executable_dir):
                if entry.is_dir() and not VERSION_FOLDER_RE.match(entry.name):
                    candidates.append(entry.path)

        # The target of a symlink and the parent directories cover a wrapper
        # living inside the installation, e.g. "<install>/bin/blender". The
        # walk goes up to the filesystem root so no depth has to be guessed.
        for base in (
            executable_dir,
            os.path.dirname(os.path.realpath(executable)),
        ):
            current = os.path.abspath(base)
            while True:
                if current not in candidates:
                    candidates.append(current)
                parent = os.path.dirname(current)
                if parent == current:
                    break
                current = parent

        for candidate in candidates:
            if not os.path.isdir(candidate):
                continue
            for name in os.listdir(candidate):
                if VERSION_FOLDER_RE.match(name) and os.path.isdir(
                        os.path.join(candidate, name, "python")):
                    return candidate
        return None

    def inner_execute(self):
        platform = system().lower()
        executable = self.launch_context.executable.executable_path

        versions_dir = self.find_versions_dir(executable)
        if versions_dir is None:
            hint = (
                "\n"
                "[AYON] Blender was launched through '{}'\n"
                "       but Blender's install folder could not be found next"
                " to it or in its parent\n"
                "       directories (expected a '<version>' folder such as"
                " '5.2' containing 'python').\n"
                "       Blender's python packages are therefore not on"
                " PYTHONPATH and PySide6 is\n"
                "       not installed: the AYON menu will not load, and"
                " imports may fail with\n"
                "       \"ImportError: cannot import name 'NothingType'"
                " from 'attrs'\".\n"
                "       Fix: set the Blender application's \"Executable\" to"
                " the Blender binary\n"
                "       instead of a wrapper script, or place the wrapper"
                " inside the Blender\n"
                "       installation folder (e.g."
                " '<install>/bin/blender').\n"
            ).format(executable)
            self.log.warning(hint)
            return

        version_subfolders = [
            name for name in os.listdir(versions_dir)
            if VERSION_FOLDER_RE.match(name)
            and os.path.isdir(os.path.join(versions_dir, name, "python"))
        ]
        if len(version_subfolders) > 1:
            joined_subfolders = ", ".join([
                f'"./{name}"' for name in version_subfolders
            ])
            self.log.warning(
                "Found more than one version subfolder around the Blender"
                " executable. %s",
                joined_subfolders,
            )
            return

        version_subfolder = version_subfolders[0]
        before_blender_4 = False
        if int(VERSION_FOLDER_RE.match(version_subfolder).group(1)) < 4:
            before_blender_4 = True
        # Blender 4 has Python 3.11 which does not support 'PySide2'
        # QUESTION could we always install PySide6?
        qt_binding = "PySide2" if before_blender_4 else "PySide6"
        # Use PySide6 6.6.3 because 6.7.0 had a bug
        #   - 'QTextEdit' can't be added to 'QBoxLayout'
        qt_binding_version = None if before_blender_4 else "6.10.2"

        python_dir = os.path.join(versions_dir, version_subfolder, "python")
        python_lib = os.path.join(python_dir, "lib")
        python_version = "python"

        if platform != "windows":
            for dir_entry in os.scandir(python_lib):
                if dir_entry.is_dir() and dir_entry.name.startswith("python"):
                    python_lib = dir_entry.path
                    python_version = dir_entry.name
                    break

        # Get blender's python executable
        python_bin = os.path.join(python_dir, "bin")
        if platform == "windows":
            python_executable = os.path.join(python_bin, "python.exe")
        else:
            python_executable = os.path.join(python_bin, python_version)
            # Check for python with enabled 'pymalloc'
            if not os.path.exists(python_executable):
                python_executable += "m"

        if not os.path.exists(python_executable):
            self.log.warning(
                "Couldn't find python executable for blender. {}".format(
                    python_executable
                )
            )
            return
        # Always keep Blender's own packages ahead of AYON's PYTHONPATH
        blender_python_paths = [
            python_lib,
            os.path.join(python_lib, "site-packages"),
        ]
        self.prepend_to_pythonpath(blender_python_paths)

        # Check if Qt bindings are already available (e.g. bundled or IT setup)
        if self.is_pyside_installed(python_executable, qt_binding):
            self.log.debug("Qt bindings are available.")
            return

        short_hash = get_path_hash(python_executable)
        app_packages = get_launcher_local_dir(
            "blender", f"python-{short_hash}"
        )
        # Place application packages right after Blender's own packages
        self.prepend_to_pythonpath(blender_python_paths + [app_packages])

        if os.path.exists(app_packages) and self.is_pyside_installed(
            python_executable, qt_binding
        ):
            self.log.debug("Qt bindings are available in application packages.")
            return

        self.log.warning(
            "Could not import %s, will attempt to install it.",
            qt_binding,
        )

        # Install Qt bindings into application packages
        result = self.install_pyside(
            python_executable,
            qt_binding,
            qt_binding_version,
            app_packages,
        )

        if result:
            self.log.info(
                "Successfully installed %s module to application packages.", qt_binding
            )
        else:
            self.log.warning(
                "Failed to install %s module to application packages.", qt_binding
            )

    def prepend_to_pythonpath(self, paths: list[str]):
        """Prepend given paths to PYTHONPATH, keeping first occurrence."""
        python_path = self.launch_context.env.get("PYTHONPATH") or ""
        existing = [p for p in python_path.split(os.pathsep) if p]
        combined = list(dict.fromkeys([*paths, *existing]))
        self.launch_context.env["PYTHONPATH"] = os.pathsep.join(combined)

    def install_pyside(
        self,
        python_executable,
        qt_binding,
        qt_binding_version,
        target,
    ):
        """Install Qt binding python module to blender's python."""
        if qt_binding_version:
            qt_binding = f"{qt_binding}=={qt_binding_version}"
        try:
            # Parameters
            # - use "-m pip" as module pip to install qt binding and argument
            #   "--ignore-installed" is to force install module to blender's
            #   site-packages and make sure it is binary compatible
            # TODO find out if blender 4.x on linux/darwin does install
            #   qt binding to correct place.
            args = [
                python_executable,
                "-m",
                "pip",
                "install",
                "--ignore-installed",
                "--target",
                target,
                qt_binding,
            ]
            process = subprocess.Popen(
                args, stdout=subprocess.PIPE, universal_newlines=True
            )
            process.communicate()
            return process.returncode == 0
        except PermissionError:
            self.log.warning(
                'Permission denied with command: "%s".', " ".join(args)
            )
        except OSError as error:
            self.log.warning('OS error has occurred: "%s".', error)
        except subprocess.SubprocessError:
            pass

    def is_pyside_installed(self, python_executable, qt_binding):
        """Check if there is a Qt Binding that is importable with blender python."""
        # Pass `-s` so user site-packages are excluded, matching blender.exe.
        args = [
            python_executable,
            "-s",
            "-c",
            f"import {qt_binding}",
        ]
        kwargs = {}
        if system().lower() == "windows":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        returncode = subprocess.call(
            args,
            env=self.launch_context.env,
            text=True,
            **kwargs,
        )
        if returncode == 0:
            self.log.debug(
                "%s imported with blender's python.", qt_binding
            )
            return True
        return False
