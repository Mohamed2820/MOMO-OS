"""The Android compatibility layer, as far as it honestly goes today.

Nothing in this package starts a container or installs an image. Phase one answers
two questions and nothing more:

- ``probe``: what this kernel and this host can actually give a container, read from
  facts rather than assumed;
- ``config``: the exact container description that would be used, and the exact
  reasons a start is refused (the layer is off by default, the kernel is missing a
  piece, or there is no image yet).

A plan that cannot run is still worth writing down precisely: it is what makes the
next phase a matter of execution rather than opinion.
"""
from intelligence.compat.config import ContainerError, ContainerSpec, check, render, start_plan
from intelligence.compat.probe import Capabilities, Facts, inspect, read_facts

__all__ = ["Capabilities", "ContainerError", "ContainerSpec", "Facts", "check", "inspect",
           "read_facts", "render", "start_plan"]
