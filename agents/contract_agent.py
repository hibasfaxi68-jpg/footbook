import os
import re
import tempfile

class ContractAgent:
    """
    Local OCR helper. A 'matched' result means only that OCR text contains
    the submitted owner name and ID. It is NOT proof of legal ownership.
    """
    def __init__(self, upload_root):
        self.upload_root = upload_root

    def _extract(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".pdf":
            try:
                import fitz
                with fitz.open(path) as doc:
                    extracted = "\n".join(page.get_text() for page in doc)
                if extracted.strip():
                    return extracted
            except Exception:
                pass
        try:
            import pytesseract
            from PIL import Image
            if ext == ".pdf":
                import fitz
                text = []
                with fitz.open(path) as doc:
                    for page in doc:
                        pix = page.get_pixmap()
                        temp_path = None
                        try:
                            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as temp:
                                temp_path = temp.name
                            pix.save(temp_path)
                            with Image.open(temp_path) as image:
                                text.append(pytesseract.image_to_string(image, lang="fra+ara"))
                        finally:
                            if temp_path and os.path.exists(temp_path):
                                os.remove(temp_path)
                return "\n".join(text)
            with Image.open(path) as image:
                return pytesseract.image_to_string(image, lang="fra+ara")
        except Exception:
            return ""

    def analyze(self, path, owner_name, national_id, language="en"):
        text = self._extract(path)
        if not text.strip():
            messages = {
                "en": "Text could not be extracted. Install Tesseract and the French/Arabic language packs, or request a manual document review.",
                "fr": "Texte non extrait. Installez Tesseract et les langues fra/ara, ou faites vérifier le document manuellement.",
                "ar": "تعذر استخراج النص. ثبّت Tesseract وحزم اللغتين الفرنسية والعربية، أو اطلب مراجعة المستند يدوياً."
            }
            return {"status": "needs_review", "text": "", "message": messages.get(language, messages["en"])}
        normalized = re.sub(r"\s+", " ", text).casefold()
        name_ok = bool(owner_name and re.search(r"(?<![\w])" + re.escape(re.sub(r"\s+", " ", owner_name).casefold()) + r"(?![\w])", normalized))
        id_ok = bool(national_id and re.search(r"(?<![\w])" + re.escape(national_id) + r"(?![\w])", text))
        if name_ok and id_ok:
            messages = {
                "en": "The name and identity number were found in the contract. This is a preliminary automated match, not official proof of ownership.",
                "fr": "Nom et numéro d'identité retrouvés dans le contrat. Correspondance automatique préliminaire, pas une preuve officielle de propriété.",
                "ar": "تم العثور على الاسم ورقم الهوية في العقد. هذه مطابقة آلية أولية وليست إثباتاً رسمياً للملكية."
            }
            return {"status": "matched", "text": text, "message": messages.get(language, messages["en"])}
        messages = {
            "en": "The name or identity number could not be found with certainty. Additional verification is required.",
            "fr": "Le nom ou le numéro d'identité n'a pas été retrouvé avec certitude. Vérification supplémentaire nécessaire.",
            "ar": "تعذر العثور على الاسم أو رقم الهوية بشكل مؤكد. يلزم إجراء تحقق إضافي."
        }
        return {"status": "needs_review", "text": text, "message": messages.get(language, messages["en"])}
