# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The x86_64 boot image target: pins, overlay, shell sources and the runner.

These tests never boot anything: the QEMU run is recorded in
``docs/evidence/x86_64-boot-2026-12-26/`` and the runner is exercised by hand
with ``python3 board/momo/x86_64/run_qemu.py``. What is checked here is that
the parts that would make an image wrong are still right.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "board/momo/x86_64"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def builder():
    return load("momo_x86_64_build", TARGET / "build_image.py")


@pytest.fixture(scope="module")
def runner():
    return load("momo_x86_64_run", TARGET / "run_qemu.py")


@pytest.fixture(scope="module")
def pins():
    return json.loads((TARGET / "pins.json").read_text(encoding="utf-8"))


def test_pins_cover_every_input_the_build_reads(pins):
    names = [artifact["name"] for artifact in pins["artifacts"]]
    assert names == ["kernel", "modules", "busybox", "base"]
    assert pins["kernel_release"] in [artifact["filename"] for artifact in pins["artifacts"]
                                      if artifact["name"] == "kernel"][0]


def test_every_pin_is_hashed_and_fetched_over_https(pins):
    for artifact in pins["artifacts"]:
        assert artifact["url"].startswith("https://"), artifact["name"]
        assert len(artifact["sha256"]) == 64, artifact["name"]
        assert artifact["url"].endswith(artifact["filename"]), artifact["name"]


def test_kernel_command_line_boots_the_momo_init(builder):
    assert "init=/sbin/momo-init" in builder.KERNEL_CMDLINE
    assert "root=/dev/sda" in builder.KERNEL_CMDLINE


def test_overlay_scripts_are_executable():
    for relative in ("etc/init.d/S99momo", "usr/bin/momoctl"):
        path = TARGET / "rootfs" / relative
        assert path.is_file(), relative
        assert path.stat().st_mode & 0o111, f"{relative} is not executable"
    init = TARGET / "init" / "momo-init"
    assert init.is_file()
    assert init.stat().st_mode & 0o111


@pytest.mark.parametrize("script", ["init/momo-init", "rootfs/etc/init.d/S99momo", "rootfs/usr/bin/momoctl"])
def test_shell_scripts_parse(script):
    if shutil.which("sh") is None:
        pytest.skip("no POSIX shell to check with")
    result = subprocess.run(["sh", "-n", str(TARGET / script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_init_hands_the_console_to_the_shell_last():
    text = (TARGET / "init" / "momo-init").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert lines[-1] == "exec /usr/bin/momoui"
    assert "/etc/init.d/S99momo start" in text
    assert "modules.load" in text
    assert "vtconsole" in text, "the kernel console would keep drawing over the shell"


def test_modules_load_lists_what_the_builder_copies(builder):
    listed = [line.strip() for line in (TARGET / "rootfs/etc/momo/modules.load").read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.strip().startswith("#")]
    assert listed == [f"momo/{name}" for _, name in builder.MODULES]
    assert len(listed) == len(set(listed))


def test_modules_load_in_dependency_order(builder):
    order = [name for _, name in builder.MODULES]
    assert order.index("drm.ko") < order.index("drm_kms_helper.ko") < order.index("virtio-gpu.ko")
    assert order.index("ttm.ko") < order.index("virtio-gpu.ko")
    assert order.index("cec.ko") < order.index("drm_kms_helper.ko")


def test_build_plan_lists_the_pinned_inputs(tmp_path):
    result = subprocess.run([str(ROOT / "board/momo/x86_64/build_image.py"), "--plan"],
                            capture_output=True, text=True, cwd=str(ROOT))
    assert result.returncode == 0, result.stderr
    assert "kernel" in result.stdout and "sha256=" in result.stdout


def test_fetch_refuses_a_download_that_does_not_match_its_hash(builder, tmp_path):
    source = tmp_path / "artifact.bin"
    source.write_bytes(b"not the pinned bytes")
    artifact = {"filename": "artifact.bin", "url": source.as_uri(), "sha256": "0" * 64}
    with pytest.raises(builder.BuildError):
        builder.fetch(artifact, tmp_path / "cache")


def test_offline_build_says_what_is_missing(builder, tmp_path):
    artifact = {"filename": "missing.bin", "url": "https://example.invalid/missing.bin", "sha256": "0" * 64}
    with pytest.raises(builder.BuildError, match="offline"):
        builder.fetch(artifact, tmp_path / "cache", offline=True)


def test_runner_waits_for_one_marker_per_screen(runner):
    markers = [marker for _, marker, _, _ in runner.SCREENS]
    assert len(markers) == len(set(markers))
    assert "momoui: MOMO UI READY" in markers
    assert all(marker.startswith("momoui: ") for marker in markers)


def test_runner_fails_a_run_with_a_kernel_panic(runner):
    source = Path(runner.__file__).read_text(encoding="utf-8")
    assert "Kernel panic" in source
    assert '"crashed": crashed' in source


def test_atlas_renders_every_string(tmp_path):
    pytest.importorskip("PIL")
    from PIL import features

    if not features.check("raqm"):
        pytest.skip("Pillow was built without Raqm, so Arabic would not join")
    module = load("momo_render_strings", TARGET / "ui" / "render_strings.py")
    manifest = module.build(tmp_path)
    assert set(manifest["boxes"]) == set(module.STRINGS)
    for key, box in manifest["boxes"].items():
        assert box["w"] > 0 and box["h"] > 0, key
    assert (tmp_path / "atlas.bin").stat().st_size == manifest["atlas_width"] * manifest["atlas_height"]
    header = (tmp_path / "atlas.h").read_text(encoding="utf-8")
    assert "momo_texts" in header and "momo_glyphs" in header
