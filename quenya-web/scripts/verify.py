#!/usr/bin/env python3
"""Check local page references, bilingual data, and optionally build output."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from generate_lesson_assets import STRESS_KEYS, parse_keys_answers, read_lesson_source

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


def matches_key(lesson: int, answer: str, original: str) -> bool:
    if not answer or not answer.strip():
        return False
    if lesson >= 15 or answer == original:
        return answer == original
    # 早期课次可省略原著的引导语和句后解析，但不能从句中截取答案。
    original = original.removeprefix("One possibility: ")
    if not original.startswith(answer):
        return False
    suffix = original[len(answer):]
    return (
        suffix in ("", ".")
        or suffix.startswith(" (")
        or (answer.endswith((".", "!", "?")) and suffix.startswith(" "))
    )


def verify_units(root: Path) -> None:
    lessons = root / "quenya-web/data/lessons"
    keys = read_lesson_source(lessons.parent / "keys.json")
    seen = {}
    errors = []
    for n in range(1, 21):
        path = lessons / f"lesson-{n:02d}-units-zh.json"
        en = read_lesson_source(path.with_name(path.name.replace("-zh.json", "-en.json")))
        zh = read_lesson_source(path)
        for section in sorted(en.keys() | zh.keys()):
            en_units, zh_units = en.get(section), zh.get(section)
            if not isinstance(en_units, list) or not isinstance(zh_units, list) or len(en_units) != len(zh_units):
                raise ValueError(f"{path}: {section} 的中英文段数不一致")
            if section != "exercises":
                for i, unit in enumerate(zh_units, 1):
                    if not re.search("[一-龥]", unit):
                        errors.append(f"第 {n} 课 {section} 第 {i} 段缺中文释义")
        ex = read_lesson_source(lessons / f"lesson-{n:02d}-exercises.json")
        first = ex["part1"]["items"]
        if n == 1:
            if len(first) != len(STRESS_KEYS):
                raise ValueError("第 1 课重音练习应有 A–J 十题")
            for label, item, (before, vowel, after) in zip("ABCDEFGHIJ", first, STRESS_KEYS, strict=True):
                if (item["id"], item["word"], item["answerVowel"]) != (label, before + vowel + after, vowel.lower()):
                    errors.append(f"第 1 课 {label} 重音与 keys.rtf 不符")
            continue
        prompts = [(a, b) for a, b in zip(en["exercises"], zh["exercises"]) if re.match(r"^[A-P]\.", a)]
        answers = parse_keys_answers(keys[str(n)]["html"])
        items = first + ex["part2"]["items"]
        if len(first) != 8 or len(items) != 16 or len(prompts) != 16:
            raise ValueError(f"第 {n} 课练习应有 A–H、I–P 两组题目")
        for label, item, (source, translated) in zip("ABCDEFGHIJKLMNOP", items, prompts):
            prefix = label + ". "
            if item["id"] != label or not source.startswith(prefix) or not translated.startswith(prefix):
                errors.append(f"第 {n} 课 {label} 题号不一致")
            previous = seen.setdefault(translated, n)
            if previous != n:
                errors.append(f"第 {n} 课 {label} 对照题干与第 {previous} 课重复")
            if not matches_key(n, item.get("answerKey", ""), answers.get(label, "")):
                errors.append(f"第 {n} 课 {label} 参考答案与原著不一致")
            if n >= 15 and source != prefix + item["prompt"]:
                errors.append(f"第 {n} 课 {label} 工作台题干与原文不一致")
            if label <= "H":
                stem = re.split(r" [\[(]", source)[0].strip()
                if not translated.startswith(stem) or not item["prompt"].startswith(stem[len(prefix):]):
                    errors.append(f"第 {n} 课 {label} 昆雅题干与原文不一致")
                if (n == 2 or n >= 15) and not re.search("[一-龥]", item.get("answerKeyZh", "")):
                    errors.append(f"第 {n} 课 {label} 缺中文参考译文")
            elif not re.search("[一-龥]", translated):
                errors.append(f"第 {n} 课 {label} 缺中文题干")
            if n >= 15 and not re.search("[一-龥]", item.get("answerZh", "")):
                errors.append(f"第 {n} 课 {label} 缺中文解析")
    if errors:
        raise ValueError("\n".join(errors))
    print("已核对 20 课中英文分段、重音和翻译练习。")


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
