import unittest
import os
import sys
import tempfile
import types
from unittest.mock import patch
from agents.contract_agent import ContractAgent


class ContractMatchingTests(unittest.TestCase):
    def setUp(self):
        self.agent = ContractAgent("/tmp")

    def test_short_name_does_not_match_inside_another_word(self):
        self.agent._extract = lambda path: "ALIMENTATION GENERALE 12345678"
        result = self.agent.analyze("fake.pdf", "Ali", "12345678")
        self.assertEqual(result["status"], "needs_review")

    def test_full_name_and_id_match_as_separate_tokens(self):
        self.agent._extract = lambda path: "Contrat de location — Ali Ben Salah — CIN 12345678"
        result = self.agent.analyze("fake.pdf", "Ali Ben Salah", "12345678")
        self.assertEqual(result["status"], "matched")

    def test_id_substring_inside_a_longer_number_does_not_match(self):
        self.agent._extract = lambda path: "Ali Ben Salah CIN 99123456780"
        result = self.agent.analyze("fake.pdf", "Ali Ben Salah", "12345678")
        self.assertEqual(result["status"], "needs_review")

    def test_scanned_pdf_falls_back_to_ocr_when_text_layer_is_empty(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF is not installed")
        with tempfile.TemporaryDirectory() as folder:
            pdf_path = os.path.join(folder, "scan.pdf")
            doc = fitz.open()
            doc.new_page()
            doc.save(pdf_path)
            doc.close()
            fake_tesseract = types.SimpleNamespace(image_to_string=lambda image, lang: "OCR recovered text")
            with patch.dict(sys.modules, {"pytesseract": fake_tesseract}):
                self.assertEqual(self.agent._extract(pdf_path), "OCR recovered text")


if __name__ == "__main__":
    unittest.main()
