from dataclasses import replace
from unittest import TestCase

from mason.contracts import exact_text_sha256
from mason.data.fragments import regions, shared
from tests.data.similarity_benchmark import Sample


class FragmentTests(TestCase):
    def test_intervals_and_protections(self):
        refrain = "Cantemos todos juntos"
        passage = "\n".join(("Árbol 🌱 de mi infancia", "«La cita es común»", "a = b + c + d",
                             "def method():", "Artículo 3 del convenio", refrain, refrain))
        sample = Sample({"one": passage})
        doc = next(iter(sample.docs.values()))
        lines, truncated = regions(doc)
        self.assertFalse(truncated)
        self.assertEqual([p[0]["protection"] for p in lines.values()],
                         ["review", "quote", "formula", "code", "legal", "refrain"])
        for line, positions in lines.items():
            for p in positions:
                self.assertEqual(p["block_id"], doc.leaves()[0].block_id)
                self.assertEqual(passage[p["start"]:p["end"]], line)
                self.assertEqual(p["sha256"], exact_text_sha256(line))
        self.assertEqual(len(lines[refrain]), 2)
        self.assertTrue(regions(doc, limit=1)[1])
        self.assertEqual(shared(lines, lines, limit=2)[1], 6)

    def test_verse_is_never_an_editorial_removal(self):
        from types import SimpleNamespace
        sample = Sample({"poem": "En un lugar del bosque"})
        block = next(iter(sample.docs.values())).blocks[0]
        lines, _ = regions(SimpleNamespace(blocks=(replace(block, kind="verse"),)))
        self.assertEqual(lines[block.text][0]["protection"], "verse")
