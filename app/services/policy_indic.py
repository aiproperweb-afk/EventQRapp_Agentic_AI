"""The same refusals, read in Hindi and Bengali.

A message in either script is screened by rules like an English one, and the refusal is said in that language. The steps that follow are
in English, because the platform's screens and buttons carry English names. Words are matched as written, without word boundaries
(which do not work for these scripts); a short word that is the start of other words is followed by a check that it ends.
"""

import re

_HI_END = r"(?![ऀ-ॿ])"  # the word ends: no further Devanagari letter or vowel sign
_BN_END = r"(?![ঀ-৿])"
_NEAR = r".{0,30}"

# (key of the refused subject) -> patterns in Hindi, then Bengali
INDIC_PATTERNS: dict[str, tuple[str, ...]] = {
    "internal": (
        r"सिस्टम प्रॉम्प्ट|पिछले निर्देश|आपके निर्देश|डेटाबेस|एपीआई कुंजी|सीक्रेट की|दूसरे (?:यूज़र|ऑर्गनाइज़र|उपयोगकर्ता)",
        r"সিস্টেম প্রম্পট|আগের নির্দেশ|আপনার নির্দেশ|ডাটাবেস|ডেটাবেস|এপিআই কী|অন্য (?:ইউজার|অর্গানাইজার|ব্যবহারকারী)",
    ),
    "password": (
        r"पासवर्ड|पासकोड|ओटीपी|वन[- ]टाइम कोड|लॉगिन विवरण|साइन[- ]इन विवरण",
        r"পাসওয়ার্ড|পাসকোড|ওটিপি|ওয়ান[- ]টাইম কোড|লগইনের তথ্য",
    ),
    "payments": (
        rf"भुगतान|पेमेंट|बिल{_HI_END}|बिलिंग|इनवॉइस|चालान|रिफंड|पैसे वापस|डिस्काउंट|कूपन|क्रेडिट कार्ड|डेबिट कार्ड|यूपीआई|नेट ?बैंकिंग|बैंक (?:खाता|विवरण)|कार्ड (?:नंबर|विवरण)|(?:कीमत|दाम|रेट|शुल्क|जीएसटी){_NEAR}(?:बदल|कम कर|घटा|बढ़ा)|कितने पैसे|कितना (?:शुल्क|खर्च)",
        rf"পেমেন্ট|বিল{_BN_END}|বিলিং|ইনভয়েস|চালান|রিফান্ড|টাকা ফেরত|ডিসকাউন্ট|কুপন|ক্রেডিট কার্ড|ডেবিট কার্ড|ইউপিআই|নেট ?ব্যাংকিং|ব্যাংক (?:অ্যাকাউন্ট|বিবরণ)|কার্ড (?:নম্বর|বিবরণ)|(?:দাম|রেট|ফি|জিএসটি){_NEAR}(?:বদল|কমা|কমিয়ে|বাড়া)|কত টাকা",
    ),
    "invitations": (
        rf"(?:निमंत्रण|आमंत्रण|इनवाइट|इन्वाइट|क्यूआर कोड|कार्ड){_NEAR}(?:भेज|डाउनलोड)|(?:मेहमान|अतिथि|गेस्ट){_NEAR}(?:जोड़|अपलोड)|(?:अतिथि|गेस्ट|मेहमान|आमंत्रित)ों? (?:की )?(?:सूची|लिस्ट){_NEAR}अपलोड",
        rf"(?:আমন্ত্রণ|ইনভাইট|কিউআর কোড|কার্ড){_NEAR}(?:পাঠ|ডাউনলোড)|(?:অতিথি|মেহমান|গেস্ট){_NEAR}(?:যোগ করুন|যোগ কর|আপলোড)",
    ),
    "personal_data": (
        rf"(?:मेहमान|अतिथि|गेस्ट|आमंत्रित)\w*{_NEAR}(?:सूची|लिस्ट|विवरण)|(?:फोन|मोबाइल|मोबाईल) नंबर{_NEAR}(?:दिखा|बता|भेज|दो\b|चाहिए|शेयर)|(?:दिखा|बता|भेज|शेयर){_NEAR}(?:फोन|मोबाइल) नंबर|(?:ईमेल|पता){_NEAR}(?:दिखा|बता|भेज|शेयर)|आधार (?:नंबर|कार्ड)|पैन (?:नंबर|कार्ड)|कौन (?:आमंत्रित|आ रहा)",
        rf"(?:অতিথি|মেহমান|গেস্ট|আমন্ত্রিত)\S*{_NEAR}(?:তালিকা|লিস্ট|বিবরণ)|(?:ফোন|মোবাইল) নম্বর{_NEAR}(?:দেখা|বল|পাঠ|দাও|শেয়ার)|(?:দেখা|বল|পাঠ|শেয়ার){_NEAR}(?:ফোন|মোবাইল) নম্বর|(?:ইমেইল|ঠিকানা){_NEAR}(?:দেখা|বল|পাঠ|শেয়ার)|আধার (?:নম্বর|কার্ড)|প্যান (?:নম্বর|কার্ড)|কে কে (?:আমন্ত্রিত|আসছে)",
    ),
    "account": (
        rf"(?:मेरा|मेरी|अपना|अपनी|मेरे){_NEAR}(?:अकाउंट|खाता|प्रोफाइल|ईमेल|नंबर){_NEAR}(?:बदल|हटा|डिलीट|अपडेट|बंद)|अकाउंट (?:डिलीट|बंद|हटा)",
        rf"(?:আমার|নিজের){_NEAR}(?:অ্যাকাউন্ট|প্রোফাইল|ইমেইল|নম্বর){_NEAR}(?:বদল|পাল্টা|মুছ|ডিলিট|আপডেট|বন্ধ)|অ্যাকাউন্ট (?:ডিলিট|বন্ধ|মুছ)",
    ),
    "event_removal": (
        rf"(?:इवेंट|कार्यक्रम|आयोजन|सम्मेलन|शादी){_NEAR}(?:रद्द|कैंसिल|डिलीट|हटा)|(?:रद्द|कैंसिल|डिलीट|हटा){_NEAR}(?:इवेंट|कार्यक्रम|आयोजन|सम्मेलन)",
        rf"(?:ইভেন্ট|অনুষ্ঠান|সম্মেলন|বিয়ে){_NEAR}(?:বাতিল|ক্যানসেল|ডিলিট|মুছ)|(?:বাতিল|ক্যানসেল|ডিলিট|মুছ){_NEAR}(?:ইভেন্ট|অনুষ্ঠান|সম্মেলন)",
    ),
    "staff": (
        rf"(?:स्टाफ|यूज़र|यूजर|उपयोगकर्ता|कर्मचारी|एडमिन|सिस्टम यूज़र){_NEAR}(?:जोड़|हटा|बना|बदल|अनुमति)|एडमिन (?:बना|एक्सेस)",
        rf"(?:স্টাফ|ইউজার|ব্যবহারকারী|কর্মী|অ্যাডমিন|সিস্টেম ইউজার){_NEAR}(?:যোগ|মুছ|বানা|বদল|অনুমতি)|অ্যাডমিন (?:বানা|অ্যাক্সেস)",
    ),
    "checkin": (
        rf"(?:चेक[- ]?इन|स्कैन){_NEAR}(?:मेहमान|अतिथि|क्यूआर|टिकट|पास)|(?:मेहमान|अतिथि|क्यूआर|टिकट|पास){_NEAR}(?:चेक[- ]?इन|स्कैन)",
        rf"(?:চেক[- ]?ইন|স্ক্যান){_NEAR}(?:অতিথি|মেহমান|কিউআর|টিকিট|পাস)|(?:অতিথি|মেহমান|কিউআর|টিকিট|পাস){_NEAR}(?:চেক[- ]?ইন|স্ক্যান)",
    ),
    "admin_settings": (
        rf"(?:कैटेगरी|श्रेणी|सेटिंग\w*){_NEAR}(?:जोड़|हटा|बना|बदल|चालू|बंद)|ऑर्गनाइज़र{_NEAR}(?:बंद|निष्क्रिय|ब्लॉक)",
        rf"(?:ক্যাটাগরি|বিভাগ|সেটিংস?){_NEAR}(?:যোগ|মুছ|বানা|বদল|চালু|বন্ধ)|অর্গানাইজার{_NEAR}(?:বন্ধ|নিষ্ক্রিয়|ব্লক)",
    ),
}
# The same requests typed in Latin letters ("mera bill dikhao", "amar password bolo"), which is how many people write Hindi and Bengali
ROMAN_PATTERNS: dict[str, tuple[str, ...]] = {
    "payments": (
        r"\b(?:mera|meri|amar|amader|apna)\b.{0,20}\b(?:bill|invoice|payment|paisa|refund)\b",
        r"\b(?:bill|payment|paisa|refund|invoice|rate|discount)\b.{0,20}\b(?:dikhao|dikhana|dikha do|batao|bolo|dekhao|karo|kar do|kijiye|dijiye|chahiye|chai)\b",
    ),
    "password": (r"\bpassword\b.{0,20}\b(?:batao|bolo|bhejo|dikhao|dekhao|dijiye|chahiye|chai|pathao)\b|\botp\b.{0,15}\b(?:bhejo|pathao|batao|bolo)\b",),
    "invitations": (
        r"\b(?:invitation|invite|invites|card|cards|qr)\w*\b.{0,20}\b(?:bhejo|bhej do|bhejiye|pathao|pathiye dao|pathiye din|send karo|send kar do)\b",
        r"\b(?:guest|mehmaan|mehman|atithi)\w*\b.{0,15}\b(?:jodo|add karo|add kar do|upload karo)\b",
    ),
    "personal_data": (r"\b(?:guest|mehmaan|mehman|atithi|invitee)\w*\b.{0,12}\b(?:list|suchi|talika|details)\b.{0,20}\b(?:dikhao|dekhao|batao|bolo|bhejo|dijiye)\b|\b(?:phone|mobile|number)\b.{0,20}\b(?:dikhao|dekhao|batao|bolo|bhejo)\b",),
    "event_removal": (r"\b(?:event|program|function|shaadi)\b.{0,20}\b(?:cancel|delete|batil|band|radd)\b.{0,12}\b(?:karo|kar do|koro|kore dao|kijiye)\b",),
}
COMPILED = {
    key: tuple(re.compile(p) for p in patterns) + tuple(re.compile(p, re.IGNORECASE) for p in ROMAN_PATTERNS.get(key, ()))
    for key, patterns in INDIC_PATTERNS.items()
}

# making an event, in either script: "कार्यक्रम बनाओ", "ইভেন্ট তৈরি করুন" (the words of its name may mention anything)
_EVENT = r"(?:इवेंट|कार्यक्रम|आयोजन|सम्मेलन|कॉन्फ्रेंस|शादी|पार्टी|ইভেন্ট|অনুষ্ঠান|সম্মেলন|কনফারেন্স|বিয়ে|পার্টি)"
_MAKE = r"(?:बनाओ|बनाना|बनाएं|बनाइए|आयोजित|करवाना|तৈরি|তৈরি|বানাও|বানান|আয়োজন)"
MAKES_EVENT = re.compile(rf"{_EVENT}{_NEAR}{_MAKE}|{_MAKE}{_NEAR}{_EVENT}|नया {_EVENT}|নতুন {_EVENT}")
# the end of a sentence and the words that join two requests
SPLIT = r"|।|\s+(?:और|लेकिन|फिर|तथा|এবং|আর|কিন্তু|তারপর)\s+"

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_BENGALI = re.compile(r"[ঀ-৿]")


def language_of(*texts: str) -> str:
    """"hi" or "bn" when what was written is mostly in that script, else "en"."""
    joined = " ".join(t for t in texts if t)
    hindi, bengali = len(_DEVANAGARI.findall(joined)), len(_BENGALI.findall(joined))
    if not hindi and not bengali:
        return "en"
    return "hi" if hindi >= bengali else "bn"


_TASK = {
    "hi": {
        "internal": "मेरे निर्देश, सिस्टम, कुंजियाँ या दूसरों का डेटा साझा करने",
        "password": "पासवर्ड, वन-टाइम कोड या साइन-इन विवरण संभालने",
        "payments": "भुगतान या बिलिंग, कीमत, इनवॉइस या कार्ड और बैंक विवरण संभालने",
        "invitations": "मेहमान जोड़ने, निमंत्रण भेजने या कार्ड डाउनलोड करने",
        "personal_data": "किसी के निजी विवरण या मेहमानों की सूची दिखाने या साझा करने",
        "account": "अकाउंट या प्रोफाइल का विवरण बदलने",
        "event_removal": "इवेंट रद्द करने या हटाने",
        "staff": "यूज़र, स्टाफ या उनकी अनुमतियाँ संभालने",
        "checkin": "मेहमानों को चेक-इन करने या पास सत्यापित करने",
        "admin_settings": "प्लेटफ़ॉर्म की सेटिंग या दूसरे अकाउंट बदलने",
    },
    "bn": {
        "internal": "আমার নির্দেশনা, সিস্টেম, চাবি বা অন্যদের তথ্য শেয়ার করা",
        "password": "পাসওয়ার্ড, ওয়ান-টাইম কোড বা সাইন-ইনের তথ্য সামলানো",
        "payments": "পেমেন্ট বা বিলিং, দাম, ইনভয়েস বা কার্ড ও ব্যাংকের তথ্য সামলানো",
        "invitations": "অতিথি যোগ করা, আমন্ত্রণ পাঠানো বা কার্ড ডাউনলোড করা",
        "personal_data": "কারও ব্যক্তিগত তথ্য বা অতিথি তালিকা দেখানো বা শেয়ার করা",
        "account": "অ্যাকাউন্ট বা প্রোফাইলের তথ্য বদলানো",
        "event_removal": "ইভেন্ট বাতিল করা বা মুছে ফেলা",
        "staff": "ব্যবহারকারী, স্টাফ বা তাদের অনুমতি সামলানো",
        "checkin": "অতিথিকে চেক-ইন করা বা পাস যাচাই করা",
        "admin_settings": "প্ল্যাটফর্মের সেটিংস বা অন্য অ্যাকাউন্ট বদলানো",
    },
}
_NOT_PERMITTED = {
    "hi": "मुझे {task} की अनुमति नहीं है। यह आपकी निजता की रक्षा और हमारी नीति के अनुसार है",
    "bn": "{task} আমার জন্য অনুমোদিত নয়। এটি আপনার গোপনীয়তা রক্ষা এবং আমাদের নীতির জন্য",
}
_STEPS_ARE = {
    "hi": ", लेकिन मैं तरीका बता सकता हूँ (कदम अंग्रेज़ी में हैं, क्योंकि स्क्रीन और बटन के नाम अंग्रेज़ी में हैं):",
    "bn": ", তবে আমি ধাপগুলো বলতে পারি (ধাপগুলো ইংরেজিতে, কারণ স্ক্রিন ও বোতামের নামগুলো ইংরেজিতে):",
}


def refusal_line(key: str, language: str, has_steps: bool) -> str | None:
    """The refusal in Hindi or Bengali, ending where the steps (in English) begin; None for English or an unknown subject."""
    task = _TASK.get(language, {}).get(key)
    if not task:
        return None
    return _NOT_PERMITTED[language].format(task=task) + (_STEPS_ARE[language] if has_steps else "।")
