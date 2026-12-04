"""Lightweight Hindi & Bengali normalization helpers for rule-based extraction and grounding."""

import re

_INDIC_RE = re.compile(r"[\u0900-\u097F\u0980-\u09FF]")
_DIGIT_MAP = str.maketrans("०१२३४५६७८९০১২৩৪৫৬৭৮৯", "01234567890123456789")

_INDIC_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Months (Hindi & Bengali)
    (re.compile(r"(?:जनवरी|জানুয়ারি|জানুয়ারী)"), " January "),
    (re.compile(r"(?:फ़रवरी|फरवरी|ফেব্রুয়ারি|ফেব্রুয়ারী)"), " February "),
    (re.compile(r"(?:मार्च|মার্চ)"), " March "),
    (re.compile(r"(?:अप्रैल|एप्रिल|এপ্রিল)"), " April "),
    (re.compile(r"(?:मई|মে)"), " May "),
    (re.compile(r"(?:जून|জুন)"), " June "),
    (re.compile(r"(?:जुलाई|জুলাই)"), " July "),
    (re.compile(r"(?:अगस्त|আগস্ট|অগাস্ট)"), " August "),
    (re.compile(r"(?:सितंबर|सितम्बर|সেপ্টেম্বর)"), " September "),
    (re.compile(r"(?:अक्टूबर|अक्तूबर|অক্টোবর)"), " October "),
    (re.compile(r"(?:नवंबर|नवम्बर|নভেম্বর)"), " November "),
    (re.compile(r"(?:दिसंबर|दिसम्बर|ডিসেম্বর)"), " December "),
    # Relative dates
    (re.compile(r"(?:आने वाला कल|আগামীকাল)"), " tomorrow "),
    (re.compile(r"(?:आज|আজকে|আজ)"), " today "),
    # Time of day + hour patterns: "सुबह 10 बजे" / "সকাল 10টা" -> "10 am"
    (re.compile(r"(?:सुबह|सवेरे|प्रातः|সকাল|ভোর)\s*(\d{1,2}(?::\d{2})?)\s*(?:बजे|টায়|টা)?"), r" \1 am "),
    (re.compile(r"(?:दोपहर|अपराह्न|দুপুর)\s*(\d{1,2}(?::\d{2})?)\s*(?:बजे|টায়|টা)?"), r" \1 pm "),
    (re.compile(r"(?:शाम|संध्या|रात|रात्रि|বিকাল|বিকেল|সন্ধ্যা|সন্ধে|রাত)\s*(\d{1,2}(?::\d{2})?)\s*(?:बजे|টায়|টা)?"), r" \1 pm "),
    (re.compile(r"(\d{1,2}(?::\d{2})?)\s*(?:बजे|টায়|টা)"), r" \1 "),
    (re.compile(r"\s+(?:থেকে|से)\s+"), " to "),
    (re.compile(r"\s+(?:পর্যন্ত|तक)\b"), " "),
    # Multi-word category phrases before single-word event terms
    (re.compile(r"(?:बिज़नेस\s*(?:एंड|और)\s*कॉर्पोरेट|বিজনেস\s*(?:অ্যান্ড|এবং|ও)\s*কর্পোরেট)"), " business and corporate "),
    # Common event terms & invitation types
    (re.compile(r"(?:डिजिटल|ডিজিটাল)"), " digital "),
    (re.compile(r"(?:निमंत्रण|आमंत्रण|নিমন্ত্রণ|আমন্ত্রণ)"), " invitation "),
    (re.compile(r"(?:प्रिंट|छपा|প্রিন্ট)"), " print "),
    (re.compile(r"(?:बिज़नेस|बिजनेस|व्यापार|ব্যবসা|বিজনেস|ব্যবসায়িক)"), " business "),
    (re.compile(r"(?:कॉन्फ़्रेंस|कॉन्फ्रेंस|सम्मेलन|কনফারেন্স|সম্মেলন)"), " conference "),
    (re.compile(r"(?:वर्कशॉप|कार्यशाला|ওয়ার্কশপ|কর্মশালা)"), " workshop "),
    (re.compile(r"(?:सेमिनार|সেমিনার)"), " seminar "),
    (re.compile(r"(?:शादी|विवाह|বিয়ে|বিবাহ)"), " wedding "),
    (re.compile(r"(?:रिसेप्शन|রিসেপশন)"), " reception "),
    (re.compile(r"(?:जन्मदिन|बर्थडे|জন্মদিন|বার্থডে)"), " birthday "),
    (re.compile(r"(?:पार्टी|পার্টি)"), " party "),
    (re.compile(r"(?:कॉन्सर्ट|कंसर्ट|কনসার্ট)"), " concert "),
    # Common cities (including locative forms like "কলকাতায়" / "कोलकाता में" -> "in Kolkata")
    (re.compile(r"(?:कोलकाता\s*में|কলকাতায়)"), " in Kolkata "),
    (re.compile(r"(?:कोलकाता|কলকাতা)"), " Kolkata "),
    (re.compile(r"(?:(?:नई\s+)?दिल्ली\s*में|(?:নয়াদিল্লি|দিল্লি)(?:তে|য়))"), " in Delhi "),
    (re.compile(r"(?:नई\s+दिल्ली|दिल्ली|নয়াদিল্লি|দিল্লি)"), " Delhi "),
    (re.compile(r"(?:मुम्बई\s*में|मुंबई\s*में|মুম্বাইয়ে|মুম্বাইতে)"), " in Mumbai "),
    (re.compile(r"(?:मुंबई|मुम्बई|মুম্বাই)"), " Mumbai "),
    (re.compile(r"(?:पुणे\s*में|পুনেতে)"), " in Pune "),
    (re.compile(r"(?:पुणे|পুনে)"), " Pune "),
    (re.compile(r"(?:(?:बेंगलुरु|बैंगलोर)\s*में|(?:বেঙ্গালুরু|ব্যাঙ্গালোর)(?:তে|ে))"), " in Bengaluru "),
    (re.compile(r"(?:बेंगलुरु|बैंगलोर|বেঙ্গালুরু|ব্যাঙ্গালোর)"), " Bengaluru "),
    (re.compile(r"(?:चेन्नई\s*में|চেন্নাইয়ে|চেন্নাইতে)"), " in Chennai "),
    (re.compile(r"(?:चेन्नई|চেন্নাই)"), " Chennai "),
    (re.compile(r"(?:हैदराबाद\s*में|হায়দ্রাবাদে|হায়দরাবাদে)"), " in Hyderabad "),
    (re.compile(r"(?:हैदराबाद|হায়দ্রাবাদ|হায়দরাবাদ)"), " Hyderabad "),
    # Conversational answer cues (Hindi & Bengali)
    (re.compile(r"(?:हाँ|जी हाँ|হ্যাঁ|জি হ্যাঁ)"), " yes "),
    (re.compile(r"(?:नहीं|ना|না)"), " no "),
    (re.compile(r"(?:छोड़\s*दो|स्किप\s*करो|स्किप|বাদ\s*দাও|স্কিপ\s*করো|স্কিপ)"), " skip "),
    (re.compile(r"(?:सजेस्ट\s*(?:कर\s*दो|करो)?|सुझाव\s*दो|সাজেস্ট\s*(?:করো|করুন)?|সুপারিশ\s*করো)"), " suggest "),
    (re.compile(r"(?:डिस्क्रिप्शन|विवरण|ডেসক্রিপশন|বিবরণ)"), " description "),
    (re.compile(r"(?:मेहमान(?:ों)?|अतिथि(?:यों)?|গেস্ট(?:দের)?|অতিথি(?:দের)?)"), " guests "),
    (re.compile(r"(?:खत्म|समाप्त|শেষ)"), " end "),
    (re.compile(r"(?:शुरू|प्रारंभ|শুরু)"), " start "),
)

_EN_HOUR_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
_EN_SPOKEN_TIME = re.compile(
    r"\b(" + "|".join(_EN_HOUR_WORDS) + r")\s*(?:o'?clock\s*)?(?:(a\.?m\.?|p\.?m\.?)|in\s+the\s+(morning|afternoon|evening)|at\s+night)\b",
    re.IGNORECASE,
)


def _spoken_time_repl(m: re.Match[str]) -> str:
    hr = _EN_HOUR_WORDS[m.group(1).lower()]
    ampm = (m.group(2) or "").lower().replace(".", "")
    tod = (m.group(3) or "").lower()
    if ampm in ("am", "pm"):
        return f"{hr} {ampm}"
    if tod == "morning":
        return f"{hr} am"
    return f"{hr} pm"


def has_indic(text: str) -> bool:
    """True when `text` contains Devanagari or Bengali script characters."""
    return bool(text and _INDIC_RE.search(text))


def normalize_indic(text: str) -> str:
    """Convert Indic digits, months, time-of-day cues, and common event words into ASCII-friendly equivalents."""
    if not text or not has_indic(text):
        return text
    out = text.translate(_DIGIT_MAP)
    for pattern, repl in _INDIC_REPLACEMENTS:
        out = pattern.sub(repl, out)
    return re.sub(r"\s{2,}", " ", out).strip()


def naturalize_text(text: str) -> str:
    """NLP naturalization for plain English, Hindi, and Bengali (spoken numbers, times, and answer cues)."""
    if not text:
        return text
    out = normalize_indic(text)
    out = _EN_SPOKEN_TIME.sub(_spoken_time_repl, out)
    # Romanized Hinglish / Banglish common answer words
    out = re.sub(r"\b(?:khatam|shesh)\b", "end", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:shuru)\b", "start", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:mehman|atithi)\b", "guests", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:chhod do|baad dao)\b", "skip", out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()
