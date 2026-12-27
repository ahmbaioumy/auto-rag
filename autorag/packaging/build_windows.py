"""Assemble a single offline Windows zip from the clean checkout and CI staging tree."""
from __future__ import annotations

import argparse
import email
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml


def _settings(checkout: Path) -> dict:
    path = checkout / "autorag" / "config" / "package_defaults.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {group: {name: item["default"] for name, item in values.items()} for group, values in document.items()}


def _copy_tree(source: Path, destination: Path, *, ignore_tests: bool = False, left_out: tuple[str, ...] = ()) -> None:
    if not source.is_dir():
        raise FileNotFoundError(source)

    def ignored(folder: str, names: list[str]) -> set[str]:
        excluded = {name for name in names if name == "__pycache__" or name.endswith(".pyc")}
        excluded |= {name for name in names if any(Path(name).match(pattern) for pattern in left_out)}
        if ignore_tests and Path(folder) == source and "tests" in names:
            excluded.add("tests")
        return excluded

    shutil.copytree(source, destination, ignore=ignored)


def _wheel_licence(metadata: email.message.Message) -> str:
    stated = metadata.get("License-Expression") or ""
    if not stated:
        classed = [value.split("::")[-1].strip() for value in metadata.get_all("Classifier", []) if value.startswith("License ::")]
        first = (metadata.get("License") or "").strip().splitlines()
        stated = ", ".join(classed) or (first[0][:120] if first else "")
    return stated or "see the licence files in its dist-info folder"


def _write_parts(work: Path, package_settings: dict) -> None:
    """One line per part: name, version, licence."""
    rows = ["part\tversion\tlicence",
            "Auto-RAG (this program)\t-\tno project licence file in the checkout",
            "Python (python-build-standalone)\tsee autorag/manifests/offline_manifest.json\tPSF-2.0 / MPL-2.0",
            "llama.cpp server\tsee autorag/manifests/offline_manifest.json\tMIT / Apache-2.0, LLVM OpenMP notice",
            "Meaning model paraphrase-multilingual-MiniLM-L12-v2 (ONNX, Qdrant)\tpinned revision\tApache-2.0",
            "htmx\tpinned by scripts/web/fetch_htmx.ps1\t0BSD"]
    packages = work / package_settings["runtime_folder"] / "Lib" / "site-packages"
    for info in sorted(packages.glob("*.dist-info"), key=lambda item: item.name.casefold()):
        metadata = email.message_from_bytes((info / "METADATA").read_bytes())
        rows.append(f"{metadata['Name']}\t{metadata['Version']}\t{_wheel_licence(metadata)}")
    (work / package_settings["parts_file"]).write_text("\n".join(rows) + "\n", encoding="utf-8")


def _write_licence_inventory(work: Path, folder_name: str, package_settings: dict) -> None:
    rows = ["path\tlicence or notice"]
    for path in sorted(work.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(work).as_posix()
        runtime_folder = package_settings["runtime_folder"] + "/"
        server_folder = package_settings["server_folder"] + "/"
        app_folder = package_settings["application_folder"] + "/"
        if relative.casefold().startswith((runtime_folder + "lib/site-packages/").casefold()):
            licence = "Third-party package; see WHEEL_LICENCES.md and bundled package licence files"
        elif "libomp" in relative.casefold() and relative.startswith(server_folder):
            licence = "LLVM runtime notice; see autorag/manifests/LICENCES/llama.cpp.LICENSE-LLVM-OpenMP.txt"
        elif relative.startswith(runtime_folder):
            licence = "PSF-2.0 / MPL-2.0; see autorag/manifests/LICENCES/python-build-standalone.LICENSE.txt"
        elif relative.startswith(server_folder):
            licence = "MIT / Apache-2.0; see autorag/manifests/LICENCES/llama.cpp notices"
        elif relative.startswith(package_settings["meaning_model_folder"] + "/"):
            licence = "Apache-2.0 (meaning model, see the parts list)"
        elif relative.startswith(app_folder + "manifests/LICENCES/"):
            licence = "Licence or notice text identified by this file's name"
        elif relative.startswith(app_folder) or relative.startswith(package_settings["support_folder"] + "/"):
            licence = "Project source; no project licence file was present in the checkout"
        elif relative.endswith(".cmd") or relative.endswith(".txt"):
            licence = "Generated package instruction; no separate licence"
        else:
            licence = "Included with the Python runtime; see autorag/manifests/LICENCES/WHEEL_LICENCES.md"
        rows.append(f"{folder_name}/{relative}\t{licence}")
    rows.append(f"{folder_name}/{package_settings['inventory_file']}\tGenerated licence inventory; no separate licence")
    (work / package_settings["inventory_file"]).write_text("\n".join(rows) + "\n", encoding="utf-8")


def _reject_build_paths(work: Path, roots: tuple[Path, ...]) -> None:
    markers = {text.lower().encode() for root in roots for text in (str(root), root.as_posix(), str(root).replace("\\", "\\\\"))}
    found = [path.relative_to(work).as_posix() for path in sorted(work.rglob("*"))
             if path.is_file() and any(marker in path.read_bytes().lower() for marker in markers)]
    if found:
        raise ValueError(f"Packaged files contain a build-machine path: {', '.join(found[:40])}")


def build_release(checkout: Path, staging: Path, output: Path) -> Path:
    given = (Path(checkout).absolute(), Path(staging).absolute())  # a path may be given in its short Windows form
    checkout, staging, output = Path(checkout).resolve(), Path(staging).resolve(), Path(output).resolve()
    defaults = _settings(checkout)
    runtime = staging / defaults["package"]["runtime_folder"]
    server = staging / defaults["package"]["server_folder"]
    app = checkout / defaults["package"]["application_folder"]
    support = checkout / defaults["package"]["support_folder"]
    strings = defaults["strings"]
    support_config = defaults["package"]["support_config_folder"]
    support_packs = defaults["package"]["support_packs_folder"]
    meaning = staging / defaults["package"]["meaning_model_folder"]
    for required in (meaning, runtime / defaults["package"]["python_executable"], server / defaults["package"]["server_executable"], app / "app_main.py", app / "ui", support / support_config, support / support_packs):
        if not required.exists():
            raise FileNotFoundError(required)
    output.mkdir(parents=True, exist_ok=True)
    output_file = output / defaults["package"]["artifact_name"]
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        work = Path(temporary) / defaults["package"]["folder_name"]
        work.mkdir()
        _copy_tree(runtime, work / defaults["package"]["runtime_folder"], left_out=tuple(defaults["package"]["runtime_left_out"]))
        _copy_tree(meaning, work / defaults["package"]["meaning_model_folder"])
        _copy_tree(server, work / defaults["package"]["server_folder"])
        _copy_tree(app, work / defaults["package"]["application_folder"], ignore_tests=True)
        _copy_tree(support / support_config, work / defaults["package"]["support_folder"] / support_config)
        _copy_tree(support / support_packs, work / defaults["package"]["support_folder"] / support_packs)
        command_values = {**defaults["package"], **defaults["launcher"]}
        (work / defaults["package"]["start_file"]).write_text(strings["start_command"].format(**command_values) + "\n", encoding="utf-8")
        (work / defaults["package"]["stop_file"]).write_text(strings["stop_command"].format(**command_values) + "\n", encoding="utf-8")
        (work / defaults["package"]["readme_file"]).write_text("\n".join(strings["read_me_lines"]) + "\n", encoding="utf-8")
        _write_parts(work, defaults["package"])
        _write_licence_inventory(work, defaults["package"]["folder_name"], defaults["package"])
        _reject_build_paths(work, (checkout, staging, *given))
        archive_temp = Path(temporary) / defaults["package"]["artifact_name"]
        with zipfile.ZipFile(archive_temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(work.rglob("*")):
                if path.is_file():
                    archive.write(path, Path(defaults["package"]["folder_name"]) / path.relative_to(work))
        archive_temp.replace(output_file)
    return output_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args(argv)
    result = build_release(options.checkout, options.staging, options.output)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
