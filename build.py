"""Build a naoqi-meshes release: Aldebaran's robot meshes as OBJ + PNG, one encrypted zip per robot.

Run by the maintainer, in a terminal, once per robot into the same build/out/:

    uv run build.py --release r2 --robot nao
    uv run build.py --release r2 --robot pepper

1. Gets the robot's pinned Aldebaran installer (or --installer PATH) and checks its hashes.
2. Runs it in text mode on your terminal: you read and accept Aldebaran's license there.
   On Linux x86_64 it runs natively; elsewhere (macOS) in an arm64 Debian container under
   QEMU user-mode emulation (Docker Desktop's Rosetta can't run this installer).
3. Converts the robot's URDF visual meshes (Collada: 39 for the NAO, 47 for the Pepper) to OBJ
   parts with PNG textures or flat colors.
4. Writes manifest.json, NOTICE and LICENSE, zips them with the password, and writes SHA256SUMS
   over every archive of the release in build/out/ and the LICENSE.

Each robot's install is kept in build/prefix-<robot>: `--prefix build/prefix-nao` reuses it
without running the installer again. Publishing is by hand: `gh release create r2 build/out/*`.
"""

import argparse
import hashlib
import io
import json
import platform
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import collada
import numpy as np
import trimesh
from PIL import Image

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"

# The CC BY-NC-ND 4.0 text, identical byte for byte in ros-naoqi/nao_meshes and pepper_meshes.
LICENSE_SHA256 = "993af1e3328c63ad28770c756d6133fcf2f76d5e48c4a0bf6720057b3d872310"

# The same constant as naoqi-viewer's meshes.py: a gate, not a secret.
PASSWORD = "naoqi-meshes:cc-by-nc-nd-4.0:accepted"

# debian:bookworm-slim (multi-arch index), for running the installer under QEMU.
DEBIAN_IMAGE = "debian:bookworm-slim@sha256:7c7b2c966bc9ee8cedfeef67e0e279108992c77681fa595db4a9d65c06ccc587"

URDF_SCALE = 0.1  # <mesh scale="0.1 0.1 0.1"> on every visual, both robots

_ARMS = ("ShoulderPitch", "ShoulderRoll", "ElbowRoll", "WristYaw")


@dataclass(frozen=True)
class Robot:
    """A robot's meshes: Aldebaran's pinned installer, its license, and the URDF's visuals."""

    installer_name: str
    installer_url: str
    installer_md5: str
    installer_sha256: str
    license_url: str
    # The installer's meshes/ subfolder these come from, which the manifest keys start with.
    source_folder: str
    # The mesh set's name in the archive's: naoqi-meshes-<mesh_set>-r<N>.
    mesh_set: str
    # Every <visual> mesh of the robot's URDF, relative to <package>/meshes/.
    visual_meshes: tuple[str, ...]
    torso_bounds: tuple[float, float]  # m, each side of the torso once scaled
    name: str


ROBOTS: dict[str, Robot] = {
    "nao": Robot(
        name="NAO",
        installer_name="naomeshes-0.6.7-linux-x64-installer.run",
        installer_url=(
            "https://github.com/ros-naoqi/nao_meshes_installer/raw/"
            "f2bf5251b232551f992c73740b128684ba3fe328/naomeshes-0.6.7-linux-x64-installer.run"
        ),
        installer_md5="5f897a3328f217bae6c0ed2a934e524c",
        installer_sha256="15baf4609b9efca07bcc6195d9bbdcc8cc31905a50835aed5386a3afcb45ff59",
        license_url=(
            "https://raw.githubusercontent.com/ros-naoqi/nao_meshes/"
            "7c5b9f3a880fe38552459214157dcf1969812f4c/LICENSE"
        ),
        # The meshes the NAO V5 URDF uses (ros-naoqi/nao_robot,
        # nao_description/urdf/naoV50_generated_urdf/nao.urdf).
        source_folder="V40",
        mesh_set="V40",
        visual_meshes=tuple(
            f"V40/{m}.dae"
            for m in (
                "HeadYaw", "HeadPitch",
                "LHipYawPitch", "LHipRoll", "LHipPitch", "LKneePitch", "LAnklePitch", "LAnkleRoll",
                "RHipYawPitch", "RHipRoll", "RHipPitch", "RKneePitch", "RAnklePitch", "RAnkleRoll",
                "Torso",
                *(f"L{a}" for a in _ARMS), *(f"R{a}" for a in _ARMS),
                *(f"{s}Finger{f}{k}" for s in "LR" for f in (1, 2) for k in (1, 2, 3)),
                *(f"{s}Thumb{k}" for s in "LR" for k in (1, 2)),
            )
        ),
        torso_bounds=(0.05, 0.30),
    ),
    "pepper": Robot(
        name="Pepper",
        installer_name="peppermeshes-0.2.0-linux-x64-installer.run",
        installer_url=(
            "https://github.com/ros-naoqi/pepper_meshes_installer/raw/"
            "bd833d96b78f874cbf958d8634b8f38284b7da0d/peppermeshes-0.2.0-linux-x64-installer.run"
        ),
        installer_md5="9e78f24b52838e704210881f92c0983d",
        installer_sha256="51c7bd7bcb4f4f4c0d4d4718d57574ceca43fc87c89f44a5649b55c1b21677da",
        license_url=(
            "https://raw.githubusercontent.com/ros-naoqi/pepper_meshes/"
            "07ec616764a4e1d914766cc8077d046479cf4014/LICENSE"
        ),
        # The meshes the Pepper 1.0 URDF uses (ros-naoqi/pepper_robot,
        # pepper_description/urdf/pepper1.0_generated_urdf/pepper.urdf).
        source_folder="1.0",
        mesh_set="pepper-1.0",
        visual_meshes=tuple(
            f"1.0/{m}.dae"
            for m in (
                "HeadYaw", "HeadPitch", "HipRoll", "HipPitch", "KneePitch", "Torso",
                *(f"L{a}" for a in ("ShoulderPitch", "ShoulderRoll", "ElbowYaw", "ElbowRoll", "WristYaw")),
                *(f"R{a}" for a in ("ShoulderPitch", "ShoulderRoll", "ElbowYaw", "ElbowRoll", "WristYaw")),
                *(f"{s}Finger{f}{k}" for s in "LR" for f in (1, 2, 3, 4) for k in (1, 2, 3)),
                *(f"{s}Thumb{k}" for s in "LR" for k in (1, 2)),
                "WheelB", "WheelFL", "WheelFR",
            )
        ),
        torso_bounds=(0.05, 0.50),
    ),
}  # fmt: skip


def archive_name(robot: Robot, release: str) -> str:
    """The archive's stem, which is also its top folder: naoqi-meshes-V40-r2."""
    return f"naoqi-meshes-{robot.mesh_set}-{release}"


class BuildError(Exception):
    pass


def download(url: str) -> bytes:
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def get_installer(robot: Robot, local: Path | None) -> Path:
    data = local.read_bytes() if local else download(robot.installer_url)
    if hashlib.md5(data).hexdigest() != robot.installer_md5:
        raise BuildError("installer MD5 mismatch")
    if hashlib.sha256(data).hexdigest() != robot.installer_sha256:
        raise BuildError("installer SHA-256 mismatch")
    path = BUILD / robot.installer_name
    path.write_bytes(data)
    path.chmod(0o755)
    return path


def run_installer(installer: Path, prefix: Path) -> None:
    """Run the installer in text mode on this terminal; the maintainer accepts its license."""
    if prefix.exists():
        shutil.rmtree(prefix)
    if sys.platform == "linux" and platform.machine() == "x86_64":
        command = [str(installer), "--mode", "text", "--prefix", str(prefix)]
    else:
        if shutil.which("docker") is None:
            raise BuildError(
                "the installer needs Linux x86_64, or Docker to emulate it"
            )
        setup = (
            "set -e; dpkg --add-architecture amd64; apt-get update -qq >/dev/null; "
            "apt-get install -y -qq --no-install-recommends qemu-user libc6:amd64 >/dev/null; "
            f"qemu-x86_64 /work/{installer.name} --mode text --prefix /work/{prefix.name}"
        )
        command = [
            "docker", "run", "--rm", "-it", "--platform", "linux/arm64",
            "-v", f"{BUILD}:/work", DEBIAN_IMAGE, "sh", "-c", setup,
        ]  # fmt: skip
    print(
        "running Aldebaran's installer: read its license and accept it to continue.\n"
        "When it asks for the Installation Directory, press Enter to keep its default:\n"
        "the default is where build.py collects the meshes.\n"
    )
    subprocess.run(command, check=True)
    if not (prefix / "meshes").is_dir():
        raise BuildError(
            f"the installer left no meshes/ in {prefix}: not accepted, or installed "
            "elsewhere (keep the default Installation Directory)"
        )


def _material(mesh: trimesh.Trimesh) -> tuple[Image.Image | None, list[float]]:
    """A part's texture image (with UVs) or its flat RGBA."""
    visual = mesh.visual
    if isinstance(visual, trimesh.visual.TextureVisuals):
        material = visual.material
        if isinstance(material, trimesh.visual.material.PBRMaterial):
            material = material.to_simple()
        image = getattr(material, "image", None)
        if (
            image is not None
            and visual.uv is not None
            and len(visual.uv) == len(mesh.vertices)
        ):
            return image, [1.0, 1.0, 1.0, 1.0]
        color = np.asarray(material.main_color, dtype=float)
    else:
        color = np.asarray(visual.main_color, dtype=float)
    return None, [round(float(c) / 255, 4) for c in color[:4]]


def write_obj(path: Path, meshes: list[trimesh.Trimesh], textured: bool) -> None:
    """Positions, normals and (textured) UVs; no mtllib: materials live in the manifest."""
    lines: list[str] = []
    faces: list[str] = []
    offset = 1
    for mesh in meshes:
        lines += [f"v {x:.7g} {y:.7g} {z:.7g}" for x, y, z in mesh.vertices]
        lines += [f"vn {x:.6g} {y:.6g} {z:.6g}" for x, y, z in mesh.vertex_normals]
        if textured:
            lines += [f"vt {u:.7g} {v:.7g}" for u, v in mesh.visual.uv]  # type: ignore[union-attr]
        for face in mesh.faces + offset:
            a, b, c = (int(i) for i in face)
            faces.append(
                f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}"
                if textured
                else f"f {a}//{a} {b}//{b} {c}//{c}"
            )
        offset += len(mesh.vertices)
    path.write_text("\n".join(lines + faces) + "\n")


def convert(
    robot: Robot, prefix: Path, folder: Path
) -> dict[str, list[dict[str, object]]]:
    (folder / "meshes").mkdir(parents=True)
    (folder / "textures").mkdir()
    manifest: dict[str, list[dict[str, object]]] = {}
    for name in robot.visual_meshes:
        path = prefix / "meshes" / name
        # The DAEs reach the installer's texture/ folder with ../ paths, which trimesh's
        # default resolver refuses: the install prefix is ours, so allow them.
        resolver = trimesh.resolvers.FilePathResolver(path, allow_anywhere=True)
        scene = trimesh.load(path, force="scene", resolver=resolver)
        groups: dict[
            tuple[object, ...],
            tuple[Image.Image | None, list[float], list[trimesh.Trimesh]],
        ] = {}
        for mesh in scene.dump(concatenate=False):
            if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
                continue
            image, rgba = _material(mesh)
            key: tuple[object, ...] = (
                ("texture", id(image)) if image is not None else ("rgba", *rgba)
            )
            groups.setdefault(key, (image, rgba, []))[2].append(mesh)
        if not groups:
            raise BuildError(f"{name}: no geometry")
        images = [image.path for image in collada.Collada(str(path)).images]
        if images and all(image is None for image, _, _ in groups.values()):
            raise BuildError(
                f"{name} references {images}, but no texture could be loaded"
            )
        stem = Path(name).stem
        parts: list[dict[str, object]] = []
        for index, (image, rgba, meshes) in enumerate(groups.values()):
            obj = f"meshes/{stem}_{index}.obj"
            write_obj(folder / obj, meshes, textured=image is not None)
            if image is not None:
                png = io.BytesIO()
                image.convert(
                    "RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB"
                ).save(png, "PNG")
                texture = (
                    f"textures/{hashlib.sha256(png.getvalue()).hexdigest()[:16]}.png"
                )
                (folder / texture).write_bytes(png.getvalue())
                parts.append({"obj": obj, "texture": texture, "rgba": None})
            else:
                parts.append({"obj": obj, "texture": None, "rgba": rgba})
        manifest[name] = parts
        print(f"  {name}: {len(parts)} part(s)")
    return manifest


def check(
    robot: Robot,
    prefix: Path,
    folder: Path,
    manifest: dict[str, list[dict[str, object]]],
) -> None:
    missing = [m for m in robot.visual_meshes if not manifest.get(m)]
    if missing:
        raise BuildError(f"meshes without parts: {missing}")
    for parts in manifest.values():
        for part in parts:
            if part["texture"] and not (folder / str(part["texture"])).is_file():
                raise BuildError(f"missing texture {part['texture']}")
    torso_path = prefix / "meshes" / robot.source_folder / "Torso.dae"
    torso = trimesh.load(torso_path, force="scene").dump(concatenate=True)
    size = (torso.bounds[1] - torso.bounds[0]) * URDF_SCALE
    low, high = robot.torso_bounds
    if not all(low <= s <= high for s in size):
        raise BuildError(
            f"Torso is {size} m once scaled by {URDF_SCALE}: a unit mix-up?"
        )
    print(f"  Torso, scaled: {np.round(size, 3)} m")


def package(
    robot: Robot,
    release: str,
    out: Path,
    manifest: dict[str, list[dict[str, object]]],
    folder: Path,
) -> None:
    license_text = download(robot.license_url)
    if hashlib.sha256(license_text).hexdigest() != LICENSE_SHA256:
        raise BuildError("license text SHA-256 mismatch")
    (folder / "LICENSE").write_bytes(license_text)
    (folder / "manifest.json").write_text(
        json.dumps(
            {
                "format": 1,
                "release": release,
                "mesh_set": robot.mesh_set,
                "source": {
                    "installer": robot.installer_name,
                    "installer_sha256": robot.installer_sha256,
                },
                "meshes": manifest,
            },
            indent=2,
        )
        + "\n"
    )
    (folder / "NOTICE").write_text(
        f"{robot.name} meshes © Aldebaran, licensed under Creative Commons\n"
        "Attribution-NonCommercial-NoDerivatives 4.0 International (CC BY-NC-ND 4.0), see LICENSE.\n"
        "NON-COMMERCIAL use only.\n\n"
        f"Converted to OBJ and PNG, unchanged otherwise, from Aldebaran's {robot.installer_name}\n"
        f"(SHA-256 {robot.installer_sha256}), distributed by {robot.installer_url.split('/raw/')[0].removeprefix('https://github.com/')}.\n"
    )
    archive = out / f"{archive_name(robot, release)}.zip"
    if archive.exists():
        archive.unlink()
    subprocess.run(
        ["zip", "-q", "-r", "-X", "-e", "-P", PASSWORD, str(archive), folder.name],
        cwd=folder.parent,
        check=True,
    )
    (out / "LICENSE").write_bytes(license_text)
    # One SHA256SUMS for the release: every robot's archive built into out/, and the license.
    names = sorted(p.name for p in out.glob(f"naoqi-meshes-*-{release}.zip"))
    sums = [
        f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}"
        for n in (*names, "LICENSE")
    ]
    (out / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    print("\n" + "\n".join(sums))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--release", required=True, help="the release tag, r<N>")
    parser.add_argument(
        "--robot",
        choices=sorted(ROBOTS),
        default="nao",
        help="whose meshes to build into the release (default: nao)",
    )
    parser.add_argument(
        "--installer", type=Path, help="a local copy of Aldebaran's installer"
    )
    parser.add_argument(
        "--prefix",
        type=Path,
        help="reuse an existing install instead of running the installer",
    )
    args = parser.parse_args(argv)
    if not (args.release.startswith("r") and args.release[1:].isdigit()):
        parser.error("--release must be r<N>")
    robot = ROBOTS[args.robot]
    try:
        BUILD.mkdir(exist_ok=True)
        if args.prefix:
            prefix = args.prefix.resolve()
        else:
            prefix = BUILD / f"prefix-{args.robot}"
            run_installer(get_installer(robot, args.installer), prefix)
        out = BUILD / "out"
        staging = BUILD / "staging"
        if staging.exists():
            shutil.rmtree(staging)
        # Keep the other robots' archives of this release; drop other releases' assets.
        out.mkdir(exist_ok=True)
        for stale in out.iterdir():
            if not stale.name.endswith(f"-{args.release}.zip"):
                stale.unlink()
        folder = staging / archive_name(robot, args.release)
        print(f"converting the {robot.name} meshes")
        manifest = convert(robot, prefix, folder)
        check(robot, prefix, folder, manifest)
        package(robot, args.release, out, manifest, folder)
        shutil.rmtree(staging)
    except (BuildError, subprocess.CalledProcessError, OSError) as exc:
        print(f"build.py: error: {exc}", file=sys.stderr)
        return 1
    print(f"\nrelease assets in {out}: gh release create {args.release} {out}/*")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
