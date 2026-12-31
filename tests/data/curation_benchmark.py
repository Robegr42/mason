"""Run with python -m tests.data.curation_benchmark. Synthetic reference only."""
from importlib.metadata import version
import json
import platform

from mason.data import PdfExtractor, render_document_txt
from tests.data.test_pdf_structure import _ops, build_pdf, make_source


def distance(left, right):
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        prev, row = row, [i]
        for j, b in enumerate(right, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j-1] + (a != b)))
    return row[-1]


def legacy_cases():
    return {
        "numbered_titles": ([[(20, 275, f"Artículo {i}"), (20, 170, "Texto")]
                             for i in range(1, 4)],
                            "Artículo 1 Texto Artículo 2 Texto Artículo 3 Texto"),
        "compound": ([[(215, 180, "teórico-"), (20, 164, "práctico")]], "teórico-práctico"),
        "word_break": ([[(215, 180, "recupera-"), (20, 164, "ción")]], "recuperación"),
        "duplicate_layer": ([[(20, 180, "Texto"), (20, 180, "Texto")]], "Texto"),
        "bilingual": ([[(20, 180, "Hola"), (20, 130, "Hello")]], "Hola Hello"),
    }


def benchmark():
    cases = legacy_cases()
    result = {}
    for mode in ("layout", "structure"):
        extractor = PdfExtractor(layout=True, structure=mode == "structure")
        errors = {}
        for name, (pages, expected) in cases.items():
            raw = build_pdf([{"content": _ops(*lines)} for lines in pages])
            doc = extractor.extract(make_source(raw)).document
            actual = " ".join(render_document_txt(doc).text.split()) if doc else ""
            errors[name] = {"characters": distance(expected, actual),
                            "words": distance(expected.split(), actual.split())}
        result[mode] = {
            "cer": sum(row["characters"] for row in errors.values()) /
                   sum(len(text) for _, text in cases.values()),
            "wer": sum(row["words"] for row in errors.values()) /
                   sum(len(text.split()) for _, text in cases.values()),
            "edits": errors,
        }
    return {"dataset": "synthetic-1", "python": platform.python_version(),
            "machine": platform.machine(), "pypdf": version("pypdf"), "results": result}


if __name__ == "__main__":
    report = benchmark()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(int(report["results"]["structure"]["cer"] != 0))
