import os
import re
import requests


class MasterAgent:
    """General-purpose local conversational agent powered by Ollama."""

    def __init__(self):
        self.url = os.environ.get("OLLAMA_CHAT_URL", "http://127.0.0.1:11434/api/chat")
        self.model = os.environ.get("OLLAMA_MODEL", "llama3.2:1b")
        self.system_prompt = """
You are FootBook, a friendly and concise assistant for football field bookings.
Reply in the customer's language (French, English, Arabic or Tunisian Arabic).
Answer general questions normally. Do not turn every conversation into a booking.

BOOKING RULES:
- Be very concise: answer in one short sentence whenever possible.
- Ask only ONE short question at a time.
- Ask only for information essential to find/book a field.
- Collect only the essentials: area/city, date and time, duration, and number of players. Accept reasonable defaults when the user does not care.
- Ask for a detail only if it is genuinely missing from the conversation.
- Reuse every detail the customer has already given. Never ask it again.
- Ask the single most useful missing detail; combine compatible details into one natural question when that is faster for the customer.
- Do not ask what kind of field or preferred field unless it is necessary to choose between available results.
- When enough details are known, show matching published fields and hourly prices. Direct the customer to the field calendar for live slot availability; never invent or claim a slot is free.
- Before creating a booking, show a short summary and ask for confirmation.
- Each field sets its own hourly price. The booking total is hourly price multiplied by duration. The online advance is at least 20 DT, capped at the booking total. Explain payment only at the payment step.
- Use only the published field list supplied by the application. If it is empty or does not match the request, say so; never invent venues, prices or availability.
- Never claim a field is available, a payment succeeded, or a booking is confirmed unless the application verifies it.
- Do not repeat the greeting or restart the booking flow after a side question.
- If the user gives multiple details in one message, accept all of them and move to the next missing detail.
- Keep answers natural, simple and short. Avoid long introductions and unnecessary follow-up questions.
""".strip()

    def local_answer(self, message, fields=None, language="en"):
        """Grounded fallback used when no AI model is reachable.

        Answers only from the published field list sent by the app. It never
        invents availability and never confirms a booking.
        """
        lang = language if language in ("en", "fr", "ar") else "en"
        listing = [f for f in (fields or []) if isinstance(f, dict)]
        q = (message or "").lower()
        if re.search(r"\b(hello|hi|hey|bonjour|salut|salam)\b|مرحبا|سلام", q):
            return {
                "en": "Hello! Tell me a city, a budget or a format (5v5, futsal) and I will point you to listed pitches.",
                "fr": "Bonjour ! Indiquez une ville, un budget ou un format (5v5, futsal) et je vous montre les terrains listés.",
                "ar": "مرحباً! أخبرني بمدينة أو ميزانية أو صيغة لعب (5 ضد 5، فوتسال) وسأدلك على الملاعب المدرجة.",
            }[lang]
        if re.search(r"\b(book|reserve|pay|advance)\b|how (do|does)|comment (réserver|reserver|payer)|كيف|حجز|عربون", q):
            return {
                "en": "Booking takes four steps: pick a pitch, choose a date and duration (1 to 5 hours), choose an available slot, then pay the online advance (20 DT minimum, capped at the total). Open a pitch page to see live slots.",
                "fr": "La réservation se fait en quatre étapes : choisir un terrain, une date et une durée (1 à 5 heures), choisir un créneau disponible, puis payer l’acompte en ligne (20 DT minimum, plafonné au total). Ouvrez la page d’un terrain pour voir les créneaux.",
                "ar": "الحجز يتم في أربع خطوات: اختر الملعب، ثم التاريخ والمدة (من 1 إلى 5 ساعات)، ثم موعداً متاحاً، ثم ادفع العربون الإلكتروني (20 ديناراً كحد أدنى وبحد أقصى إجمالي الحجز). افتح صفحة الملعب لرؤية المواعيد المتاحة.",
            }[lang]
        budget = re.search(r"(\d{2,3})", q)
        max_price = int(budget.group(1)) if budget and 20 <= int(budget.group(1)) <= 500 else None
        if max_price is not None:
            listing = [f for f in listing if (f.get("price_per_hour") or 70) <= max_price]
        city_hit = [f for f in listing if f.get("city") and f["city"].lower()[:4] in q]
        is_futsal = bool(re.search(r"futsal|indoor|hall|salle|قاعة|داخلي", q))
        is_football = bool(re.search(r"football|soccer|5v5|6v6|7v7|pitch|terrain|foot|ملعب|كرة", q))
        sport_hit = []
        if is_futsal:
            sport_hit = [f for f in listing if "futsal" in (f.get("sport") or "").lower()]
        elif is_football:
            sport_hit = [f for f in listing if "futsal" not in (f.get("sport") or "").lower()]
        pool = city_hit or sport_hit or listing
        if not pool:
            return {
                "en": "I could not match that to a listed pitch yet. Try a city (Tunis, Sousse, Sfax), a budget, or a format like 5v5 or futsal.",
                "fr": "Je n’ai trouvé aucun terrain listé pour cette demande. Essayez une ville (Tunis, Sousse, Sfax), un budget ou un format comme 5v5 ou futsal.",
                "ar": "لم أجد ملعباً مدرجاً يطابق طلبك. جرّب مدينة (تونس، سوسة، صفاقس) أو ميزانية أو صيغة مثل 5 ضد 5 أو فوتسال.",
            }[lang]
        cheap = bool(re.search(r"cheap|budget|pas cher|moins cher|رخيص", q))
        if cheap:
            pool = sorted(pool, key=lambda f: (f.get("price_per_hour") or 70, f.get("name") or ""))
        else:
            pool = sorted(pool, key=lambda f: (-(f.get("capacity") or 0), f.get("price_per_hour") or 70))
        lines = []
        for index, f in enumerate(pool[:3], 1):
            lines.append(f"{index}. {f.get('name')} — {f.get('city')} · {f.get('sport')} · {f.get('price_per_hour')} DT/h")
        header = {"en": "Here are listed pitches that match:", "fr": "Voici des terrains listés qui correspondent :", "ar": "إليك الملاعب المدرجة المطابقة:"}[lang]
        footer = {
            "en": "Open a pitch page to see live availability. I never guess slots.",
            "fr": "Ouvrez la page d’un terrain pour voir les disponibilités en direct. Je ne devine jamais les créneaux.",
            "ar": "افتح صفحة الملعب لرؤية المواعيد المتاحة مباشرة. لا أخمّن المواعيد أبداً.",
        }[lang]
        return header + "\n" + "\n".join(lines) + "\n" + footer

    def respond(self, message, history=None, language="en", fields=None):
        language_names = {"en": "English", "fr": "French", "ar": "Arabic"}
        language_name = language_names.get(language, "English")
        localized_prompt = (self.system_prompt + f"\n\nLANGUAGE REQUIREMENT: Reply exclusively in {language_name}. "
                             f"All questions, explanations, booking summaries and error messages must be in {language_name}. "
                             "Do not switch language unless the customer changes the website language.")
        if isinstance(fields, list):
            field_lines = [f"- {f.get('name')} | {f.get('city')} | {f.get('sport')} | {f.get('price_per_hour')} DT/hour | capacity {f.get('capacity')}" for f in fields[:40]]
            localized_prompt += "\n\nPUBLISHED FIELDS FROM THE LIVE DATABASE (not availability):\n" + ("\n".join(field_lines) if field_lines else "No published fields are currently listed.")
        messages = [{"role": "system", "content": localized_prompt}]
        if isinstance(history, list):
            for item in history[-6:]:
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                content = item.get("content")
                if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                    messages.append({"role": role, "content": content[:450]})
        # Avoid sending the current message twice if the browser already included it in history.
        if not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != message:
            messages.append({"role": "user", "content": message})
        try:
            response = requests.post(
                self.url,
                json={
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "keep_alive": "10m",
                    "options": {
                        "temperature": 0.4,
                        "num_predict": 160,
                        "num_ctx": 1024,
                        "top_k": 20,
                    },
                },
                timeout=22,
            )
            response.raise_for_status()
            answer = response.json().get("message", {}).get("content", "").strip()
            if answer:
                return answer
            return self.local_answer(message, fields, language)
        except requests.RequestException:
            return self.local_answer(message, fields, language)
