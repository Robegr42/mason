"""Literal mathematical token extraction from local structured documents."""
import unittest

from mason.data import (DocxExtractor, EpubExtractor, ExtractionState,
                        OdtExtractor, XhtmlExtractor,
                        render_document_txt)
from tests.data.test_html import extract
from tests.data.test_odt import CONTENT, make_zip, odt_parts, source as odt_source
from tests.data.test_structured_archives import DOCX, EPUB, archive, source


class MathMarkupTests(unittest.TestCase):
    def test_xhtml_mathml_tokens_and_unsupported_fraction(self):
        namespace = "http://www.w3.org/1998/Math/MathML"
        result = extract(
            '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            '<p>Before</p><math xmlns="' + namespace + '">'
            '<mi>x</mi><mo>+</mo><mn>2</mn></math></body></html>',
            extractor=XhtmlExtractor())
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        equation = result.document.blocks[-1]
        self.assertEqual((equation.kind, equation.text), ("equation", "x+2"))
        self.assertEqual(equation.attributes["representation"],
                         "mathml_tokens_1")
        self.assertEqual(render_document_txt(result.document).text.count("x+2"), 1)
        unsupported = extract(
            '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            '<p>Before</p><math xmlns="' + namespace + '">'
            '<mfrac><mn>1</mn><mn>2</mn></mfrac></math></body></html>',
            extractor=XhtmlExtractor())
        self.assertTrue(any(diag.code == "HTML_MATH_UNSUPPORTED"
                            for diag in unsupported.diagnostics))
        self.assertNotIn("12", render_document_txt(unsupported.document).text)

    def test_docx_literal_omml_and_unsupported_fraction(self):
        namespace = "http://schemas.openxmlformats.org/officeDocument/2006/math"
        parts = dict(DOCX)
        parts["word/document.xml"] = (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main" xmlns:m="' + namespace + '">'
            '<w:body><w:p><m:oMath><m:r><m:t>x</m:t></m:r>'
            '<m:r><m:t>+2</m:t></m:r></m:oMath></w:p></w:body></w:document>')
        result = DocxExtractor().extract(source(archive(parts)))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual((result.document.blocks[0].kind,
                          result.document.blocks[0].text), ("equation", "x+2"))
        parts["word/document.xml"] = parts["word/document.xml"].replace(
            '<m:r><m:t>x</m:t></m:r><m:r><m:t>+2</m:t></m:r>',
            '<m:f><m:num><m:r><m:t>1</m:t></m:r></m:num></m:f>')
        parts["word/document.xml"] = parts["word/document.xml"].replace(
            '</w:body>', '<w:p><w:r><w:t>Text</w:t></w:r></w:p></w:body>')
        unsupported = DocxExtractor().extract(source(archive(parts)))
        self.assertTrue(any(diag.code == "DOCX_UNSUPPORTED_ELEMENT"
                            for diag in unsupported.diagnostics))

    def test_inline_math_and_epub_xhtml(self):
        markup = ('<math xmlns="http://www.w3.org/1998/Math/MathML">'
                  '<mi>x</mi><mo>+</mo><mn>2</mn></math>')
        html = ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                '<p>Value ' + markup + ' today</p></body></html>')
        result = extract(html, extractor=XhtmlExtractor())
        children = result.document.blocks[0].children
        self.assertEqual([block.kind for block in children],
                         ["inline_text", "math", "inline_text"])
        self.assertEqual(render_document_txt(result.document).text.count("x+2"), 1)
        parts = dict(EPUB)
        parts["OPS/z.xhtml"] = html
        epub = EpubExtractor().extract(source(archive(parts)))
        self.assertEqual(epub.state, ExtractionState.COMPLETE)
        self.assertEqual(render_document_txt(epub.document).text.count("x+2"), 1)

    def test_odt_direct_mathml_tokens_only(self):
        content = CONTENT.replace(
            '</office:text>',
            '<text:p><mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML">'
            '<mml:mi>x</mml:mi><mml:mo>+</mml:mo><mml:mn>2</mml:mn>'
            '</mml:math></text:p></office:text>')
        result = OdtExtractor().extract(odt_source(make_zip(odt_parts(content))))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        equations = [block for block in result.document.blocks
                     if block.kind == "equation"]
        self.assertEqual([(block.text, block.attributes["representation"])
                          for block in equations], [("x+2", "mathml_tokens_1")])
