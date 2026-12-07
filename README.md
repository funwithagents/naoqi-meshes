# naoqi-meshes

Aldebaran's NAO and Pepper meshes, converted to OBJ with PNG textures, published as encrypted archives for [naoqi-viewer](https://github.com/funwithagents/naoqi-viewer)'s `fetch-meshes` command.

> [!IMPORTANT]
> **Unofficial.** naoqi-meshes is an independent project. It is not affiliated with or endorsed by Aldebaran or Maxtronics; NAO and Pepper are their trademarks.
>
> **The meshes are © Aldebaran, licensed under [CC BY-NC-ND 4.0](LICENSE-meshes): non-commercial use only.** This repository's Apache-2.0 license covers its build script, not the meshes.

## Getting the meshes

Use naoqi-viewer:

```
naoqi-viewer fetch-meshes
```

It explains what the meshes are, asks you to type `yes` to read their license, shows it, asks you to type `yes` again to accept it, then downloads each robot's archive from a release of this repository and unlocks it on your machine (`--robot nao` or `--robot pepper` for one robot). The archives are encrypted so that the meshes reach someone only after they accept the license. Aldebaran allows redistribution of the meshes on that condition. Nothing in this repository's git history contains a mesh.

## Why this repository exists

Aldebaran distributes the meshes only through Linux x86_64 installers (`ros-naoqi/nao_meshes_installer`, `ros-naoqi/pepper_meshes_installer`), as Collada (`.dae`) files. MuJoCo can't load Collada, and the installer doesn't run on macOS. This repository runs the installer and the conversion once, so naoqi-viewer's users need neither.

## What a release contains

A release is tagged `r<N>` (`r1`, `r2`, …): the number counts releases of this repository, not robot versions. A release holds the meshes of every robot naoqi-viewer draws, one archive per robot's mesh set, and is never modified once published:

| Robot | Mesh set | From | Visual meshes |
| --- | --- | --- | --- |
| NAO | `V40`, the meshes the NAO V5 URDF uses | `naomeshes-0.6.7-linux-x64-installer.run` | 39 |
| Pepper | `pepper-1.0`, the meshes the Pepper 1.0 URDF uses (the installer's `1.0/`) | `peppermeshes-0.2.0-linux-x64-installer.run` | 47 |

`r1` holds the NAO's only; `r2` both.

| Asset | What |
| --- | --- |
| `naoqi-meshes-<set>-r<N>.zip` | One robot's meshes, ZipCrypto-encrypted |
| `LICENSE` | The CC BY-NC-ND 4.0 text, identical to `ros-naoqi/nao_meshes`'s and `ros-naoqi/pepper_meshes`'s `LICENSE` |
| `SHA256SUMS` | SHA-256 of every archive and of `LICENSE` |

Inside each archive, under `naoqi-meshes-<set>-r<N>/`:

- `manifest.json` (`"format": 1`, with `"release"` and `"mesh_set"`) maps each visual mesh of the robot's URDF, keyed by its path under `<package>/meshes/` (`V40/HeadPitch.dae`, `1.0/HeadPitch.dae`), to its parts. All of them are present. Each part is `{"obj", "texture", "rgba"}`, with exactly one of `texture` (a PNG; the OBJ then has UVs) and `rgba` (a flat color) set.
- `meshes/*.obj`: one OBJ per source mesh and material. Each holds positions, normals and UVs for textured parts, with no `mtllib`. The geometry is in the source DAE's frame and units: apply the URDF's `<visual><origin>` and `scale="0.1 0.1 0.1"` exactly as for the DAE.
- `textures/*.png`, `NOTICE`, `LICENSE`.

Consumers pin a tag and each archive's SHA-256.

## Building a release (maintainer)

Needs [uv](https://docs.astral.sh/uv/), the `zip` command, and either Linux x86_64 or Docker. On macOS the installers run in an arm64 Debian container under QEMU user-mode emulation, because Docker Desktop's Rosetta can't run them.

A release is built one robot at a time, into the same `build/out/`:

```
uv run build.py --release r2 --robot nao
uv run build.py --release r2 --robot pepper
```

For each robot:

1. Downloads Aldebaran's pinned installer and checks its MD5 and SHA-256.
2. Runs it in text mode on your terminal. **You read and accept Aldebaran's license there.** Nothing answers for you. When it asks for the Installation Directory, press Enter to keep the default: that's where `build.py` collects the meshes.
3. Converts the robot's meshes and checks the result: every mesh has parts, every texture exists, and the torso is torso-sized once scaled.
4. Writes the robot's archive and `LICENSE` into `build/out/`, keeps the other robots' archives of the same release there, and rewrites `SHA256SUMS` over all of them.

Each install stays in `build/prefix-<robot>/`, and `--prefix build/prefix-<robot>` rebuilds from it without running the installer again (an install made before Pepper, in `build/prefix/`, is the NAO's: `--prefix build/prefix`). Then publish by hand:

```
gh release create r2 build/out/* --title r2 --notes "NAO and Pepper meshes, CC BY-NC-ND 4.0, non-commercial"
```

and pin `r2` and each archive's SHA-256 in naoqi-viewer (`src/naoqi_viewer/meshes.py`: `RELEASE` and `ARCHIVE_SHA256`). `build/` is git-ignored: never commit anything from it.
