"""Collect full installed runtime package notices for the release review."""

import argparse
import json
import re
import subprocess
from importlib import metadata
from pathlib import Path

NOTICE = re.compile(r"^(license|licence|notice|copying|copyright|ofl)(?:[._-]|$)", re.I)


def python_packages(uv):
    requirements = subprocess.check_output(
        [
            str(uv),
            "export",
            "--locked",
            "--offline",
            "--no-dev",
            "--extra",
            "api",
            "--format",
            "requirements-txt",
            "--no-hashes",
            "--no-emit-project",
            "--no-header",
        ],
        text=True,
    )
    for line in requirements.splitlines():
        if not line or line[0].isspace() or line.startswith("#") or "==" not in line:
            continue
        name = line.split("==", 1)[0]
        dist = metadata.distribution(name)
        licence = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        files = {}
        for file in dist.files or ():
            path = dist.locate_file(file)
            if path.is_file() and (NOTICE.match(file.name) or "licenses" in file.parts):
                files[str(file).replace("\\", "/")] = path.read_text(
                    encoding="utf-8", errors="strict"
                )
        yield name, dist.version, licence, files


def frontend_packages():
    root = Path("frontend")
    lock = json.loads((root / "package-lock.json").read_text(encoding="utf-8"))
    for relative, locked in sorted(lock["packages"].items()):
        if not relative or locked.get("dev"):
            continue
        path = root / relative
        package = json.loads((path / "package.json").read_text(encoding="utf-8"))
        assert package["version"] == locked["version"]
        files = {
            file.name: file.read_text(encoding="utf-8", errors="strict")
            for file in sorted(path.iterdir())
            if file.is_file() and NOTICE.match(file.name)
        }
        if package["name"] == "murmurhash-js":
            readme = (path / "README.md").read_text(encoding="utf-8")
            files["README.md (license section)"] = readme[readme.index("## License (MIT)") :]
        if package["name"] == "gsap":
            header = (path / "gsap-core.js").read_text(encoding="utf-8")
            start = header.index("/*!")
            end = header.index("*/", start) + 2
            files["gsap-core.js (copyright and licence header)"] = header[start:end]
        yield package["name"], package["version"], package.get("license"), files


def write_bundle(path, packages):
    inventory = []
    sections = ["SafetyNavigation third-party software notices (installed locked packages)\n"]
    for name, version, licence, files in packages:
        if not files:
            raise ValueError(f"No licence or copyright notice located for {name} {version}")
        inventory.append(
            {"name": name, "version": version, "licence": licence, "files": list(files)}
        )
        sections.append(f"\n{'=' * 72}\n{name} {version}\nDeclared licence: {licence}\n")
        for filename, content in files.items():
            sections.append(f"\n--- {filename} ---\n{content.rstrip()}\n")
    path.write_text("".join(sections), encoding="utf-8")
    return inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uv", default="uv")
    parser.add_argument("--out", type=Path, default=Path("licenses/software"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    python = write_bundle(args.out / "PYTHON-NOTICES.txt", python_packages(args.uv))
    frontend = write_bundle(args.out / "FRONTEND-NOTICES.txt", frontend_packages())
    (args.out / "manifest.json").write_text(
        json.dumps({"python": python, "frontend": frontend}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Collected notices for {len(python)} Python and {len(frontend)} npm package entries.")


if __name__ == "__main__":
    main()
