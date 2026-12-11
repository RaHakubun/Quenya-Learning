#!/usr/bin/env python3
"""Check local page references, bilingual data, and optionally build output."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from generate_lesson_assets import read_lesson_source

ROOT = Path(__file__).resolve().parents[2]


class Page(HTMLParser):
    def __init__(self, path: Path):
        super().__init__()
        self.ids: Counter[str] = Counter()
        self.references: list[tuple[int, str]] = []
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name == "id" and value:
                self.ids[value] += 1
            elif name in ("href", "src") and value:
                self.references.append((self.getpos()[0], value))


def page_paths(root: Path) -> list[Path]:
    web = root / "quenya-web"
    return [root / "index.html", *sorted(web.glob("*.html")), *sorted((web / "lessons").glob("*.html"))]


def verify_pages(root: Path) -> None:
    pages = {path: Page(path) for path in page_paths(root)}
    errors = []
    count = 0
    for path, page in pages.items():
        relative = path.relative_to(root)
        for id_, occurrences in page.ids.items():
            if occurrences > 1:
                errors.append(f"{relative}: ID #{id_} 重复 {occurrences} 次")
        for line, ref in page.references:
            url = urlsplit(ref)
            if url.scheme or url.netloc:
                continue
            count += 1
            target = (path.parent / unquote(url.path)).resolve() if url.path else path
            if not target.is_file():
                errors.append(f"{relative}:{line}: 文件不存在：{ref}")
            elif url.fragment and target in pages and unquote(url.fragment) not in pages[target].ids:
                errors.append(f"{relative}:{line}: 锚点不存在：{ref}")
    if errors:
        raise ValueError("\n".join(errors))
    print(f"已核对 {len(pages)} 个页面、{count} 处本地引用，锚点有效且 ID 唯一。")


def verify_units(root: Path) -> None:
    paths = sorted((root / "quenya-web/data/lessons").glob("lesson-*-units-zh.json"))
    for path in paths:
        en = read_lesson_source(path.with_name(path.name.replace("-zh.json", "-en.json")))
        zh = read_lesson_source(path)
        for section in sorted(en.keys() | zh.keys()):
            en_units, zh_units = en.get(section), zh.get(section)
            if not isinstance(en_units, list) or not isinstance(zh_units, list) or len(en_units) != len(zh_units):
                raise ValueError(f"{path}: {section} 的中英文段数不一致")
    print(f"已核对 {len(paths)} 课中英文分段数量。")


def artifact_hashes(root: Path) -> dict[Path, bytes]:
    data = root / "quenya-web/data"
    return {
        path.relative_to(root): hashlib.sha256(path.read_bytes()).digest()
        for path in [*page_paths(root), *data.rglob("*.json")]
    }


def verify_rebuild(root: Path) -> None:
    before = artifact_hashes(root)
    with TemporaryDirectory(prefix="quenya-build-") as folder:
        copy = Path(folder)
        for path in [root / "index.html", *root.glob("*.rtf")]:
            shutil.copyfile(path, copy / path.name)
        web = copy / "quenya-web"
        shutil.copytree(root / "quenya-web", web, ignore=shutil.ignore_patterns("__pycache__"))
        result = subprocess.run(
            [sys.executable, str(web / "scripts/build_content.py")],
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip())
        after = artifact_hashes(copy)
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    if changed:
        raise ValueError("重建产物有差异：\n" + "\n".join(map(str, changed)))
    print(f"临时副本重建后，{len(before)} 份 HTML 和 JSON 逐字节一致。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="另在临时副本重建并比对产物")
    args = parser.parse_args()
    try:
        verify_pages(ROOT)
        verify_units(ROOT)
        if args.rebuild:
            verify_rebuild(ROOT)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
