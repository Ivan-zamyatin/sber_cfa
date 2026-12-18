"""Create a local review copy without data feeds, original outputs or Git history."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output" / "echo-review.zip"


def build():
    files = {}
    for pattern in (
        "output/pdf/echo.pdf",
        "output/pdf/presentation.pdf",
        "output/pdf/defense.pdf",
        "src/echo/*.py",
        "report/verify_results.py",
        "report/analysis.py",
        "report/case_checks.py",
        "report/notebook_figures.py",
        "report/figures.py",
        "report/*.tex",
        "report/bibliography.bib",
        "report/README.md",
        "report/Makefile",
        "pyproject.toml",
        "requirements*.lock",
        "Echo_Thoery_updated.md",
        "Echo_Python_updated.md",
        "ALM_literature.md",
        "ALM_hypotheses.md",
        "ALM_plan.md",
        "outputs/research/case/*.csv",
    ):
        matches = sorted(ROOT.glob(pattern))
        if not matches:
            raise FileNotFoundError(pattern)
        for f in matches:
            assert not f.is_symlink()
            files[f.relative_to(ROOT).as_posix()] = f.read_bytes()
    book = json.loads((ROOT / "research.ipynb").read_bytes())
    book["metadata"] = {"language_info": {"name": "python"}}
    for c in book["cells"]:
        c["metadata"] = {}
        if c["cell_type"] == "code" and c["id"] not in {
            "retail-calc",
            "case-core",
            "case-results",
        }:
            c["outputs"] = []
            c["execution_count"] = None
    files["research.ipynb"] = json.dumps(book, ensure_ascii=False, indent=1).encode()
    files["README.md"] = """# Эхо ставок. Материалы для проверки

В output/pdf находятся записка, презентация и четыре резервных слайда.
Для проверки чисел без доступа к репозиторию используйте outputs/research/case
и запустите python report/verify_results.py. Нужен только Python 3.10+.
Описание таблиц находится в report/README.md.

В research.ipynb сохранён код и вывод новых сводных проверок. Остальные
выводы удалены, поэтому контрольная сумма копии отличается от оригинала.
Архив не предназначен для полной пересборки. Для неё требуется рабочий
репозиторий с исходным ноутбуком, данными, историческими результатами,
шрифтами и темой. Выгрузки поставщиков в архив не входят.
""".encode()
    for path, data in files.items():
        if not path.endswith(".pdf"):
            if any(
                x in data
                for x in (b"/Users/", b"chatgpt.com/library", b"PRIVATE KEY-----")
            ):
                raise ValueError(path)
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {path}\n"
        for path, data in sorted(files.items())
    ).encode()
    with ZipFile(OUT, "w", compression=ZIP_DEFLATED) as z:
        for path, data in files.items():
            z.writestr(path, data)
    with ZipFile(OUT) as z:
        assert z.testzip() is None
    print(OUT)


if __name__ == "__main__":
    build()
