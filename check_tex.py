"""
Быстрая структурная проверка LaTeX-отчётов без компиляции:
баланс окружений, наличие всех \ref, наличие всех включаемых рисунков.

Запуск:  python check_tex.py
"""

import io
import os
import re

REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report")

ENVIRONMENTS = ("document", "figure", "table", "tabular", "itemize",
                "enumerate", "center", "titlepage", "minipage", "equation")


def check(path):
    text = io.open(path, encoding="utf-8").read()
    problems = []

    for env in ENVIRONMENTS:
        begin = len(re.findall(r"\\begin\{%s\}" % env, text))
        end = len(re.findall(r"\\end\{%s\}" % env, text))
        if begin != end:
            problems.append(f"окружение {env}: begin={begin}, end={end}")

    labels = set(re.findall(r"\\label\{([^}]+)\}", text))
    refs = set(re.findall(r"\\ref\{([^}]+)\}", text)) | \
        set(re.findall(r"\\eqref\{([^}]+)\}", text))
    missing = refs - labels
    if missing:
        problems.append(f"ссылки без меток: {sorted(missing)}")
    unused = labels - refs
    if unused:
        problems.append(f"метки без ссылок: {sorted(unused)}")

    graphics = set(re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}",
                             text))
    graphics_path = re.search(r"\\graphicspath\{([^}]*(?:\}\{[^}]*)*)\}", text)
    dirs = []
    if graphics_path:
        dirs = [d.strip("{}") for d in graphics_path.group(1).split("}{")]
    else:
        dirs = [""]
    for name in sorted(graphics):
        found = any(os.path.exists(os.path.join(REPORT_DIR, d, name))
                    for d in dirs)
        if not found:
            problems.append(f"нет файла рисунка: {name} (каталоги {dirs})")

    braces = text.count("{") - text.count("}")
    if braces != 0:
        problems.append(f"дисбаланс фигурных скобок: {braces}")

    return problems


def main():
    ok = True
    for filename in sorted(os.listdir(REPORT_DIR)):
        if not filename.endswith(".tex"):
            continue
        problems = check(os.path.join(REPORT_DIR, filename))
        if problems:
            ok = False
            print(f"{filename}:")
            for problem in problems:
                print("   ", problem)
        else:
            print(f"{filename}: структура корректна")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
