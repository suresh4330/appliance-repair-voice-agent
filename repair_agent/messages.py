"""Everything the agent says, as fixed text in English and Hindi. FAQ answers are fixed too, in data/faq.json."""

SLOT_NAMES = {
    "en": {"09-11": "9 to 11 am", "11-13": "11 am to 1 pm", "14-16": "2 to 4 pm", "16-18": "4 to 6 pm"},
    "hi": {
        "09-11": "सुबह 9 से 11 बजे", "11-13": "सुबह 11 से दोपहर 1 बजे",
        "14-16": "दोपहर 2 से 4 बजे", "16-18": "शाम 4 से 6 बजे",
    },
}

MESSAGES = {
    "en": {
        "ask_language": "Hello {customer}, this is the appliance repair service. For English, press 1.",
        "greeting": "Hello {customer}, this is the appliance repair service. Your repair visit is tomorrow, {slot}. "
        "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.",
        "menu_again": "Sorry, I did not get a valid choice. "
        "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.",
        "ask_problem": "What is the problem with the appliance?",
        "ask_landmark": "Please tell me a landmark near your home.",
        "ask_slot": "Which time do you prefer tomorrow: 9 to 11 am, 11 am to 1 pm, 2 to 4 pm or 4 to 6 pm?",
        "ask_slot_booked": "Your visit is booked for {slot}. Is this time fine, or do you prefer another one?",
        "suggest_slot": "Would {slot} tomorrow be fine for you?",
        "slot_full": "Sorry, {wanted} is full. I can offer {options}. Which one do you want?",
        "offer_new_time": "All right, I have not confirmed that time. "
        "Do you want another time tomorrow, or should I cancel the visit?",
        "confirmed": "Thank you. Your visit is confirmed for tomorrow, {slot}. Goodbye.",
        "rescheduled": "Thank you. Your visit is moved to {slot} tomorrow. Goodbye.",
        "cancelled": "Your visit is cancelled. Thank you for telling us. Goodbye.",
        "human": "I will pass this to a colleague, who will contact you. Goodbye.",
        "danger": "Please switch the appliance off now, and unplug it only if it is safe to do so. "
        "Do not use it again. I am sending this to a colleague as urgent.",
        "danger_gas": "Do not touch any switch or plug, and do not light a flame. Open the windows if it is safe, "
        "go outside, and call the gas emergency number from there. I am sending this to a colleague as urgent.",
        "do_not_call": "Understood. We will not call you again. Goodbye.",
        "faq_not_found": "I am sorry, that is not in my price list or FAQ. A colleague will answer your question.",
    },
    "hi": {
        "ask_language": "हिंदी के लिए 2 दबाएँ।",
        "greeting": "नमस्ते {customer}, यह अप्लायंस रिपेयर सर्विस है। आपकी रिपेयर विज़िट कल {slot} है। "
        "कल की विज़िट पक्की करने के लिए 1 दबाएँ, रद्द करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।",
        "menu_again": "माफ़ कीजिए, सही विकल्प नहीं मिला। "
        "कल की विज़िट पक्की करने के लिए 1 दबाएँ, रद्द करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।",
        "ask_problem": "उपकरण में क्या समस्या है?",
        "ask_landmark": "कृपया अपने घर के पास की कोई पहचान की जगह बताइए।",
        "ask_slot": "कल कौन सा समय ठीक रहेगा: सुबह 9 से 11, सुबह 11 से 1, दोपहर 2 से 4 या शाम 4 से 6 बजे?",
        "ask_slot_booked": "आपकी विज़िट {slot} के लिए बुक है। क्या यह समय ठीक है, या कोई और समय चाहिए?",
        "suggest_slot": "क्या कल {slot} ठीक रहेगा?",
        "slot_full": "माफ़ कीजिए, {wanted} का समय भरा हुआ है। {options} खाली है। आपको कौन सा समय चाहिए?",
        "offer_new_time": "ठीक है, वह समय पक्का नहीं किया गया है। "
        "क्या आपको कल कोई और समय चाहिए, या विज़िट रद्द कर दी जाए?",
        "confirmed": "धन्यवाद। आपकी विज़िट कल {slot} के लिए पक्की है। नमस्ते।",
        "rescheduled": "धन्यवाद। आपकी विज़िट अब कल {slot} है। नमस्ते।",
        "cancelled": "आपकी विज़िट रद्द कर दी गई है। बताने के लिए धन्यवाद। नमस्ते।",
        "human": "यह बात हमारे एक साथी को भेजी जा रही है। वे आपसे संपर्क करेंगे। नमस्ते।",
        "danger": "कृपया उपकरण को अभी बंद कर दें, और प्लग तभी निकालें जब ऐसा करना सुरक्षित हो। "
        "उसे दोबारा न चलाएँ। यह बात हमारे साथी को तुरंत भेजी जा रही है।",
        "danger_gas": "किसी भी स्विच या प्लग को न छुएँ, और आग न जलाएँ। सुरक्षित हो तो खिड़कियाँ खोल दें, घर से बाहर जाएँ, "
        "और वहाँ से गैस इमरजेंसी नंबर पर कॉल करें। यह बात हमारे साथी को तुरंत भेजी जा रही है।",
        "do_not_call": "ठीक है। हम आपको दोबारा कॉल नहीं करेंगे। नमस्ते।",
        "faq_not_found": "माफ़ कीजिए, यह जानकारी मेरी मूल्य सूची या FAQ में नहीं है। हमारे एक साथी इसका जवाब देंगे।",
    },
}


def text(key: str, language: str | None, **values) -> str:
    """The message in the customer's language, or in both while it is not known. Slot codes become spoken times."""
    if language is None:
        return f"{text(key, 'en', **values)} {text(key, 'hi', **values)}"
    names = SLOT_NAMES[language]
    if "options" in values:
        joiner = " or " if language == "en" else " या "
        values["options"] = joiner.join(names[slot] for slot in values["options"])
    values = {name: names.get(value, value) for name, value in values.items()}
    return MESSAGES[language][key].format(**values)
