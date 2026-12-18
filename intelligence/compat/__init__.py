# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The Android compatibility layer, as far as it honestly goes today.

Nothing in this package starts a container or installs an image. Phase one answers
two questions and nothing more:

- ``probe``: what this kernel and this host can actually give a container, read from
  facts rather than assumed;
- ``config``: the exact container description that would be used, and the exact
  reasons a start is refused (the layer is off by default, the kernel is missing a
  piece, or there is no image yet);
- ``image``: how an image would be fetched, and the fact that it is fetched only
  when the owner of the install says yes, then checked against a hash before it is
  allowed to become the image a container would boot;
- ``runner``: the gates (on, kernel ready, image present and matching) and then the
  two commands, handed to an executor so a test can watch the argv without ever
  starting a container;
- ``waydroid``: the pinned Waydroid images, the check that a pin is still what the
  official channel publishes, and the pipeline that downloads, unpacks and describes
  them — and stops before anything is started.

A plan that cannot run is still worth writing down precisely: it is what makes the
next phase a matter of execution rather than opinion.
"""
from intelligence.compat.config import ContainerError, ContainerSpec, check, render, start_plan
from intelligence.compat.image import ImageError, ImagePlan, download, verify
from intelligence.compat.probe import Capabilities, Facts, inspect, read_facts
from intelligence.compat.runner import ContainerRunner, Result, RunnerError
from intelligence.compat.waydroid import PINNED as WAYDROID_IMAGES
from intelligence.compat.waydroid import WaydroidError
from intelligence.compat.waydroid import part as waydroid_part

__all__ = ["Capabilities", "ContainerError", "ContainerRunner", "ContainerSpec", "Facts",
           "ImageError", "ImagePlan", "Result", "RunnerError", "check", "download", "inspect",
           "read_facts", "render", "start_plan", "verify", "WAYDROID_IMAGES",
           "WaydroidError", "waydroid_part"]
