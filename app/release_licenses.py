"""Collect upstream license files for the frozen distribution inventory."""

from __future__ import annotations

import argparse
import importlib.metadata
import re
import shutil
import sys
from pathlib import Path


def inventory(notices: Path) -> dict[str, str]:
    content = notices.read_text(encoding="utf-8")
    table = content.split("## Frozen Python distributions", 1)[1].split("## ", 1)[0]
    return dict(re.findall(r"^\| ([\w][\w.-]*) \| ([^|]+?) \|$", table, re.MULTILINE))


def license_files(distribution: importlib.metadata.Distribution) -> list:
    declared = set(distribution.metadata.get_all("License-File") or ())
    return [
        path for path in distribution.files or ()
        if path.name in declared
        or re.match(
            r"^(licen[cs]e|copying|copyright|(?:third.party.)?notices?|authors)(?:[._-]|$)",
            path.name, re.IGNORECASE,
        )
    ]


def collect_licenses(notices: Path, output: Path | None = None) -> tuple[list[str], list[str]]:
    names = inventory(notices)
    if not names:
        raise ValueError("第三方许可证清单为空")
    missing_packages = []
    missing_files = []
    for name in names:
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            missing_packages.append(name)
            continue
        files = [
            path for path in license_files(distribution)
            if ".." not in path.parts and not path.is_absolute()
            and distribution.locate_file(path).is_file()
        ]
        upstream = notices.parent / "docs" / "licenses" / f"{name}.txt"
        if not files and not upstream.is_file():
            missing_files.append(name)
        if output is not None:
            if upstream.is_file():
                output.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(upstream, output / upstream.name)
            for path in files:
                destination = output / name / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(distribution.locate_file(path), destination)
    return missing_packages, missing_files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("notices", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    packages, files = collect_licenses(args.notices, args.output)
    if packages:
        print("许可证清单中未安装的组件：" + "、".join(packages), file=sys.stderr)
    if files:
        print("安装分发中未找到许可证原文：" + "、".join(files), file=sys.stderr)
    return int(bool(packages or files))


if __name__ == "__main__":
    raise SystemExit(main())
