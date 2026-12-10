"""Hindi for the device-diagnosis panels, for relationship managers who do not read English.

The diagnosis text is written in English by the agent on each CSP's PC (and by software.py here). Translating it HERE, at
display time, means every agent already in the field shows Hindi at once - no agent update needed. A sentence is matched
exactly, or by a pattern whose variable parts (a program name, a count, a time) are carried over and translated in turn.
Anything not recognised is shown in its original English, never dropped or guessed.

Names of Windows screens and menu items (Device Manager, services.msc, 'Start', ...) are kept in English on purpose: that
is what the person will see on the CSP's screen.
"""
import re

from flask import request
from jinja2 import pass_context

COOKIE = "lang"


def current():
    """'hi' or 'en' - chosen with the toggle in the top bar, remembered in a cookie."""
    try:
        return "hi" if request.cookies.get(COOKIE) == "hi" else "en"
    except RuntimeError:                 # outside a request
        return "en"


@pass_context          # never pre-computed when the template is compiled: the language is per request
def tr(_ctx, text):
    """Jinja filter: the Hindi for `text` when Hindi is chosen, else `text` unchanged."""
    if current() != "hi" or not isinstance(text, str) or not text.strip():
        return text
    return translate(text)


def translate(text):
    text = str(text)
    key = text.strip()
    if key in EXACT:
        return EXACT[key]
    for rx, tpl in _PATTERNS:
        m = rx.fullmatch(key)
        if m:
            return tpl.format(*[translate(g) if g else "" for g in m.groups()])
    return text


# ----------------------------------------------------------------------------------------------- whole sentences
EXACT = {
    # --- device names (also used inside other sentences) ---
    "passbook printer": "पासबुक प्रिंटर", "Passbook printer": "पासबुक प्रिंटर",
    "micro-ATM": "माइक्रो-ATM", "Micro-ATM": "माइक्रो-ATM",
    "fingerprint scanner": "फिंगरप्रिंट स्कैनर", "Fingerprint scanner": "फिंगरप्रिंट स्कैनर",
    "Biometric device (fingerprint scanner)": "बायोमेट्रिक डिवाइस (फिंगरप्रिंट स्कैनर)",
    "GPS dongle": "GPS डोंगल", "scanner": "स्कैनर", "the device": "डिवाइस",
    "micro-ATM software": "माइक्रो-ATM सॉफ्टवेयर", "GPS dongle driver": "GPS डोंगल ड्राइवर",
    "fingerprint scanner software": "फिंगरप्रिंट स्कैनर सॉफ्टवेयर",
    "Micro-ATM software": "माइक्रो-ATM सॉफ्टवेयर", "GPS dongle software": "GPS डोंगल सॉफ्टवेयर",
    "Fingerprint scanner software": "फिंगरप्रिंट स्कैनर सॉफ्टवेयर",
    "the official SBI / Ingenico package": "SBI / Ingenico के आधिकारिक पैकेज",
    "the driver package supplied for the GPS dongle (WCH CH340/CH341)": "GPS डोंगल के लिए दिए गए ड्राइवर पैकेज (WCH CH340/CH341)",
    "the SBI-approved Morpho / IDEMIA L1 RD Service package": "SBI द्वारा मंज़ूर Morpho / IDEMIA L1 RD Service पैकेज",
    "this PC": "यह PC", "never": "कभी नहीं", "no detail": "कोई जानकारी नहीं",
    "Access is denied": "Windows ने अनुमति नहीं दी (Access is denied)",

    # --- page labels ---
    "Symptom": "समस्या क्या दिख रही है", "Likely root cause": "संभावित असली कारण", "Evidence": "सबूत",
    "Affected workflow": "कौन सा काम रुकेगा", "Business impact": "कारोबार पर असर", "Recommended steps": "क्या करें (क्रम से)",
    "Who acts": "कौन करेगा", "Was this right?": "क्या यह सही था?", "Timeline": "कब से",
    "Workaround": "दूसरा रास्ता", "Revenue": "कमाई",
    "Correct": "सही", "Wrong": "गलत", "Not sure": "पक्का नहीं",
    "Notes": "टिप्पणी", "(informational, not faults):": "(सिर्फ़ जानकारी, खराबी नहीं):",
    "What was checked and what could not be": "क्या जाँचा गया और क्या नहीं जाँचा जा सका",
    "Checked on the CSP's PC:": "CSP के PC पर जाँचा गया:",
    "Not checked (needs hardware, vendor access or another integration):":
        "नहीं जाँचा गया (इसके लिए हार्डवेयर, वेंडर की पहुँच या किसी और जुड़ाव की ज़रूरत है):",
    "Last check with no problem found:": "पिछली बार जब कोई समस्या नहीं मिली:", "never recorded": "कभी दर्ज नहीं हुआ",
    "Corrective actions taken on this PC": "इस PC पर किए गए सुधार",
    "Recovery verified": "ठीक होने की पुष्टि हुई", "checked": "जाँचा गया",
    "Issue": "समस्या", "First seen": "पहली बार दिखी", "Resolved": "ठीक हुई", "Occurrence": "कितनी बार", "Not established.": "पता नहीं है।",
    "Confirmed: Windows or the device itself reports this.": "पक्का: यह Windows या खुद डिवाइस बता रहा है।",
    "Likely: the evidence points here, but it is not proven.": "संभावित: सबूत इसी ओर इशारा करते हैं, पर यह साबित नहीं है।",
    "Possible lead only - not confirmed.": "सिर्फ़ एक अंदाज़ा - पक्का नहीं।",
    "confirmed by operations": "ऑपरेशंस टीम ने पुष्टि की है", "assumed - not yet confirmed": "अनुमान - अभी पुष्टि नहीं हुई",
    "how it is used is not known": "इसका इस्तेमाल कैसे होता है, पता नहीं",
    "Operator action required on the CSP's PC.": "CSP के PC पर किसी व्यक्ति को यह काम करना होगा।",
    "No action needed.": "कुछ करने की ज़रूरत नहीं है।",
    "Your answer helps improve the diagnosis rules. It changes nothing on the PC.":
        "आपका जवाब जाँच के नियम सुधारने में मदद करता है। इससे PC पर कुछ नहीं बदलता।",
    "You said:": "आपने कहा:", "You can change it:": "आप इसे बदल सकते हैं:",
    "Disconnected - CSP offline": "संपर्क नहीं - CSP ऑफ़लाइन",
    "last diagnosis before going offline:": "ऑफ़लाइन होने से पहले की आखिरी जाँच:",

    # --- Fleet page ---
    "Fleet": "सभी CSP", "Fleet Overview": "सभी CSP का हाल",
    "Monitor CSP devices, connectivity, and operational issues from one place.":
        "सभी CSP के डिवाइस, कनेक्शन और कामकाज की समस्याएँ एक ही जगह देखें।",
    "Off": "बंद", "Refresh": "ताज़ा करें", "Connectivity": "कनेक्शन",
    "Registered but never reported": "दर्ज है पर कभी रिपोर्ट नहीं किया", "never reported": "ने कभी रिपोर्ट नहीं किया",
    "Total CSPs": "कुल CSP", "Online": "ऑनलाइन", "Stale": "देर से रिपोर्ट", "Offline": "ऑफ़लाइन",
    "Never reported": "कभी रिपोर्ट नहीं किया",
    "Device Health & Operational Issues": "डिवाइस की हालत और कामकाज की समस्याएँ",
    "Live problems on CSPs that are not offline": "जो CSP ऑफ़लाइन नहीं हैं, उनकी अभी चल रही समस्याएँ",
    "Show CSPs with open problems": "जिन CSP में समस्या है, उन्हें दिखाएँ", "clear": "सब ठीक",
    "Printer problems": "प्रिंटर की समस्याएँ", "Micro-ATM problems": "माइक्रो-ATM की समस्याएँ",
    "Biometric problems": "बायोमेट्रिक की समस्याएँ", "GPS problems": "GPS की समस्याएँ",
    "Unverified devices": "पुष्टि न हुए डिवाइस", "Critical / high issues": "अति गंभीर / गंभीर समस्याएँ",
    "Connectivity distribution": "कनेक्शन की स्थिति",
    "No CSP is registered yet. Approve an enrollment or issue an API key to start monitoring.":
        "अभी कोई CSP दर्ज नहीं है। निगरानी शुरू करने के लिए कोई enrollment मंज़ूर करें या API key जारी करें।",
    "How statuses are decided": "स्थिति कैसे तय होती है", "Needs attention": "ध्यान देने की ज़रूरत",
    "Critical / high severity issues": "अति गंभीर / गंभीर समस्याएँ", "Across all devices": "सभी डिवाइस में",
    "CSPs with a live problem": "जिन CSP में अभी समस्या है", "Plugged in, identity not confirmed": "लगा है, पर पहचान पक्की नहीं",
    "Click a row to list the affected CSPs; open a CSP for the evidence and recommended steps.":
        "प्रभावित CSP की सूची के लिए किसी पंक्ति पर क्लिक करें; सबूत और क्या करें, यह देखने के लिए CSP खोलें।",
    "No open device problems on CSPs that are reporting.": "रिपोर्ट कर रहे CSP में डिवाइस की कोई समस्या नहीं है।",
    "CSPs": "CSP", "Search CSPs": "CSP खोजें", "Search by name or code…": "नाम या कोड से खोजें…", "Status": "स्थिति",
    "All statuses": "सभी स्थितियाँ", "Problems only": "सिर्फ़ समस्या वाले", "Filter": "छाँटें", "Clear": "हटाएँ",
    "Export CSV": "CSV डाउनलोड करें", "CSP ID": "CSP कोड", "Name": "नाम", "Last report": "आखिरी रिपोर्ट",
    "Printer status": "प्रिंटर", "Micro-ATM status": "माइक्रो-ATM", "Biometric status": "बायोमेट्रिक", "GPS status": "GPS",
    "Open": "खोलें", "No open problems right now.": "अभी कोई समस्या नहीं है।",
    "No CSP matches this filter.": "इस छँटाई से कोई CSP नहीं मिला।", "No CSP has reported yet.": "अभी तक किसी CSP ने रिपोर्ट नहीं किया।",
    "No results": "कुछ नहीं मिला", "OK": "ठीक", "Problem": "समस्या", "Disconnected": "संपर्क नहीं", "CSP offline": "CSP ऑफ़लाइन",
    "CSP is offline - last reported:": "CSP ऑफ़लाइन है - आखिरी रिपोर्ट:", "Test print:": "टेस्ट प्रिंट:",
    "This CSP's agent is an older version that doesn't report this device yet - update the agent":
        "इस CSP का एजेंट पुराना है, वह यह डिवाइस अभी रिपोर्ट नहीं करता - एजेंट अपडेट करें",
    "Plugged in, but it could not be confirmed to be the right device (a generic entry was picked). Ask the CSP to use Find my device on the agent page.":
        "डिवाइस लगा है, पर पक्का नहीं हो सका कि यह सही डिवाइस है (कोई आम एंट्री चुनी गई थी)। CSP से एजेंट पेज पर Find my device इस्तेमाल करने को कहें।",

    # --- sidebar / top bar (base.html) ---
    "Console": "कंसोल", "Agent Updates": "एजेंट अपडेट", "Software": "सॉफ्टवेयर", "Diagnosis Outcomes": "जाँच के नतीजे",
    "Email Campaigns": "ईमेल कैंपेन", "Device Sales": "डिवाइस बिक्री", "WhatsApp campaigns": "व्हाट्सऐप कैंपेन", "Enrollments": "नए CSP जोड़ना", "API Keys": "API कुंजियाँ", "Audit Log": "ऑडिट लॉग",
    "Monitor": "निगरानी", "Manage": "प्रबंधन", "Logout": "लॉग आउट", "Collapse": "छोटा करें",
    "Operations console": "ऑपरेशंस कंसोल",

    # --- confidence / severity ---
    "confirmed": "पक्का", "likely": "संभावित", "possible": "शायद",
    "critical": "अति गंभीर", "high": "गंभीर", "medium": "मध्यम", "low": "कम",

    # --- state labels (server/diagnosis.py STATE_LABELS) ---
    "Healthy": "ठीक है", "Degraded": "ठीक से काम नहीं कर रहा", "Software issue": "सॉफ्टवेयर की समस्या",
    "Driver issue": "ड्राइवर की समस्या", "Suspected hardware failure": "हार्डवेयर खराब होने का शक",
    "Service unavailable": "सर्विस बंद है", "Diagnosis required": "जाँच ज़रूरी", "Not connected": "जुड़ा नहीं है",
    "Unverified": "पुष्टि नहीं हुई", "Not set up": "सेट अप नहीं",

    # --- software table (server/software.py) ---
    "Up to date": "नया वर्ज़न है", "Out of date": "पुराना वर्ज़न", "Not installed": "इंस्टॉल नहीं है",
    "Version unknown": "वर्ज़न पता नहीं", "Not needed": "ज़रूरत नहीं",
    "Restart the PC after installing, then check this page again.":
        "इंस्टॉल करने के बाद PC रीस्टार्ट करें, फिर यह पेज दोबारा देखें।",
    "Ask the support team for the package if the CSP does not have it.":
        "अगर CSP के पास पैकेज नहीं है तो सपोर्ट टीम से माँगें।",
    "A newer version has been released and this PC still has the old one.":
        "नया वर्ज़न आ चुका है, पर इस PC पर अभी भी पुराना वर्ज़न है।",
    "Close the related program before installing and restart the PC afterwards.":
        "इंस्टॉल करने से पहले उससे जुड़ा प्रोग्राम बंद करें और बाद में PC रीस्टार्ट करें।",
    "Do not change anything in the middle of a customer's transaction.":
        "ग्राहक का लेन-देन चलते समय कुछ भी न बदलें।",

    # --- summaries / verification ---
    "Not set up on this PC": "इस PC पर सेट अप नहीं है",
    "No problem found by the checks listed below": "नीचे दी गई जाँचों में कोई समस्या नहीं मिली",
    "No problem found by the checks below": "नीचे दी गई जाँचों में कोई समस्या नहीं मिली",
    "No problem found, but the device identity is not confirmed (use Find my device)":
        "कोई समस्या नहीं मिली, पर डिवाइस की पहचान पक्की नहीं है (Find my device इस्तेमाल करें)",
    "The diagnosis could not be completed": "जाँच पूरी नहीं हो सकी",
    "Re-checked automatically every 5 minutes; this closes by itself when the cause is fixed.":
        "हर 5 मिनट में अपने-आप दोबारा जाँच होती है; कारण ठीक होते ही यह अपने-आप बंद हो जाएगा।",
    "The earlier problem is gone and the latest checks pass.": "पहले वाली समस्या ठीक हो गई है और ताज़ा जाँचें पास हैं।",

    # --- business impact (agent/impact_map.py) ---
    "Aadhaar-based transactions (AePS): cash withdrawal, balance enquiry, mini-statement":
        "आधार से लेन-देन (AePS): नकद निकासी, बैलेंस जाँच, मिनी-स्टेटमेंट",
    "Aadhaar eKYC / biometric customer authentication": "आधार eKYC / ग्राहक की बायोमेट्रिक पहचान",
    "Card-based cash withdrawal and balance enquiry on the micro-ATM": "माइक्रो-ATM पर कार्ड से नकद निकासी और बैलेंस जाँच",
    "Passbook printing / passbook update": "पासबुक प्रिंट / पासबुक अपडेट",
    "Location capture for the CSP's transactions": "CSP के लेन-देन के लिए लोकेशन दर्ज करना",
    "None known for biometric authentication; card-based services on the micro-ATM are not affected.":
        "बायोमेट्रिक पहचान का कोई दूसरा रास्ता नहीं है; माइक्रो-ATM पर कार्ड वाली सेवाओं पर असर नहीं है।",
    "None known for card-based withdrawals and balance enquiries (Aadhaar-based services do not use the micro-ATM and may still work).":
        "कार्ड से निकासी और बैलेंस जाँच का कोई दूसरा रास्ता नहीं है (आधार वाली सेवाएँ माइक्रो-ATM इस्तेमाल नहीं करतीं, वे शायद चलती रहें)।",
    "Transactions themselves are not stopped; customers can be given a receipt or asked to return to update the passbook.":
        "लेन-देन नहीं रुकते; ग्राहक को रसीद दी जा सकती है या पासबुक अपडेट के लिए बाद में बुलाया जा सकता है।",
    "Not established - the agent has not been told how the CSP application uses the dongle.":
        "पता नहीं - एजेंट को नहीं बताया गया है कि CSP का ऐप्लिकेशन डोंगल को कैसे इस्तेमाल करता है।",
    "Not calculable: no transaction or revenue data is connected to the agent. No figure is estimated.":
        "हिसाब नहीं लगाया जा सकता: एजेंट के पास लेन-देन या कमाई का कोई डेटा नहीं है। कोई अंदाज़ा नहीं लगाया गया।",
    "Likely affected while this device is down (assumed, not yet confirmed by operations).":
        "जब तक यह डिवाइस बंद है, काम पर असर पड़ने की संभावना है (अनुमान, ऑपरेशंस टीम ने अभी पुष्टि नहीं की)।",
    "Affected while this device is down (confirmed by operations).":
        "जब तक यह डिवाइस बंद है, काम पर असर पड़ता है (ऑपरेशंस टीम ने पुष्टि की है)।",
    "Impact not established: how the CSP application uses this device is not known to the agent.":
        "असर पता नहीं: एजेंट को नहीं पता कि CSP का ऐप्लिकेशन इस डिवाइस को कैसे इस्तेमाल करता है।",

    # --- what was / was not checked ---
    "Whether Windows lists the device (present / not present)": "Windows में डिवाइस दिख रहा है या नहीं",
    "Windows device status and error code": "Windows में डिवाइस का स्टेटस और एरर कोड",
    "Driver version and digital signature": "ड्राइवर का वर्ज़न और डिजिटल सिग्नेचर",
    "Vendor / system services (running state and start mode)": "वेंडर / सिस्टम सर्विस (चल रही है या नहीं, और कैसे शुरू होती है)",
    "Windows service-crash events in the last 24 hours": "पिछले 24 घंटों में Windows में सर्विस क्रैश होने के रिकॉर्ड",
    "The scanner's RD service (local status request - never a fingerprint capture)":
        "स्कैनर की RD सर्विस (सिर्फ़ स्टेटस पूछा गया - फिंगरप्रिंट कभी नहीं लिया जाता)",
    "The printer's own error state (paper, jam, door, offline) and its print queue":
        "प्रिंटर का अपना एरर (कागज़, अटका कागज़, ढक्कन, ऑफ़लाइन) और उसकी प्रिंट कतार",
    "Whether the dongle is sending GPS data (read-only)": "डोंगल GPS डेटा भेज रहा है या नहीं (सिर्फ़ पढ़ा गया)",
    "Disconnect history (the agent's own observations)": "डिवाइस कितनी बार निकला-जुड़ा (एजेंट का अपना रिकॉर्ड)",
    "Driver details (the Windows driver query did not answer)": "ड्राइवर की जानकारी (Windows से जवाब नहीं मिला)",
    "Service state (the Windows service query did not answer)": "सर्विस की स्थिति (Windows से जवाब नहीं मिला)",
    "Windows event log (could not be read)": "Windows इवेंट लॉग (पढ़ा नहीं जा सका)",
    "A live fingerprint capture (never done: the agent never collects biometric data)":
        "असली फिंगरप्रिंट लेना (कभी नहीं किया जाता: एजेंट बायोमेट्रिक डेटा नहीं लेता)",
    "The banking application's own connection to the scanner (needs the application's logs or an API)":
        "बैंकिंग ऐप्लिकेशन का स्कैनर से कनेक्शन (इसके लिए ऐप्लिकेशन के लॉग या API चाहिए)",
    "A transaction-level self-test of the micro-ATM (needs the vendor's SDK or diagnostic tool; a live financial transaction is never used as a test)":
        "माइक्रो-ATM का लेन-देन वाला सेल्फ़-टेस्ट (इसके लिए वेंडर का SDK या टूल चाहिए; असली पैसों का लेन-देन कभी टेस्ट के लिए नहीं किया जाता)",
    "Device error codes and logs held by the vendor's software (vendor-specific, not exposed to the agent)":
        "वेंडर सॉफ्टवेयर में रखे डिवाइस के एरर कोड और लॉग (एजेंट को नहीं दिखते)",
    "Print quality or alignment on the passbook (only a once-a-day test page is sent)":
        "पासबुक पर प्रिंट की क्वालिटी या सही जगह छपना (दिन में सिर्फ़ एक टेस्ट पेज भेजा जाता है)",
    "Location accuracy / satellite fix quality as used by the CSP application":
        "CSP ऐप्लिकेशन में लोकेशन कितनी सही है / सैटेलाइट सिग्नल की क्वालिटी",
    "How the CSP application uses the GPS dongle (not known to the agent)":
        "CSP ऐप्लिकेशन GPS डोंगल को कैसे इस्तेमाल करता है (एजेंट को पता नहीं)",

    # --- Device Manager error causes (agent CM_CODES) ---
    "Windows reports the device is not configured correctly (driver set-up is incomplete).":
        "Windows बता रहा है कि डिवाइस ठीक से सेट नहीं है (ड्राइवर पूरा इंस्टॉल नहीं हुआ)।",
    "The driver may be corrupted, or the PC is low on memory.": "ड्राइवर खराब हो सकता है, या PC में मेमोरी कम है।",
    "Windows cannot start the device - usually a faulty or incompatible driver; the device itself is a less likely cause.":
        "Windows डिवाइस चालू नहीं कर पा रहा - आमतौर पर ड्राइवर खराब या गलत होता है; डिवाइस खुद खराब होने की संभावना कम है।",
    "Windows cannot find enough free resources for the device (a conflict with another device).":
        "Windows को डिवाइस के लिए खाली संसाधन नहीं मिल रहे (किसी और डिवाइस से टकराव)।",
    "The device will not work properly until the PC is restarted.": "PC रीस्टार्ट होने तक डिवाइस ठीक से काम नहीं करेगा।",
    "The device's drivers need to be reinstalled.": "डिवाइस का ड्राइवर दोबारा इंस्टॉल करना होगा।",
    "Windows has a damaged configuration record (registry) for this device.": "Windows में इस डिवाइस की सेटिंग (रजिस्ट्री) खराब है।",
    "The device has been DISABLED in Windows (a configuration setting, not a fault).":
        "Windows में डिवाइस बंद (DISABLED) किया गया है (यह एक सेटिंग है, खराबी नहीं)।",
    "Windows says the device is not working properly or does not have all its drivers installed.":
        "Windows कह रहा है कि डिवाइस ठीक से काम नहीं कर रहा या उसके सारे ड्राइवर इंस्टॉल नहीं हैं।",
    "No driver is installed for this device.": "इस डिवाइस का कोई ड्राइवर इंस्टॉल नहीं है।",
    "Windows cannot load the driver this device needs.": "Windows इस डिवाइस का ज़रूरी ड्राइवर नहीं चला पा रहा।",
    "The device's driver service is disabled in Windows.": "Windows में इस डिवाइस की ड्राइवर सर्विस बंद की गई है।",
    "The device's driver failed while starting.": "डिवाइस का ड्राइवर चालू होते समय फ़ेल हो गया।",
    "The device's driver is corrupted or missing.": "डिवाइस का ड्राइवर खराब है या है ही नहीं।",
    "The driver's registry information is missing or damaged.": "ड्राइवर की रजिस्ट्री जानकारी गायब या खराब है।",
    "Windows loaded the driver but cannot find the device itself - the device or its connection may be faulty.":
        "Windows ने ड्राइवर चला दिया पर डिवाइस नहीं मिल रहा - डिवाइस या उसका कनेक्शन खराब हो सकता है।",
    "Windows stopped the device because the DEVICE REPORTED A PROBLEM to it (a hardware, firmware or USB power fault is the usual cause).":
        "Windows ने डिवाइस बंद कर दिया क्योंकि डिवाइस ने खुद खराबी बताई (आमतौर पर हार्डवेयर, फ़र्मवेयर या USB बिजली की खराबी)।",
    "An application or service shut this device down.": "किसी प्रोग्राम या सर्विस ने यह डिवाइस बंद कर दिया।",
    "Windows knows the device but it is not currently connected.": "Windows डिवाइस को पहचानता है पर अभी वह जुड़ा नहीं है।",
    "The device was prepared for safe removal.": "डिवाइस को सुरक्षित निकालने (safe removal) के लिए तैयार किया गया था।",
    "The driver was blocked because of a known compatibility problem.": "जानी-पहचानी अनुकूलता समस्या के कारण ड्राइवर रोका गया।",
    "Windows cannot verify the digital signature of the driver (it will not load it).":
        "Windows ड्राइवर के डिजिटल सिग्नेचर की पुष्टि नहीं कर पा रहा (इसलिए उसे नहीं चलाएगा)।",
    "Windows reports a device problem the agent has no specific rule for.":
        "Windows डिवाइस में समस्या बता रहा है, जिसके लिए एजेंट के पास कोई खास नियम नहीं है।",
    "The device is registered but not currently connected.": "डिवाइस दर्ज है पर अभी जुड़ा नहीं है।",

    # --- steps used in several findings ---
    "Check the cable and the USB port; reconnect the device.": "केबल और USB पोर्ट जाँचें; डिवाइस दोबारा लगाएँ।",
    "Try a different USB port directly on the PC (not a hub).": "PC के किसी दूसरे USB पोर्ट में सीधे लगाएँ (हब में नहीं)।",
    "Right-click the device -> Update driver -> Browse my computer, and choose that package (or run the vendor's installer).":
        "डिवाइस पर राइट-क्लिक करें -> Update driver -> Browse my computer, और वह पैकेज चुनें (या वेंडर का इंस्टॉलर चलाएँ)।",
    "Restart the PC if the installer asks.": "इंस्टॉलर कहे तो PC रीस्टार्ट करें।",
    "The agent re-checks every 5 minutes; this issue closes itself once Windows reports no error.":
        "एजेंट हर 5 मिनट में दोबारा जाँचता है; Windows में एरर खत्म होते ही यह समस्या अपने-आप बंद हो जाएगी।",
    "Unplug the device, wait 10 seconds, and plug it directly into a different USB port on the PC (not a hub).":
        "डिवाइस निकालें, 10 सेकंड रुकें, और PC के किसी दूसरे USB पोर्ट में सीधे लगाएँ (हब में नहीं)।",
    "If the device has a detachable cable, try another cable.": "अगर डिवाइस की केबल अलग होती है, तो दूसरी केबल लगाकर देखें।",
    "Restart the PC and check again.": "PC रीस्टार्ट करें और फिर से जाँचें।",
    "If Windows still reports this error after the steps above, test the device on another PC. If it fails there too, contact the vendor for inspection, repair or replacement - replacement is justified only after these steps fail.":
        "ऊपर के कदमों के बाद भी Windows यही एरर दिखाए, तो डिवाइस को दूसरे PC पर जाँचें। वहाँ भी न चले तो जाँच, मरम्मत या बदलने के लिए वेंडर से संपर्क करें - बदलना तभी सही है जब ये सब कदम नाकाम हो जाएँ।",
    "Right-click the device -> Enable device.": "डिवाइस पर राइट-क्लिक करें -> Enable device।",
    "If 'Enable device' is not offered, restart the PC.": "अगर 'Enable device' नहीं दिखे, तो PC रीस्टार्ट करें।",
    "Restart the PC (Windows needs a restart to finish setting this device up).":
        "PC रीस्टार्ट करें (डिवाइस की सेटिंग पूरी करने के लिए Windows को रीस्टार्ट चाहिए)।",
    "Right-click the device -> Properties and read the status message; try Update driver.":
        "डिवाइस पर राइट-क्लिक करें -> Properties और स्टेटस संदेश पढ़ें; Update driver आज़माएँ।",
    "Restart the PC. If the error returns, contact support with the error code above.":
        "PC रीस्टार्ट करें। एरर फिर आए तो ऊपर दिए एरर कोड के साथ सपोर्ट से संपर्क करें।",
    "Open Windows Event Viewer -> Windows Logs -> System and read the error logged for this service.":
        "Windows Event Viewer खोलें -> Windows Logs -> System, और इस सर्विस का दर्ज एरर पढ़ें।",
    "Do not keep restarting it repeatedly - the cause needs to be found first.":
        "इसे बार-बार चालू न करें - पहले कारण पता करना ज़रूरी है।",
    "Or click 'Start it now' on the agent page (http://127.0.0.1:5057) - it asks for your approval first, tries once, and re-checks.":
        "या एजेंट पेज (http://127.0.0.1:5057) पर 'Start it now' दबाएँ - यह पहले आपकी मंज़ूरी लेता है, एक बार कोशिश करता है, और फिर जाँचता है।",
    "This issue closes by itself once the service is running and the next check passes.":
        "सर्विस चलने लगे और अगली जाँच पास हो जाए, तो यह समस्या अपने-आप बंद हो जाएगी।",
    "The service is set to start automatically but is stopped (it crashed, was stopped, or failed to start).":
        "सर्विस अपने-आप चालू होने के लिए सेट है, पर बंद है (क्रैश हुई, किसी ने बंद की, या चालू नहीं हो पाई)।",
    "The vendor software is unstable (a bad install, a conflict, or a driver/device problem underneath it).":
        "वेंडर का सॉफ्टवेयर ठीक से नहीं चल रहा (गलत इंस्टॉल, किसी और प्रोग्राम से टकराव, या नीचे ड्राइवर/डिवाइस की समस्या)।",
    "Check Event Viewer -> Windows Logs -> System for the exact error.": "सही एरर के लिए Event Viewer -> Windows Logs -> System देखें।",
    "If it still crashes after a clean reinstall, contact the vendor with the event details; check the device on another PC before blaming the hardware.":
        "पूरा दोबारा इंस्टॉल करने के बाद भी क्रैश हो, तो एरर की जानकारी के साथ वेंडर से संपर्क करें; हार्डवेयर को दोष देने से पहले डिवाइस को दूसरे PC पर जाँचें।",
    "The device disappeared and reappeared": "डिवाइस गायब होकर फिर दिखा",
    "An unstable connection - a loose or damaged cable, a faulty USB port or hub, insufficient USB power, or a failing device. The software side is less likely (the device itself keeps dropping off).":
        "कनेक्शन स्थिर नहीं है - ढीली या खराब केबल, खराब USB पोर्ट या हब, USB से कम बिजली, या डिवाइस खराब हो रहा है। सॉफ्टवेयर की वजह कम संभावित है (डिवाइस खुद बार-बार निकल रहा है)।",
    "Plug the device directly into a USB port on the PC itself (not a hub or front-panel extension).":
        "डिवाइस को सीधे PC के USB पोर्ट में लगाएँ (हब या आगे वाले एक्सटेंशन में नहीं)।",
    "Try a different USB port, then a different cable if it has one.": "दूसरा USB पोर्ट आज़माएँ, फिर हो सके तो दूसरी केबल।",
    "Check the cable is not bent or loose; avoid moving the device while it is in use.":
        "देखें कि केबल मुड़ी या ढीली न हो; इस्तेमाल के समय डिवाइस को न हिलाएँ।",
    "If it keeps disconnecting after the cable and port were changed, contact the vendor for repair; replacement is justified only once those steps have been tried.":
        "केबल और पोर्ट बदलने के बाद भी बार-बार निकले, तो मरम्मत के लिए वेंडर से संपर्क करें; बदलना तभी सही है जब ये कदम आज़मा लिए गए हों।",

    # --- fingerprint RD service ---
    "The scanner's RD service answered READY.": "स्कैनर की RD सर्विस ने READY जवाब दिया।",
    "The scanner's RD service answered NOT READY. Some scanners report this until their first use; it is not treated as a fault.":
        "स्कैनर की RD सर्विस ने NOT READY जवाब दिया। कुछ स्कैनर पहली बार इस्तेमाल तक ऐसा बताते हैं; इसे खराबी नहीं माना जाता।",
    "The scanner's RD service is running but not answering": "स्कैनर की RD सर्विस चल रही है पर जवाब नहीं दे रही",
    "A scanner software service is running, but nothing answers on the RD service ports (11100-11120).":
        "स्कैनर की सर्विस चल रही है, पर RD सर्विस के पोर्ट (11100-11120) पर कोई जवाब नहीं आ रहा।",
    "The RD service is hung or blocked (by a firewall/antivirus, or a port conflict), or it needs the scanner to be re-detected.":
        "RD सर्विस अटकी है या रुकी हुई है (फ़ायरवॉल/एंटीवायरस या पोर्ट टकराव से), या स्कैनर को दोबारा पहचानना ज़रूरी है।",
    "No RD service answered on ports 11100-11120": "पोर्ट 11100-11120 पर किसी RD सर्विस ने जवाब नहीं दिया",
    "Restart the RD service: services.msc -> find it -> right-click -> Restart (Administrator rights may be needed).":
        "RD सर्विस रीस्टार्ट करें: services.msc -> सर्विस ढूँढें -> राइट-क्लिक -> Restart (Administrator अधिकार चाहिए हो सकते हैं)।",
    "Make sure antivirus/firewall is not blocking local connections to ports 11100-11120.":
        "देखें कि एंटीवायरस/फ़ायरवॉल पोर्ट 11100-11120 के लोकल कनेक्शन न रोक रहा हो।",
    "If it keeps happening, repair or reinstall the vendor-approved RD service.":
        "बार-बार हो तो वेंडर की मंज़ूर RD सर्विस को रिपेयर करें या दोबारा इंस्टॉल करें।",
    "The agent re-checks every 5 minutes and closes this by itself when the service answers.":
        "एजेंट हर 5 मिनट में दोबारा जाँचता है और सर्विस के जवाब देते ही इसे अपने-आप बंद कर देगा।",
    "No RD service was found for this scanner": "इस स्कैनर के लिए कोई RD सर्विस नहीं मिली",
    "The vendor's RD service may not be installed or is not running (some run as an application in the system tray, not as a Windows service).":
        "वेंडर की RD सर्विस शायद इंस्टॉल नहीं है या चल नहीं रही (कुछ RD सर्विस सिस्टम ट्रे में प्रोग्राम की तरह चलती हैं, Windows सर्विस की तरह नहीं)।",
    "No vendor service found in Windows services": "Windows सर्विस में वेंडर की कोई सर्विस नहीं मिली",
    "If this CSP does Aadhaar-based (AePS/eKYC) work on this PC: open the vendor's RD service application (check the system tray) and make sure it is running.":
        "अगर यह CSP इस PC पर आधार वाला काम (AePS/eKYC) करता है: वेंडर का RD सर्विस प्रोग्राम खोलें (सिस्टम ट्रे में देखें) और पक्का करें कि वह चल रहा है।",
    "If it is not installed, install the vendor-approved RD service for this scanner model, then restart the PC.":
        "अगर इंस्टॉल नहीं है, तो इस स्कैनर मॉडल की वेंडर-मंज़ूर RD सर्विस इंस्टॉल करें, फिर PC रीस्टार्ट करें।",
    "If this PC does not use this scanner for Aadhaar services, no action is needed.":
        "अगर यह PC आधार सेवाओं के लिए यह स्कैनर इस्तेमाल नहीं करता, तो कुछ करने की ज़रूरत नहीं है।",

    # --- old micro-ATM model ---
    "Old micro-ATM model - not supported for transactions": "पुराना माइक्रो-ATM मॉडल - लेन-देन के लिए सपोर्टेड नहीं",
    "The micro-ATM is connected, but it is an old model that can no longer do transactions.":
        "माइक्रो-ATM जुड़ा है, पर यह पुराना मॉडल है जो अब लेन-देन नहीं कर सकता।",
    "Old Ingenico Telium 2 terminals (such as the iCT220) are no longer supported. They show 'Alert irruption' or 'Unauthorized' on their own screen, which Windows cannot see.":
        "पुराने Ingenico Telium 2 मशीन (जैसे iCT220) अब सपोर्टेड नहीं हैं। इनकी अपनी स्क्रीन पर 'Alert irruption' या 'Unauthorized' आता है, जो Windows नहीं देख सकता।",
    "Replace this micro-ATM with a current supported model (for example Ingenico Move 2500).":
        "इस माइक्रो-ATM को किसी नए सपोर्टेड मॉडल से बदलें (जैसे Ingenico Move 2500)।",
    "Restarting, reinstalling drivers or LLT, or changing the cable will not fix this.":
        "रीस्टार्ट करने, ड्राइवर या LLT दोबारा इंस्टॉल करने, या केबल बदलने से यह ठीक नहीं होगा।",

    # --- micro-ATM application ---
    "The device is connected, but the CSP software that operates it is not running.":
        "डिवाइस जुड़ा है, पर उसे चलाने वाला CSP सॉफ्टवेयर नहीं चल रहा।",
    "The application was closed or crashed.": "प्रोग्राम बंद कर दिया गया या क्रैश हो गया।",
    "If it closes again by itself, restart the PC; if it still crashes, contact the application's support with the time it happened.":
        "फिर से अपने-आप बंद हो तो PC रीस्टार्ट करें; फिर भी क्रैश हो तो समय बताकर उस प्रोग्राम के सपोर्ट से संपर्क करें।",
    "The program itself is unstable (a damaged install, a conflict with other software, or a problem underneath it). The device is not the cause: Windows still sees it.":
        "प्रोग्राम खुद ठीक से नहीं चल रहा (खराब इंस्टॉल, किसी और सॉफ्टवेयर से टकराव, या नीचे कोई समस्या)। डिवाइस इसका कारण नहीं है: Windows उसे अभी भी देख रहा है।",
    "Restart the PC once, then open the software again and check it stays open.":
        "PC एक बार रीस्टार्ट करें, फिर सॉफ्टवेयर खोलें और देखें कि वह खुला रहता है।",
    "Do not repeat a payment if one was in progress when it crashed: check its status first.":
        "क्रैश के समय कोई भुगतान चल रहा था तो उसे दोबारा न करें: पहले उसका स्टेटस जाँचें।",
    "Tell the support team the crash times listed above.": "ऊपर दिए क्रैश के समय सपोर्ट टीम को बताएँ।",
    "Windows recorded the program crashing or freezing. A single crash is often a one-off.":
        "Windows ने प्रोग्राम का क्रैश होना या अटकना दर्ज किया है। एक बार का क्रैश अक्सर इक्का-दुक्का होता है।",
    "If it crashes again, the agent will flag it as unstable.": "फिर क्रैश हुआ तो एजेंट इसे 'ठीक से नहीं चल रहा' बताएगा।",

    # --- GPS ---
    "The dongle is sending valid GPS data. It has a satellite fix.": "डोंगल सही GPS डेटा भेज रहा है। सैटेलाइट सिग्नल मिल रहा है।",
    "The dongle is sending valid GPS data. It has no satellite fix yet (normal indoors).":
        "डोंगल सही GPS डेटा भेज रहा है। अभी सैटेलाइट सिग्नल नहीं मिला (घर/दुकान के अंदर यह सामान्य है)।",
    "No GPS data was heard on the port. This check only understands common NMEA speeds, so it is not treated as a fault.":
        "पोर्ट पर कोई GPS डेटा नहीं मिला। यह जाँच सिर्फ़ आम NMEA स्पीड समझती है, इसलिए इसे खराबी नहीं माना जाता।",
    "The GPS port is in use by another program, so the data check was skipped.":
        "GPS पोर्ट कोई और प्रोग्राम इस्तेमाल कर रहा है, इसलिए डेटा जाँच छोड़ दी गई।",

    # --- printer ---
    "The Windows Print Spooler service is stopped": "Windows की Print Spooler सर्विस बंद है",
    "Nothing can print on this PC while the Print Spooler is stopped.": "Print Spooler बंद रहने तक इस PC से कुछ भी प्रिंट नहीं होगा।",
    "The Print Spooler service crashed or was stopped.": "Print Spooler सर्विस क्रैश हुई या बंद की गई।",
    "Press Win+R, type services.msc, find 'Print Spooler', right-click -> Start (Administrator rights may be needed).":
        "Win+R दबाएँ, services.msc टाइप करें, 'Print Spooler' ढूँढें, राइट-क्लिक -> Start (Administrator अधिकार चाहिए हो सकते हैं)।",
    "Or click 'Start it now' on the agent page - it asks for your approval first and tries once.":
        "या एजेंट पेज पर 'Start it now' दबाएँ - यह पहले आपकी मंज़ूरी लेता है और एक बार कोशिश करता है।",
    "The agent already tried to start it and it failed - check Event Viewer -> System for the Print Spooler error.":
        "एजेंट इसे चालू करने की कोशिश कर चुका है और नाकाम रहा - Event Viewer -> System में Print Spooler का एरर देखें।",
    "If the spooler stops again by itself, a corrupted print job or printer driver is the usual cause: clear the print queue and update the driver.":
        "Spooler फिर अपने-आप बंद हो, तो आमतौर पर कोई खराब प्रिंट जॉब या प्रिंटर ड्राइवर कारण होता है: प्रिंट कतार खाली करें और ड्राइवर अपडेट करें।",
    "A physical/consumable condition reported by the printer itself - not a driver or software fault.":
        "यह प्रिंटर ने खुद बताया है (कागज़/रिबन/ढक्कन जैसी चीज़) - ड्राइवर या सॉफ्टवेयर की खराबी नहीं।",
    "The agent re-checks every 5 minutes and closes this by itself once the printer reports no error.":
        "एजेंट हर 5 मिनट में दोबारा जाँचता है और प्रिंटर का एरर खत्म होते ही इसे अपने-आप बंद कर देगा।",
    "paper is running low": "कागज़ कम है", "the printer reports it is OUT OF PAPER": "प्रिंटर में कागज़ खत्म है",
    "the printer reports its door or cover is OPEN": "प्रिंटर का ढक्कन/कवर खुला है",
    "the printer reports a PAPER JAM": "प्रिंटर में कागज़ अटका है", "the printer reports it is OFFLINE": "प्रिंटर ऑफ़लाइन है",
    "the printer reports it needs SERVICE": "प्रिंटर को सर्विस की ज़रूरत है", "ribbon/toner is running low": "रिबन/टोनर कम है",
    "the printer reports NO RIBBON/TONER": "प्रिंटर में रिबन/टोनर नहीं है", "the output tray is full": "आउटपुट ट्रे भरी है",
    "Refill paper soon.": "जल्दी कागज़ भरें।",
    "Load paper (or the passbook feeder) and press the printer's feed/online button.":
        "कागज़ (या पासबुक फ़ीडर) लगाएँ और प्रिंटर का feed/online बटन दबाएँ।",
    "Close the printer's door/cover completely.": "प्रिंटर का ढक्कन/कवर पूरी तरह बंद करें।",
    "Switch the printer off, remove the jammed paper carefully, switch on again.":
        "प्रिंटर बंद करें, अटका कागज़ ध्यान से निकालें, फिर चालू करें।",
    "If jams keep returning with clean, correct paper, the paper path may need servicing.":
        "साफ़ और सही कागज़ के साथ भी कागज़ बार-बार अटके, तो प्रिंटर की सर्विसिंग करानी पड़ सकती है।",
    "Check the printer is switched on and its cable is firmly connected.": "देखें कि प्रिंटर चालू है और उसकी केबल ठीक से लगी है।",
    "Press the printer's online button; clear any error light.": "प्रिंटर का online बटन दबाएँ; कोई एरर लाइट हो तो उसे हटाएँ।",
    "Switch it off and on. If the error light returns, contact the printer vendor for service.":
        "बंद करके चालू करें। एरर लाइट फिर आए तो सर्विस के लिए प्रिंटर वेंडर से संपर्क करें।",
    "Replace the ribbon/toner soon.": "जल्दी रिबन/टोनर बदलें।", "Replace the ribbon/toner.": "रिबन/टोनर बदलें।",
    "Empty the output tray.": "आउटपुट ट्रे खाली करें।",
    "The printer is set to 'Use Printer Offline'": "प्रिंटर 'Use Printer Offline' पर सेट है",
    "Windows will hold all print jobs while this setting is on, even though the printer is connected.":
        "यह सेटिंग चालू रहने तक Windows सारे प्रिंट रोक कर रखेगा, भले प्रिंटर जुड़ा हो।",
    "The 'Use Printer Offline' option is ticked in Windows (set by a person, or by Windows after losing contact once).":
        "Windows में 'Use Printer Offline' पर टिक लगा है (किसी ने लगाया, या एक बार संपर्क टूटने पर Windows ने खुद लगाया)।",
    "Open Settings -> Bluetooth & devices -> Printers & scanners -> the printer -> Open print queue.":
        "Settings खोलें -> Bluetooth & devices -> Printers & scanners -> प्रिंटर -> Open print queue।",
    "In the queue window choose Printer menu and untick 'Use Printer Offline'.":
        "कतार वाली विंडो में Printer मेन्यू चुनें और 'Use Printer Offline' का टिक हटाएँ।",
    "If it switches itself offline again, check the cable and replace it if damaged.":
        "फिर से अपने-आप ऑफ़लाइन हो, तो केबल जाँचें और खराब हो तो बदलें।",
    "Documents have been waiting in the printer's queue for more than 30 minutes.":
        "प्रिंटर की कतार में दस्तावेज़ 30 मिनट से ज़्यादा से रुके हैं।",
    "A job is stuck (a bad document, an offline printer, or a spooler problem) and blocks the ones behind it.":
        "एक प्रिंट जॉब अटका है (खराब दस्तावेज़, ऑफ़लाइन प्रिंटर, या spooler की समस्या) और उसके पीछे वाले सब रुके हैं।",
    "Open the printer's print queue (Settings -> Printers & scanners -> the printer -> Open print queue).":
        "प्रिंटर की प्रिंट कतार खोलें (Settings -> Printers & scanners -> प्रिंटर -> Open print queue)।",
    "Cancel the stuck job(s) (Printer menu -> Cancel All Documents).": "अटके जॉब रद्द करें (Printer मेन्यू -> Cancel All Documents)।",
    "If it jams again, restart the Print Spooler service.": "फिर अटके तो Print Spooler सर्विस रीस्टार्ट करें।",
    "The daily test print keeps failing": "रोज़ का टेस्ट प्रिंट बार-बार फ़ेल हो रहा है",
    "With the driver, spooler and printer status all normal, the repeated failure points to a printer hardware or mechanism fault.":
        "ड्राइवर, spooler और प्रिंटर स्टेटस सब ठीक होने पर भी बार-बार फ़ेल होना प्रिंटर के हार्डवेयर या मशीनरी की खराबी की ओर इशारा करता है।",
    "Windows reports no driver error, the Print Spooler is running, and the printer reports no error state":
        "Windows में ड्राइवर एरर नहीं है, Print Spooler चल रहा है, और प्रिंटर कोई एरर नहीं बता रहा",
    "Check paper type and path, and that the printer's own self-test page prints (hold the feed button while switching on - see the manual).":
        "कागज़ का प्रकार और रास्ता जाँचें, और देखें कि प्रिंटर का अपना सेल्फ़-टेस्ट पेज छपता है (चालू करते समय feed बटन दबाए रखें - मैनुअल देखें)।",
    "Try another USB/serial cable and port.": "दूसरी USB/serial केबल और पोर्ट आज़माएँ।",
    "If the self-test page also fails, contact the vendor for inspection or repair; replacement is justified once the self-test fails.":
        "सेल्फ़-टेस्ट पेज भी न छपे, तो जाँच या मरम्मत के लिए वेंडर से संपर्क करें; सेल्फ़-टेस्ट फ़ेल होने पर ही बदलना सही है।",
    "The daily test print did not succeed": "रोज़ का टेस्ट प्रिंट सफल नहीं हुआ",
    "Not yet known - Windows reports no other problem, so more evidence is needed. One failure is not enough to blame the hardware.":
        "अभी पता नहीं - Windows कोई और समस्या नहीं बता रहा, इसलिए और सबूत चाहिए। एक बार फ़ेल होने से हार्डवेयर को दोष नहीं दिया जा सकता।",
    "Check paper is loaded and the printer is switched on, then wait for the next check.":
        "देखें कि कागज़ लगा है और प्रिंटर चालू है, फिर अगली जाँच का इंतज़ार करें।",
    "If it fails again on later days, the agent will gather the evidence and tell you whether it looks like a printer fault.":
        "आगे के दिनों में फिर फ़ेल हो, तो एजेंट सबूत जुटाकर बताएगा कि यह प्रिंटर की खराबी लगती है या नहीं।",

    # --- not connected ---
    "It has not been connected to this PC while the agent has been watching.": "एजेंट की निगरानी के दौरान यह इस PC से कभी नहीं जुड़ा।",
    "It is unplugged, switched off, or not getting power/connection (cable, port or - if it keeps happening - the device).":
        "यह निकला हुआ है, बंद है, या इसे बिजली/कनेक्शन नहीं मिल रहा (केबल, पोर्ट या - बार-बार हो तो - डिवाइस)।",
    "The agent has never detected it on this PC": "एजेंट ने इसे इस PC पर कभी नहीं देखा",
    "Check the device is switched on and its cable is firmly connected at both ends.":
        "देखें कि डिवाइस चालू है और उसकी केबल दोनों तरफ़ ठीक से लगी है।",
    "If it disappears again and again, the agent will flag a suspected cable/port/hardware fault with evidence.":
        "बार-बार गायब हो, तो एजेंट सबूत के साथ केबल/पोर्ट/हार्डवेयर की खराबी का शक बताएगा।",
}

# ------------------------------------------------------------------------------------------- variable sentences
# (English regex, Hindi template). Each captured part is translated again (a device name becomes Hindi, a program
# name or number stays as it is). First match wins, so the more specific patterns come first.
_RAW = [
    # time phrases (agent _ago and the dashboard's relative_time)
    (r"just now", "अभी"),
    (r"(\d+) min ago", "{} मिनट पहले"),
    (r"(\d+) (?:h|hr) ago", "{} घंटे पहले"),
    (r"(\d+) days? ago", "{} दिन पहले"),
    # composed summaries
    (r"(.+) \(several services are down at this CSP\)", "{} (इस CSP पर कई सेवाएँ बंद हैं)"),
    (r"Connected model: (.+) \(USB (.+)\)", "जुड़ा मॉडल: {} (USB {})"),
    (r"old model \((.+)\) - not supported for transactions, needs replacement",
     "पुराना मॉडल ({}) - लेन-देन के लिए सपोर्टेड नहीं, बदलना ज़रूरी"),
    # server/software.py
    (r"The (.+) \((.+)\) is not installed", "{} ({}) इंस्टॉल नहीं है"),
    (r"This PC has the matching device but (.+) is not installed, so the device cannot work properly\.",
     "इस PC में उससे जुड़ा डिवाइस है, पर {} इंस्टॉल नहीं है, इसलिए डिवाइस ठीक से काम नहीं कर सकता।"),
    (r"Windows has no record of (.+) on this PC \(not in the installed programs, services or driver files\)\.",
     "इस PC पर Windows में {} का कोई रिकॉर्ड नहीं है (न इंस्टॉल प्रोग्रामों में, न सर्विस में, न ड्राइवर फ़ाइलों में)।"),
    (r"(.+) was not found on this PC", "इस PC पर {} नहीं मिला"),
    (r"Required: (.+) or newer", "ज़रूरी वर्ज़न: {} या उससे नया"),
    (r"Install (.+) from (.+) \(not from copies of unknown origin\)\.",
     "{} को {} से ही इंस्टॉल करें (किसी अनजान जगह की कॉपी से नहीं)।"),
    (r"If (.+) is already installed and working, tell the support team: this check may have missed it\.",
     "अगर {} पहले से इंस्टॉल है और चल रहा है, तो सपोर्ट टीम को बताएँ: हो सकता है यह जाँच उसे पकड़ न पाई हो।"),
    (r"The (.+) \((.+)\) is out of date \(installed (.+), required (.+)\)",
     "{} ({}) पुराना है (इंस्टॉल: {}, ज़रूरी: {})"),
    (r"(.+) is older than the version required for this CSP\.", "{} इस CSP के लिए ज़रूरी वर्ज़न से पुराना है।"),
    (r"Installed version: (.+)", "इंस्टॉल वर्ज़न: {}"),
    (r"Required version: (.+) or newer", "ज़रूरी वर्ज़न: {} या उससे नया"),
    (r"Version read from: (.+)", "वर्ज़न यहाँ से पढ़ा गया: {}"),
    (r"Install the latest (.+) from (.+) \(install over the old one\)\.",
     "{} का नया वर्ज़न {} से इंस्टॉल करें (पुराने के ऊपर ही)।"),
    # services
    (r"Windows service '(.+)': state (\S+), start mode (\S+)", "Windows सर्विस '{}': स्थिति {}, शुरू होने का तरीका {}"),
    (r"The service's last exit code was (.+)", "सर्विस का आखिरी exit code {} था"),
    (r"(\d+) Windows service error event\(s\) for it in the last 24 h \(latest: (.+)\)",
     "पिछले 24 घंटों में इसके {} Windows सर्विस एरर दर्ज हुए (आखिरी: {})"),
    (r"Do NOT reconnect the (.+): Windows detects it; the software that drives it is stopped\.",
     "{} को दोबारा न लगाएँ: Windows उसे देख रहा है; उसे चलाने वाला सॉफ्टवेयर बंद है।"),
    (r"Start the service '(.+)': press Win\+R, type services\.msc, find '(.+)', right-click -> Start \(Administrator rights may be needed\)\.",
     "सर्विस '{}' चालू करें: Win+R दबाएँ, services.msc टाइप करें, '{}' ढूँढें, राइट-क्लिक -> Start (Administrator अधिकार चाहिए हो सकते हैं)।"),
    (r"The agent already tried to start '(.+)' \((.+)\) and it did not start: (.+)\.",
     "एजेंट '{}' को चालू करने की कोशिश कर चुका है ({}) पर वह चालू नहीं हुई: {}।"),
    (r"If it keeps failing, repair or reinstall the vendor-approved (.+) software, then restart the PC\.",
     "बार-बार फ़ेल हो, तो वेंडर का मंज़ूर {} सॉफ्टवेयर रिपेयर करें या दोबारा इंस्टॉल करें, फिर PC रीस्टार्ट करें।"),
    (r"'(.+)' is stopped", "'{}' बंद है"),
    (r"The (.+) is detected by Windows but its software service '(.+)' is not running\.",
     "Windows {} को देख रहा है, पर उसकी सॉफ्टवेयर सर्विस '{}' नहीं चल रही।"),
    (r"'(.+)' keeps crashing", "'{}' बार-बार क्रैश हो रहा है"),
    (r"The service '(.+)' terminated unexpectedly (\d+) times in 24 hours\.", "सर्विस '{}' 24 घंटे में {} बार अचानक बंद हुई।"),
    (r"Repair or update the vendor-approved (.+) software \(do not use copies from unknown sources\)\.",
     "वेंडर का मंज़ूर {} सॉफ्टवेयर रिपेयर या अपडेट करें (अनजान जगह की कॉपी इस्तेमाल न करें)।"),
    # Device Manager
    (r"Windows Device Manager reports error code (\d+) for '(.+?)': (.+)", "Windows Device Manager '{1}' के लिए एरर कोड {0} बता रहा है: {2}"),
    (r"Windows Device Manager reports error code (\d+) for '(.+)'", "Windows Device Manager '{1}' के लिए एरर कोड {0} बता रहा है"),
    (r"Driver: (.+) version (.+?)( dated .+?)?( \(digitally signed\)| \(NOT signed\))?",
     "ड्राइवर: {} वर्ज़न {}{}{}"),
    (r"dated (.+)", ", तारीख {}"),
    (r"\(digitally signed\)", " (डिजिटल सिग्नेचर है)"),
    (r"\(NOT signed\)", " (डिजिटल सिग्नेचर नहीं है)"),
    (r"Windows lists '(.+)' but it is not connected", "Windows में '{}' दिखता है पर वह जुड़ा नहीं है"),
    (r"Open Device Manager \(right-click Start -> Device Manager\) and find '(.+)'\.",
     "Device Manager खोलें (Start पर राइट-क्लिक -> Device Manager) और '{}' ढूँढें।"),
    (r"Install the vendor-approved driver for the (.+) - use the package supplied by the vendor or Eko support; do not download drivers from unknown sites\.",
     "{} का वेंडर-मंज़ूर ड्राइवर इंस्टॉल करें - वेंडर या Eko सपोर्ट से मिला पैकेज ही इस्तेमाल करें; अनजान साइटों से ड्राइवर डाउनलोड न करें।"),
    (r"Windows reports error code (\d+) for '(.+)'", "Windows '{1}' के लिए एरर कोड {0} बता रहा है"),
    (r"Windows has the (.+?) listed with a problem: (.+)", "Windows में {} समस्या के साथ दिख रहा है: {}"),
    (r"error code (\d+)", "एरर कोड {}"),
    (r"The driver for '(.+)' is not digitally signed\.", "'{}' के ड्राइवर पर डिजिटल सिग्नेचर नहीं है।"),
    (r"Windows lists the (.+) as connected \(status (.+), no error code\)", "Windows में {} जुड़ा हुआ दिख रहा है (स्टेटस {}, कोई एरर कोड नहीं)"),
    # repeated disconnects
    (r"The (.+) keeps disconnecting", "{} बार-बार निकल (डिस्कनेक्ट हो) रहा है"),
    (r"The device disappeared and reappeared (\d+) times in the last (\d+) hours\.", "पिछले {1} घंटों में डिवाइस {0} बार गायब होकर फिर दिखा।"),
    (r"The agent saw the device disconnect (\d+) times in (\d+) hours \(its own observations every 5 minutes\)",
     "एजेंट ने {1} घंटों में डिवाइस को {0} बार निकलते देखा (हर 5 मिनट की अपनी जाँच से)"),
    # fingerprint
    (r"Windows service '(.+)' is running", "Windows सर्विस '{}' चल रही है"),
    (r"The (.+) is connected, but no RD service answers and no matching Windows service exists\.",
     "{} जुड़ा है, पर कोई RD सर्विस जवाब नहीं दे रही और उससे मिलती कोई Windows सर्विस नहीं है।"),
    # micro-ATM application
    (r"The micro-ATM application '(.+)' is not running", "माइक्रो-ATM प्रोग्राम '{}' नहीं चल रहा"),
    (r"Process '(.+)' is not running \(checked just now\)", "प्रोसेस '{}' नहीं चल रहा (अभी जाँचा)"),
    (r"Start the micro-ATM application \('(.+)'\) from its icon\.", "माइक्रो-ATM प्रोग्राम ('{}') उसके आइकॉन से चालू करें।"),
    # micro-ATM vendor software (crashes)
    (r"Whether (.+) is open, and whether Windows recorded it crashing or hanging in the last (\d+) days \(read-only\)",
     "{} खुला है या नहीं, और क्या पिछले {} दिनों में Windows ने उसका क्रैश या अटकना दर्ज किया (सिर्फ़ पढ़ा गया)"),
    (r"Windows recorded (\d+) crash\(es\) and (\d+) hang\(s\) of (.+) in the last (\d+) days",
     "पिछले {3} दिनों में Windows ने {2} के {0} क्रैश और {1} बार अटकना दर्ज किया"),
    (r"The most recent was (.+)", "सबसे हाल का: {}"),
    (r"(.+) is open right now", "{} अभी खुला है"),
    (r"(.+) is not open right now \(normal if it is not being used\)\.", "{} अभी खुला नहीं है (इस्तेमाल न हो रहा हो तो यह सामान्य है)।"),
    (r"(.+) is not open right now", "{} अभी खुला नहीं है"),
    (r"The micro-ATM software \((.+)\) keeps crashing", "माइक्रो-ATM सॉफ्टवेयर ({}) बार-बार क्रैश हो रहा है"),
    (r"(.+) stopped unexpectedly (\d+) times in (\d+) days, so micro-ATM transactions may fail\.",
     "{0} {2} दिनों में {1} बार अचानक बंद हुआ, इसलिए माइक्रो-ATM के लेन-देन फ़ेल हो सकते हैं।"),
    (r"If it still crashes, repair or reinstall (.+) from the official SBI / Ingenico package only \(not copies from unknown sources\)\.",
     "फिर भी क्रैश हो, तो {} को सिर्फ़ SBI / Ingenico के आधिकारिक पैकेज से रिपेयर करें या दोबारा इंस्टॉल करें (अनजान जगह की कॉपी से नहीं)।"),
    (r"The micro-ATM software \((.+)\) crashed recently", "माइक्रो-ATM सॉफ्टवेयर ({}) हाल ही में क्रैश हुआ"),
    (r"(.+) stopped unexpectedly in the last 24 hours\.", "{} पिछले 24 घंटों में अचानक बंद हुआ।"),
    (r"Open (.+) again from its desktop shortcut and wait for it to finish starting before the next transaction\.",
     "{} को डेस्कटॉप शॉर्टकट से फिर खोलें और अगले लेन-देन से पहले उसके पूरी तरह चालू होने का इंतज़ार करें।"),
    (r"(.+) crashed or hung (\d+) time\(s\) in the last (\d+) days \(last (.+)\); none in the last 24 hours\.",
     "{0} पिछले {2} दिनों में {1} बार क्रैश हुआ या अटका (आखिरी: {3}); पिछले 24 घंटों में एक भी नहीं।"),
    (r"Which (.+) software is installed and its version \(read-only\)", "{} का कौन सा सॉफ्टवेयर इंस्टॉल है और उसका वर्ज़न (सिर्फ़ पढ़ा गया)"),
    # printer
    (r"The printer ((?:paper|ribbon|the ).+)", "{}"),
    (r"Windows reads the printer's own error state: (.+)\.", "Windows प्रिंटर का अपना एरर पढ़ रहा है: {}।"),
    (r"Printer '(.+)' reports DetectedErrorState (\d+) \((.+)\)", "प्रिंटर '{}' DetectedErrorState {} बता रहा है ({})"),
    (r"Printer '(.+)' has WorkOffline = true", "प्रिंटर '{}' पर WorkOffline = true है"),
    (r"(\d+) print job\(s\) are stuck in the queue", "{} प्रिंट जॉब कतार में अटके हैं"),
    (r"(\d+) job\(s\) for '(.+)' were submitted more than 30 minutes ago and are still queued",
     "'{1}' के {0} जॉब 30 मिनट से ज़्यादा पहले भेजे गए थे और अभी भी कतार में हैं"),
    (r"The test page was rejected on (\d+) checks over (\d+) days while the printer, driver and spooler all report normally\.",
     "{1} दिनों में {0} जाँचों पर टेस्ट पेज नहीं छपा, जबकि प्रिंटर, ड्राइवर और spooler सब सामान्य हैं।"),
    (r"Test page failed (\d+) times on (\d+) different days: (.*)", "टेस्ट पेज {1} अलग-अलग दिनों में {0} बार फ़ेल हुआ: {2}"),
    (r"The test page was not accepted: (.+)", "टेस्ट पेज स्वीकार नहीं हुआ: {}"),
    (r"Test page result: (.*)", "टेस्ट पेज का नतीजा: {}"),
    # not connected
    (r"The (.+) is not detected right now", "{} अभी नहीं दिख रहा"),
    (r"It was last detected (.+)", "यह आखिरी बार {} दिखा था"),
    (r"The (.+) is not detected", "{} नहीं दिख रहा"),
    (r"Windows does not list the (.+) as connected\.", "Windows में {} जुड़ा हुआ नहीं दिख रहा।"),
    (r"If this CSP has a (.+), connect it\. If it does not use one, no action is needed \(clear the selection on the agent page\)\.",
     "अगर इस CSP के पास {} है, तो उसे लगाएँ। अगर इस्तेमाल नहीं होता, तो कुछ करने की ज़रूरत नहीं (एजेंट पेज पर चुनाव हटा दें)।"),
    # page phrases with a value
    (r"Diagnostic history \((\d+) earlier issues?\)", "पिछली जाँचों का इतिहास ({} पुरानी समस्याएँ)"),
]
_PATTERNS = [(re.compile(rx, re.S), tpl) for rx, tpl in _RAW]


# ----------------------------------------------------------------------------------------- accounts (view-only users)
EXACT.update({
    "Change my password": "मेरा पासवर्ड बदलें", "view only": "सिर्फ़ देखने के लिए",
    "This account is view-only": "यह अकाउंट सिर्फ़ देखने के लिए है",
    "You can see the fleet, each CSP and its device problems. Changes are made by the administrator.":
        "आप फ्लीट, हर CSP और उसके डिवाइस की समस्याएँ देख सकते हैं। बदलाव एडमिन करते हैं।",
    "Back to Fleet": "फ्लीट पर वापस जाएँ",
    "Please choose your own password before you continue.": "आगे बढ़ने से पहले कृपया अपना पासवर्ड चुनें।",
    "Current password": "मौजूदा पासवर्ड", "the temporary one you were given": "जो अस्थायी पासवर्ड आपको दिया गया था",
    "New password": "नया पासवर्ड", "New password again": "नया पासवर्ड दोबारा",
    "At least 8 characters, with letters and numbers.": "कम से कम 8 अक्षर, अक्षर और अंक दोनों के साथ।",
    "Save new password": "नया पासवर्ड सेव करें", "Cancel": "रद्द करें",
    "Your password was changed.": "आपका पासवर्ड बदल गया है।",
    "The current password is not correct.": "मौजूदा पासवर्ड सही नहीं है।",
    "The two new passwords do not match.": "दोनों नए पासवर्ड एक जैसे नहीं हैं।",
    "The new password must be different from the current one.": "नया पासवर्ड मौजूदा पासवर्ड से अलग होना चाहिए।",
    "The new password must be at least 8 characters.": "नया पासवर्ड कम से कम 8 अक्षर का होना चाहिए।",
    "Use both letters and numbers in the new password.": "नए पासवर्ड में अक्षर और अंक दोनों रखें।",
    "That password is too easy to guess. Please choose another.": "यह पासवर्ड आसानी से अंदाज़ा लगाने लायक है। कृपया कोई और चुनें।",
})


# ------------------------------------------------------------- advanced detection (Issues page, outages, printer, PeriService)
EXACT.update({
    # Issues page
    "Issues": "समस्याएँ",
    "Every device problem the agents found, across all CSPs, with its evidence and probable cause. Issues close by themselves when the next check passes.":
        "सभी CSP पर एजेंट को मिली हर डिवाइस समस्या, उसके सबूत और संभावित कारण के साथ। अगली जाँच ठीक आने पर समस्या अपने-आप बंद हो जाती है।",
    "Affected CSPs": "प्रभावित CSP", "Affected devices": "प्रभावित डिवाइस", "Active critical issues": "चालू गंभीर समस्याएँ",
    "Software-related issues": "सॉफ़्टवेयर की समस्याएँ", "Hardware / configuration issues": "हार्डवेयर / सेटिंग की समस्याएँ",
    "Possible service outages": "संभावित सर्विस बंद (आउटेज)", "Transaction-impacting issues": "लेन-देन पर असर वाली समस्याएँ",
    "Resolved (last 7 days)": "हल हुई (पिछले 7 दिन)",
    "Transaction impact is shown as potential: no transaction data reaches this dashboard yet, so no failure count is invented.":
        "लेन-देन पर असर 'संभावित' दिखाया गया है: लेन-देन का डेटा अभी इस डैशबोर्ड तक नहीं आता, इसलिए फेल की कोई गिनती अंदाज़े से नहीं लिखी जाती।",
    "Device type": "डिवाइस का प्रकार", "CSP code / terminal ID": "CSP कोड / टर्मिनल ID", "Issue category": "समस्या की श्रेणी",
    "Severity": "गंभीरता", "Resolution status": "हल की स्थिति", "Detected from": "कब से मिली", "Detected to": "कब तक मिली",
    "All": "सभी", "Open": "खुली", "Resolved": "हल हो गई", "resolved": "हल हुई", "Filter": "फ़िल्टर", "Clear": "साफ़ करें",
    "Terminal ID": "टर्मिनल ID", "Device": "डिवाइस", "Issue": "समस्या", "Category": "श्रेणी", "Transaction impact": "लेन-देन पर असर",
    "Detected": "मिली", "Status": "स्थिति", "Probable root cause": "संभावित मूल कारण", "confidence": "भरोसा",
    "Confidence": "भरोसा", "Evidence / error code": "सबूत / एरर कोड", "Recommended action": "सुझाया गया कदम", "Code": "कोड",
    "seen": "दिखी", "No issues match these filters.": "इन फ़िल्टर से कोई समस्या नहीं मिली।",
    "Narrow the filters to see the rest.": "बाकी देखने के लिए फ़िल्टर कम करें।",
    "First detected": "पहली बार मिली", "Last detected": "आखिरी बार मिली", "Details": "विवरण",
    "Evidence and affected CSPs": "सबूत और प्रभावित CSP", "Earlier fleet-wide alerts": "पहले के पूरे फ्लीट वाले अलर्ट",
    "Do not replace scanners at these CSPs. Tell RMs it is a Morpho-side problem; it closes by itself when the scanners report READY again.":
        "इन CSP पर स्कैनर न बदलें। RM को बताएँ कि यह Morpho की तरफ़ की समस्या है; स्कैनर फिर से READY होने पर यह अपने-आप बंद हो जाएगा।",
    "Passbook printer": "पासबुक प्रिंटर", "Micro-ATM": "माइक्रो-ATM", "Fingerprint scanner": "फिंगरप्रिंट स्कैनर", "GPS dongle": "GPS डोंगल",
    "critical": "बहुत गंभीर", "high": "ज़्यादा", "medium": "मध्यम", "low": "कम",
    "possible": "संभव", "likely": "काफ़ी संभव", "confirmed": "पक्का",
    "potential": "संभावित", "none": "कोई नहीं", "unknown": "पता नहीं",
    "software": "सॉफ़्टवेयर", "hardware": "हार्डवेयर", "configuration": "सेटिंग", "consumable": "कागज़ / रिबन",
    "mapping": "मैपिंग", "connectivity": "कनेक्शन", "outage": "सर्विस बंद", "connection": "कनेक्शन", "driver": "ड्राइवर",
    "Detection settings": "पहचान की सेटिंग", "Save": "सेव करें",
    "Terminal registry (LHO mapping)": "टर्मिनल रजिस्ट्री (LHO मैपिंग)", "CSPs loaded.": "CSP लोड हैं।", "Show": "दिखाएँ",
    "Printer S/N": "प्रिंटर सीरियल नंबर", "Updated": "अपडेट हुआ", "Import": "इम्पोर्ट करें",
    # Morpho outage / RD
    "Fingerprint scanner NOT READY - part of a possible Morpho service outage":
        "फिंगरप्रिंट स्कैनर NOT READY - Morpho सर्विस के संभावित बंद होने का हिस्सा",
    "The scanner's RD service reports NOT READY, so Aadhaar (AePS / eKYC) authentication may fail.":
        "स्कैनर की RD सर्विस NOT READY बता रही है, इसलिए आधार (AePS / eKYC) ऑथेंटिकेशन फेल हो सकता है।",
    "Do NOT replace or re-install the scanner: other CSPs have the same problem right now.":
        "स्कैनर न बदलें, न दोबारा इंस्टॉल करें: अभी दूसरे CSP पर भी यही समस्या है।",
    "Keep the PC connected to the internet; the RD service usually becomes READY by itself once Morpho's service is back.":
        "PC को इंटरनेट से जुड़ा रखें; Morpho की सर्विस वापस आते ही RD सर्विस आमतौर पर अपने-आप READY हो जाती है।",
    "If it is still NOT READY after the outage alert closes, restart the Morpho RD service.":
        "आउटेज अलर्ट बंद होने के बाद भी NOT READY रहे, तो Morpho RD सर्विस को रीस्टार्ट करें।",
    "Fingerprint scanner NOT READY (only this CSP)": "फिंगरप्रिंट स्कैनर NOT READY (सिर्फ़ इस CSP पर)",
    "Other Morpho scanners are working, so this is a problem at this CSP: the RD service, its registration / certificate, the scanner, or this PC's internet access to Morpho.":
        "बाकी Morpho स्कैनर चल रहे हैं, इसलिए समस्या इसी CSP पर है: RD सर्विस, उसका रजिस्ट्रेशन / सर्टिफिकेट, स्कैनर, या इस PC का Morpho तक इंटरनेट।",
    "No fleet-wide Morpho outage is open": "पूरे फ्लीट में Morpho का कोई आउटेज खुला नहीं है",
    "Unplug the scanner, wait 10 seconds and plug it into a USB port directly on the PC.":
        "स्कैनर निकालें, 10 सेकंड रुकें और सीधे PC के USB पोर्ट में लगाएँ।",
    "Restart the Morpho RD service (services.msc) or restart the PC.": "Morpho RD सर्विस (services.msc) या PC को रीस्टार्ट करें।",
    "Check this PC can open websites (the RD service needs the internet).": "देखें कि इस PC पर वेबसाइट खुल रही हैं (RD सर्विस को इंटरनेट चाहिए)।",
    "If it stays NOT READY, contact Morpho support: the scanner's RD registration may need renewal.":
        "अगर NOT READY ही रहे, तो Morpho सपोर्ट से बात करें: स्कैनर का RD रजिस्ट्रेशन रिन्यू करना पड़ सकता है।",
    "Every counted agent was online and reported the scanner as connected (so not an internet or cable problem)":
        "गिने गए सभी एजेंट ऑनलाइन थे और स्कैनर जुड़ा हुआ बता रहे थे (इसलिए इंटरनेट या केबल की समस्या नहीं)",
    # passbook printer
    "Passbook Printer Error - PRT paper not present": "पासबुक प्रिंटर एरर - PRT पेपर मौजूद नहीं",
    "A passbook print is waiting, and the printer reports that no passbook / paper is inserted.":
        "एक पासबुक प्रिंट रुका हुआ है, और प्रिंटर बता रहा है कि कोई पासबुक / पेपर अंदर नहीं है।",
    "Insert the passbook fully into the printer's slot (open page face up, as the banking application asks).":
        "पासबुक को प्रिंटर के स्लॉट में पूरा डालें (खुला पेज ऊपर की तरफ़, जैसा बैंकिंग ऐप्लिकेशन कहे)।",
    "If a passbook is already inserted, take it out and insert it again straight.": "अगर पासबुक पहले से अंदर है, तो निकालकर सीधा दोबारा डालें।",
    "No passbook is inserted in the printer right now (normal while no passbook is being printed).":
        "अभी प्रिंटर में कोई पासबुक नहीं है (जब कोई पासबुक प्रिंट नहीं हो रही, तब यह सामान्य है)।",
    "Passbook Printer Hardware/Configuration Issue - PR2 setting error detected. Epson support intervention may be required.":
        "पासबुक प्रिंटर हार्डवेयर/सेटिंग समस्या - PR2 सेटिंग में गड़बड़ी मिली। Epson सपोर्ट की ज़रूरत पड़ सकती है।",
    "Call the Epson service engineer to set the printer's emulation to PR2 (do not change printer settings yourself).":
        "प्रिंटर का इम्यूलेशन PR2 पर सेट करवाने के लिए Epson सर्विस इंजीनियर को बुलाएँ (प्रिंटर की सेटिंग खुद न बदलें)।",
    "Epson Software Issue - Required Epson component is not running. Barcode printing may be affected.":
        "Epson सॉफ़्टवेयर समस्या - ज़रूरी Epson कंपोनेंट नहीं चल रहा। बारकोड प्रिंटिंग पर असर हो सकता है।",
    "Passbook printer mapping could not be verified": "पासबुक प्रिंटर की मैपिंग जाँची नहीं जा सकी",
    "Passbook printer serial number could not be read": "पासबुक प्रिंटर का सीरियल नंबर पढ़ा नहीं जा सका",
    "Passbook Printer Mapping Mismatch - detected printer serial number does not match the registered LHO mapping":
        "पासबुक प्रिंटर मैपिंग मेल नहीं खाती - जुड़े प्रिंटर का सीरियल नंबर LHO में दर्ज मैपिंग से अलग है",
    "Do not change the LHO mapping from the CSP; ask the LHO / support team to correct it.":
        "CSP की तरफ़ से LHO मैपिंग न बदलें; LHO / सपोर्ट टीम से सही करवाएँ।",
    "This closes by itself once the mapping and the connected printer agree.": "मैपिंग और जुड़ा प्रिंटर मेल खाते ही यह अपने-आप बंद हो जाएगा।",
    # PeriService
    "Micro-ATM Transaction Failure - Possible PeriService compatibility issue detected":
        "माइक्रो-ATM लेन-देन फेल - PeriService की संभावित कम्पैटिबिलिटी समस्या मिली",
    "Micro-ATM transactions can fail with an older PeriService (compatibility problem).":
        "पुरानी PeriService के साथ माइक्रो-ATM लेन-देन फेल हो सकते हैं (कम्पैटिबिलिटी समस्या)।",
    "Passbook printing and micro-ATM transactions can fail with an older PeriService (compatibility problem).":
        "पुरानी PeriService के साथ पासबुक प्रिंटिंग और माइक्रो-ATM लेन-देन फेल हो सकते हैं (कम्पैटिबिलिटी समस्या)।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"Possible Morpho Service Outage - (\d+) scanners across (\d+) CSP locations became NOT READY within (\d+) minutes?",
     "संभावित Morpho सर्विस आउटेज - {} स्कैनर, {} CSP पर, {} मिनट के अंदर NOT READY हो गए"),
    (r"Micro-ATM PeriService Outdated - Installed version: (.+) \| Required version: (.+)",
     "माइक्रो-ATM PeriService पुरानी है - इंस्टॉल वर्ज़न: {} | ज़रूरी वर्ज़न: {}"),
    (r"PeriService Outdated - Installed version: (.+) \| Required version: (.+)",
     "PeriService पुरानी है - इंस्टॉल वर्ज़न: {} | ज़रूरी वर्ज़न: {}"),
    (r"Passbook Printer Mapping Missing - Printer S/N (.+) is not mapped to Terminal ID (.+)",
     "पासबुक प्रिंटर मैपिंग नहीं है - प्रिंटर S/N {} टर्मिनल ID {} से मैप नहीं है"),
    (r"Passbook printer S/N (.+) is registered to another terminal \((.+)\)",
     "पासबुक प्रिंटर S/N {} किसी दूसरे टर्मिनल ({}) पर दर्ज है"),
    (r"Passbook printer (.+) setting issue - Windows driver is not (.+)",
     "पासबुक प्रिंटर {} सेटिंग समस्या - Windows ड्राइवर {} नहीं है"),
    (r"Passbook prints failed (\d+) times in 24 h - cause not identified",
     "24 घंटे में पासबुक प्रिंट {} बार फेल हुए - कारण पता नहीं चला"),
    (r"RD service NOT READY since (.+) \(UTC\), READY before that", "RD सर्विस {} (UTC) से NOT READY है, उससे पहले READY थी"),
    (r"RD service NOT READY since (.+) \(UTC\)", "RD सर्विस {} (UTC) से NOT READY है"),
    (r"Still NOT READY now: (\d+) of the (\d+) affected scanners", "अभी भी NOT READY: {} (कुल {} प्रभावित स्कैनर में से)"),
]]

EXACT.update({
    "Many Morpho RD services switched from READY to NOT READY at about the same time while their PCs were online and the scanners connected. That pattern points to the Morpho / IDEMIA online service (device management / key server) or the network path to it, not to the scanners. Not verified against Morpho's servers: no status endpoint is available, so this is a possible outage.":
        "कई Morpho RD सर्विस लगभग एक ही समय पर READY से NOT READY हो गईं, जबकि उनके PC ऑनलाइन थे और स्कैनर जुड़े हुए थे। "
        "ऐसा होना Morpho / IDEMIA की ऑनलाइन सर्विस (डिवाइस मैनेजमेंट / की सर्वर) या उस तक के नेटवर्क की समस्या दिखाता है, स्कैनर की नहीं। "
        "Morpho के सर्वर से पक्का नहीं किया गया (कोई स्टेटस पेज उपलब्ध नहीं), इसलिए यह संभावित आउटेज है।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"(\d+) of (\d+) monitored Morpho scanners \(([\d.]+)%\) went READY -> NOT READY in the last (\d+) minutes",
     "{1} में से {0} Morpho स्कैनर ({2}%) पिछले {3} मिनट में READY से NOT READY हुए"),
    (r"First change (.+), last change (.+) \(UTC\)", "पहला बदलाव {}, आखिरी बदलाव {} (UTC)"),
    (r"LHOs affected: (.+)", "प्रभावित LHO: {}"),
    (r"(\d+) other CSP\(s\) went NOT READY and then stopped reporting - not counted \(internet or PC problem\)",
     "{} और CSP NOT READY होकर रिपोर्ट भेजना बंद कर गए - गिने नहीं गए (इंटरनेट या PC की समस्या)"),
    (r"Thresholds: at least (\d+) scanners and (\d+)% of monitored scanners within (\d+) minutes",
     "सीमा: कम से कम {} स्कैनर और निगरानी वाले स्कैनरों के {}%, {} मिनट के अंदर"),
]]

EXACT.update({
    "connected by USB but not installed as a Windows printer (printer driver missing) - applications cannot print to it":
        "USB से जुड़ा है, लेकिन Windows में प्रिंटर इंस्टॉल नहीं है (प्रिंटर ड्राइवर नहीं है) - कोई ऐप्लिकेशन इस पर प्रिंट नहीं कर सकता",
    "Passbook printer connected but not installed in Windows (printer driver missing)":
        "पासबुक प्रिंटर जुड़ा है लेकिन Windows में इंस्टॉल नहीं है (प्रिंटर ड्राइवर नहीं है)",
    "The passbook printer is plugged in, but Windows has no printer installed for it, so the banking application reports that the passbook printer is not installed and nothing can be printed.":
        "पासबुक प्रिंटर लगा हुआ है, लेकिन Windows में उसके लिए कोई प्रिंटर इंस्टॉल नहीं है, इसलिए बैंकिंग ऐप्लिकेशन बताता है कि पासबुक प्रिंटर इंस्टॉल नहीं है और कुछ भी प्रिंट नहीं हो सकता।",
    "The printer's Windows driver is not installed, or the printer was removed from Windows. The hardware and the USB cable are working: Windows sees the device.":
        "प्रिंटर का Windows ड्राइवर इंस्टॉल नहीं है, या प्रिंटर Windows से हटा दिया गया है। हार्डवेयर और USB केबल ठीक हैं: Windows डिवाइस को देख रहा है।",
    "No installed Windows printer matches it (Windows printer list checked)":
        "Windows में इंस्टॉल कोई प्रिंटर इससे मेल नहीं खाता (Windows की प्रिंटर सूची जाँची गई)",
    "Install the passbook printer's driver (the package supplied by SBI / the vendor, PR2 if offered) with administrator rights, with the printer switched on and connected.":
        "पासबुक प्रिंटर का ड्राइवर (SBI / वेंडर का दिया पैकेज, अगर PR2 का विकल्प हो तो PR2) एडमिन अधिकार से इंस्टॉल करें, प्रिंटर चालू और जुड़ा रखते हुए।",
    "After installing, choose the Windows printer (the entry without '| USB') on the agent page.":
        "इंस्टॉल करने के बाद एजेंट पेज पर Windows वाला प्रिंटर चुनें (जिसमें '| USB' न लिखा हो)।",
    "This closes by itself once Windows has the printer installed.": "Windows में प्रिंटर इंस्टॉल होते ही यह अपने-आप बंद हो जाएगा।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"Windows sees the USB device '(.+)' \(USB (.+), status (.+)\)", "Windows को USB डिवाइस '{}' दिख रहा है (USB {}, स्थिति {})"),
]]

EXACT.update({'Fixes': 'सुधार', 'Fixes reported': 'बताए गए सुधार', 'I fixed this': 'मैंने इसे ठीक किया', 'Fixed it?': 'ठीक किया?', 'What did you do?': 'आपने क्या किया?', 'Choose...': 'चुनें...', 'Short note (optional)': 'छोटा नोट (वैकल्पिक)', 'Short note': 'छोटा नोट', 'Record the fix': 'सुधार दर्ज करें', 'The agent re-checks the device, and this page then shows whether the problem really cleared.': 'एजेंट डिवाइस को दोबारा जाँचता है, और फिर यह पेज दिखाता है कि समस्या सच में दूर हुई या नहीं।', 'Restarted a service or the app': 'सर्विस या ऐप दोबारा चालू किया', 'Re-plugged the device or changed the cable / port': 'डिवाइस दोबारा लगाया या केबल / पोर्ट बदला', 'Replaced the device': 'डिवाइस बदला', 'Installed or repaired the driver / software': 'ड्राइवर / सॉफ़्टवेयर इंस्टॉल या ठीक किया', 'Changed a setting': 'कोई सेटिंग बदली', 'Guided the CSP over a call or remote session': 'कॉल या रिमोट सेशन पर CSP को गाइड किया', 'Something else (see note)': 'कुछ और (नोट देखें)', 'Confirmed by system': 'सिस्टम ने पुष्टि की', 'Cleared before it was reported': 'बताने से पहले ही दूर हो चुकी थी', 'Waiting for the agent to re-check': 'एजेंट की दोबारा जाँच का इंतज़ार', 'Reported fixed, but the problem is still showing': 'ठीक बताया गया, पर समस्या अब भी दिख रही है', 'Thank you. It is recorded. The agent will re-check and the dashboard will show whether the problem cleared.': 'धन्यवाद। यह दर्ज हो गया। एजेंट दोबारा जाँचेगा और डैशबोर्ड दिखाएगा कि समस्या दूर हुई या नहीं।', 'That problem has already cleared, so there is nothing left to mark.': 'यह समस्या पहले ही दूर हो चुकी है, इसलिए कुछ दर्ज करने को नहीं है।', 'You have already marked this problem as fixed.': 'आप इस समस्या को पहले ही ठीक बता चुके हैं।', 'Choose what you did to fix it.': 'चुनें कि आपने इसे ठीक करने के लिए क्या किया।', 'That problem was not found.': 'यह समस्या नहीं मिली।', 'Reported fixed, still showing': 'ठीक बताया, अब भी दिख रही'})

# ------------------------------------------------------------- device keeps disconnecting (fast watcher, agent 2.4.2)
EXACT.update({
    "Watched twice a second by the agent; a normal device never disconnects by itself":
        "एजेंट हर आधे सेकंड में जाँचता है; सही डिवाइस अपने-आप कभी नहीं हटता",
    "Windows 'USB selective suspend' is ON on this PC (Windows may switch USB devices off to save power)":
        "इस PC पर Windows का 'USB selective suspend' चालू है (बिजली बचाने के लिए Windows USB डिवाइस बंद कर सकता है)",
    "Windows 'USB selective suspend' is off on this PC": "इस PC पर Windows का 'USB selective suspend' बंद है",
    "Connect the device to a USB port at the BACK of the PC (directly on the motherboard), not the front panel or a hub.":
        "डिवाइस को PC के पीछे वाले USB पोर्ट (सीधे मदरबोर्ड) में लगाएँ, आगे वाले पोर्ट या हब में नहीं।",
    "Try a different USB cable.": "दूसरी USB केबल लगाकर देखें।",
    "If it still drops off, the PC's USB hardware or power supply needs checking (the device works on other PCs).":
        "अगर फिर भी हटता रहे, तो PC के USB हार्डवेयर या पावर सप्लाई की जाँच करवाएँ (डिवाइस दूसरे PC पर चलता है)।",
    "Disconnects between checks (device presence watched twice a second, read-only)":
        "जाँचों के बीच डिवाइस का हटना (हर आधे सेकंड में देखा जाता है, सिर्फ़ पढ़ा जाता है)",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The (.+) keeps disconnecting and reconnecting \((\d+) times in the last hour\)",
     "{} बार-बार हट रहा है और फिर जुड़ रहा है (पिछले एक घंटे में {} बार)"),
    (r"Disconnected and reconnected (\d+) times in the last hour \((\d+) in the last 10 minutes\)",
     "पिछले एक घंटे में {} बार हटा और फिर जुड़ा (पिछले 10 मिनट में {} बार)"),
    (r"Shortest time between two disconnects: (.+) seconds", "दो बार हटने के बीच सबसे कम समय: {} सेकंड"),
    (r"The (.+) keeps dropping off and coming back every few seconds, so it cannot be used reliably \(prints or transactions fail half-way\)\.",
     "{} हर कुछ सेकंड में हट जाता है और फिर जुड़ जाता है, इसलिए भरोसे से काम नहीं करता (प्रिंट या लेन-देन बीच में फेल हो जाते हैं)।"),
]]

# ------------------------------------------------------------- disconnects compared with driver / software crashes (2.4.3)
EXACT.update({
    "The disconnects happen at the same moments as the device's driver or software (for example the Epson service or PeriService) crashing or reporting an error on this PC. The cause is software on this PC, not the device, the cable or the USB port: the device works on other PCs.":
        "डिवाइस ठीक उन्हीं पलों पर हट रहा है जब इस PC पर उसका ड्राइवर या सॉफ़्टवेयर (जैसे Epson सर्विस या PeriService) क्रैश होता है या एरर देता है। "
        "कारण इस PC का सॉफ़्टवेयर है, डिवाइस, केबल या USB पोर्ट नहीं: डिवाइस दूसरे PC पर चलता है।",
    "No driver or software error was recorded at the moments it disconnected, so the software is not the cause: it points to power or connection - USB power saving, the device's power supply / earthing (a printer on a different or unearthed socket), the cable, or the device itself.":
        "जिन पलों पर डिवाइस हटा, उस समय कोई ड्राइवर या सॉफ़्टवेयर एरर दर्ज नहीं हुआ, इसलिए कारण सॉफ़्टवेयर नहीं है: "
        "यह बिजली या कनेक्शन की ओर इशारा करता है - USB पावर सेविंग, डिवाइस की पावर सप्लाई / अर्थिंग (प्रिंटर अलग या बिना अर्थ वाले सॉकेट में), केबल, या खुद डिवाइस।",
    "Plug the device's power cable into the same (earthed) socket or extension board as the PC.":
        "डिवाइस की पावर केबल उसी (अर्थ वाले) सॉकेट या एक्सटेंशन बोर्ड में लगाएँ जिसमें PC लगा है।",
    "Check Programs and Features for TWO drivers / packages for the same device (for example an old and a new Epson PLQ driver) - keep only the approved one.":
        "Programs and Features में देखें कि एक ही डिवाइस के दो ड्राइवर / पैकेज तो नहीं हैं (जैसे पुराना और नया Epson PLQ ड्राइवर) - सिर्फ़ मंज़ूर वाला रखें।",
    "Repair or reinstall the device's approved driver and software package, then restart the PC.":
        "डिवाइस का मंज़ूर ड्राइवर और सॉफ़्टवेयर पैकेज रिपेयर या दोबारा इंस्टॉल करें, फिर PC रीस्टार्ट करें।",
    "If it continues, send the support team the times listed above (Windows Event Viewer has the details).":
        "फिर भी जारी रहे, तो ऊपर लिखे समय सपोर्ट टीम को भेजें (पूरा विवरण Windows Event Viewer में है)।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The (.+) keeps disconnecting because its driver / software keeps failing \((\d+) times in the last hour\)",
     "{} बार-बार हट रहा है क्योंकि उसका ड्राइवर / सॉफ़्टवेयर बार-बार फेल हो रहा है (पिछले एक घंटे में {} बार)"),
    (r"(\d+) of (\d+) disconnects happened within (\d+) seconds of the (.+)'s driver or software failing \(Windows event records compared\)",
     "{1} में से {0} बार डिवाइस का हटना {3} के ड्राइवर या सॉफ़्टवेयर के फेल होने के {2} सेकंड के अंदर हुआ (Windows इवेंट रिकॉर्ड से मिलाया गया)"),
    (r"At the same moment: (.+)", "उसी समय: {}"),
]]

# ------------------------------------------------------------- passbook printer software crashes (2.4.5)
EXACT.update({
    "Check the passbook entry that was being printed when it crashed before printing it again.":
        "दोबारा प्रिंट करने से पहले वह पासबुक एंट्री जाँच लें जो क्रैश के समय प्रिंट हो रही थी।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The passbook printer software \((.+)\) crashed recently", "पासबुक प्रिंटर का सॉफ़्टवेयर ({}) हाल ही में क्रैश हुआ"),
    (r"The passbook printer software \((.+)\) keeps crashing", "पासबुक प्रिंटर का सॉफ़्टवेयर ({}) बार-बार क्रैश हो रहा है"),
    (r"(.+) stopped unexpectedly (\d+) times in (\d+) days, so passbook printing may fail\.",
     "{0} {2} दिनों में {1} बार अचानक बंद हुआ, इसलिए पासबुक प्रिंटिंग फेल हो सकती है।"),
    (r"Try a passbook print\. If it fails, restart the PC \(this restarts (.+)\)\.",
     "एक पासबुक प्रिंट करके देखें। फेल हो, तो PC रीस्टार्ट करें (इससे {} फिर से चालू हो जाएगा)।"),
    (r"(.+) is running right now", "{} अभी चल रहा है"),
    (r"(.+) is not running right now", "{} अभी नहीं चल रहा"),
]]
EXACT.update({'For example: changed the USB cable and restarted the scanner service': 'उदाहरण: USB केबल बदली और स्कैनर सर्विस दोबारा चालू की'})
EXACT.update({'New problem detected': 'नई समस्या मिली', 'New problems detected': 'नई समस्याएँ मिलीं', 'Still not resolved': 'अब भी हल नहीं हुई', 'problems still open': 'समस्याएँ अभी खुली हैं', 'View problems': 'समस्याएँ देखें', 'Remind me later': 'बाद में याद दिलाएँ', 'Close': 'बंद करें', 'New': 'नई', 'more': 'और', 'Remind me every': 'हर बार याद दिलाएँ:', 'min': 'मिनट', 'hour': 'घंटा', 'hours': 'घंटे', 'Possible outage': 'संभावित आउटेज', 'Also show desktop alerts': 'डेस्कटॉप अलर्ट भी दिखाएँ'})

# ------------------------------------------------------------- software judged on its present condition (2.4.6)
EXACT.update({
    "Restart the PC once, then check whether it stays stable.": "PC एक बार रीस्टार्ट करें, फिर देखें कि यह ठीक से चलता रहता है या नहीं।",
    "The program keeps crashing and being restarted (a damaged install, a conflict with other software, or a "
    "problem underneath it). The device is not the cause: Windows still sees it.":
        "प्रोग्राम बार-बार क्रैश होकर फिर से चालू हो रहा है (खराब इंस्टॉलेशन, किसी दूसरे सॉफ़्टवेयर से टकराव, या नीचे की कोई समस्या)। "
        "डिवाइस इसका कारण नहीं है: Windows उसे अभी भी देख रहा है।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The passbook printer software \((.+)\) keeps crashing right now", "पासबुक प्रिंटर का सॉफ़्टवेयर ({}) अभी बार-बार क्रैश हो रहा है"),
    (r"The micro-ATM software \((.+)\) keeps crashing right now", "माइक्रो-ATM सॉफ्टवेयर ({}) अभी बार-बार क्रैश हो रहा है"),
    (r"(.+) stopped unexpectedly (\d+) times in the last hour, so passbook printing may fail\.",
     "{0} पिछले एक घंटे में {1} बार अचानक बंद हुआ, इसलिए पासबुक प्रिंटिंग फेल हो सकती है।"),
    (r"(.+) stopped unexpectedly (\d+) times in the last hour, so micro-ATM transactions may fail\.",
     "{0} पिछले एक घंटे में {1} बार अचानक बंद हुआ, इसलिए माइक्रो-ATM ट्रांज़ैक्शन फेल हो सकते हैं।"),
    (r"(.+) is running right now\. Earlier, Windows recorded it crashing or hanging (\d+) time\(s\) in the last (\d+) days "
     r"\(last (.+)\); it restarted and is working, so this is not a current problem\.",
     "{0} अभी चल रहा है। पिछले {2} दिनों में Windows ने इसे {1} बार क्रैश/हैंग होते दर्ज किया था (आखिरी बार {3}); "
     "यह फिर से चालू होकर काम कर रहा है, इसलिए यह अभी की समस्या नहीं है।"),
]]

EXACT.update({"Fix it": "ठीक करें"})


# Passbook printer: failures the passbook printing program itself logged (agent 2.4.8), Windows offline status, Puras service.
EXACT.update({
    "Windows shows the printer as offline": "Windows में प्रिंटर ऑफ़लाइन दिख रहा है",
    "Windows shows the printer as stopped": "Windows में प्रिंटर रुका हुआ दिख रहा है",
    "Passbook printer: the printing program could not open the printer port": "पासबुक प्रिंटर: प्रिंट करने वाला प्रोग्राम प्रिंटर का पोर्ट नहीं खोल पाया",
    "The program that prints the passbook tried to open the printer's port and could not.":
        "पासबुक प्रिंट करने वाले प्रोग्राम ने प्रिंटर का पोर्ट खोलने की कोशिश की, पर खुला नहीं।",
    "The port is busy (another program or a second copy of the banking application holds it), the printer moved to another USB port, or the printer lost power or its cable for a moment.":
        "पोर्ट व्यस्त है (कोई दूसरा प्रोग्राम या बैंकिंग ऐप की दूसरी कॉपी उसे पकड़े है), प्रिंटर दूसरे USB पोर्ट पर चला गया, या प्रिंटर की बिजली या केबल कुछ पल के लिए गई।",
    "Close any other program that may use the passbook printer, and make sure the banking application is open only once.":
        "पासबुक प्रिंटर इस्तेमाल करने वाला कोई दूसरा प्रोग्राम बंद करें, और देखें कि बैंकिंग ऐप सिर्फ़ एक बार खुला है।",
    "Switch the printer off and on, and plug its cable into the same USB port directly on the PC (not a hub).":
        "प्रिंटर बंद करके फिर चालू करें, और उसकी केबल PC के उसी USB पोर्ट में सीधे लगाएँ (हब में नहीं)।",
    "If it keeps happening, restart the PC; if it still fails, call the printer service engineer.":
        "बार-बार हो तो PC रीस्टार्ट करें; फिर भी न चले तो प्रिंटर के सर्विस इंजीनियर को बुलाएँ।",
    "Passbook printer reported a paper jam while printing": "पासबुक प्रिंटर ने प्रिंट के दौरान पेपर जाम बताया",
    "The printer told the printing program that a passbook is jammed, so passbook printing is stopped.":
        "प्रिंटर ने प्रिंट प्रोग्राम को बताया कि पासबुक फँसी है, इसलिए पासबुक प्रिंट रुका है।",
    "A passbook or page is stuck in the paper path, or the passbook was inserted crooked or bent.":
        "पासबुक या कोई पन्ना प्रिंटर के अंदर फँसा है, या पासबुक टेढ़ी या मुड़ी हुई डाली गई थी।",
    "Switch the printer off, open it as the manual shows and remove the stuck passbook gently. Do not use force.":
        "प्रिंटर बंद करें, मैनुअल के अनुसार खोलें और फँसी पासबुक धीरे से निकालें। ज़ोर न लगाएँ।",
    "Insert the passbook straight, open at the right page, and try again.": "पासबुक सीधी डालें, सही पन्ना खोलकर, और फिर से प्रिंट करें।",
    "If it jams again with a straight, flat passbook, the paper path needs the service engineer.":
        "सीधी और सपाट पासबुक से भी फिर जाम हो तो प्रिंटर को सर्विस इंजीनियर से दिखवाएँ।",
    "Passbook printer reported an error to the printing program": "पासबुक प्रिंटर ने प्रिंट प्रोग्राम को एरर बताया",
    "The printing program asked the printer for its status and the printer answered with an error.":
        "प्रिंट प्रोग्राम ने प्रिंटर से उसकी हालत पूछी और प्रिंटर ने एरर बताया।",
    "The printer is in an error state (cover open, no passbook sensed, mechanism error, or not ready) that Windows does not show.":
        "प्रिंटर एरर की हालत में है (ढक्कन खुला, पासबुक महसूस नहीं हुई, मशीन में खराबी, या तैयार नहीं), जो Windows नहीं दिखाता।",
    "Look at the printer's lights and clear any error: close the cover, remove any passbook, switch it off and on.":
        "प्रिंटर की लाइटें देखें और एरर हटाएँ: ढक्कन बंद करें, पासबुक निकालें, प्रिंटर बंद करके चालू करें।",
    "Try printing the passbook again after the printer shows ready.": "प्रिंटर तैयार दिखने पर पासबुक फिर से प्रिंट करें।",
    "If the same error returns, call the printer service engineer with the time it happened.":
        "वही एरर फिर आए तो समय बताकर प्रिंटर के सर्विस इंजीनियर को बुलाएँ।",
    "Passbook printing failed in the banking program": "बैंकिंग प्रोग्राम में पासबुक प्रिंट नहीं हुआ",
    "The printing program reported that the passbook print failed.": "प्रिंट प्रोग्राम ने बताया कि पासबुक प्रिंट नहीं हुआ।",
    "The passbook was not accepted by the printer (not inserted, crooked or wrong page) or the printer or its port had an error.":
        "प्रिंटर ने पासबुक नहीं ली (डाली नहीं, टेढ़ी या गलत पन्ना) या प्रिंटर या उसके पोर्ट में एरर था।",
    "Insert the passbook straight and fully, open at the right page, then print again.":
        "पासबुक सीधी और पूरी डालें, सही पन्ना खोलकर, फिर प्रिंट करें।",
    "Check the printer shows ready and has no error light.": "देखें कि प्रिंटर तैयार है और कोई एरर लाइट नहीं जल रही।",
    "If it fails again, restart the printer and the banking application, then call the service engineer.":
        "फिर भी न चले तो प्रिंटर और बैंकिंग ऐप दोबारा चालू करें, फिर सर्विस इंजीनियर को बुलाएँ।",
    "This closes by itself once printing works again and no new failure is logged.":
        "प्रिंट दोबारा चलने और कोई नई विफलता दर्ज न होने पर यह अपने-आप बंद हो जाएगा।",
    "Printing worked again after the latest failure": "सबसे हाल की विफलता के बाद प्रिंट दोबारा चला",
    "No successful printer check was logged after it": "उसके बाद कोई सफल प्रिंटर जाँच दर्ज नहीं हुई",
    "No successful print or printer check was logged after that": "उसके बाद कोई सफल प्रिंट या प्रिंटर जाँच दर्ज नहीं हुई",
    "Passbook is not being detected when printing": "प्रिंट करते समय पासबुक पहचानी नहीं जा रही",
    "The printing program reported 'paper not present' several times in the last hour and no print succeeded.":
        "पिछले एक घंटे में प्रिंट प्रोग्राम ने कई बार 'पेपर मौजूद नहीं' बताया और कोई प्रिंट सफल नहीं हुआ।",
    "The passbook is not being inserted far enough or straight, or the printer's paper sensor is not seeing it.":
        "पासबुक पूरी या सीधी नहीं डाली जा रही, या प्रिंटर का पेपर सेंसर उसे नहीं देख पा रहा।",
    "Insert the passbook fully into the slot, open page face up, as the banking application asks.":
        "पासबुक को स्लॉट में पूरी डालें, खुला पन्ना ऊपर की ओर, जैसा बैंकिंग ऐप कहता है।",
    "Try a different passbook to see if the problem is with one passbook only.": "दूसरी पासबुक से देखें कि दिक्कत सिर्फ़ एक पासबुक में तो नहीं।",
    "If no passbook is ever detected, call the printer service engineer (paper sensor).":
        "कोई भी पासबुक न पहचानी जाए तो प्रिंटर के सर्विस इंजीनियर को बुलाएँ (पेपर सेंसर)।",
    "The passbook barcode is not being read": "पासबुक का बारकोड पढ़ा नहीं जा रहा",
    "The printing program could not read, or did not match, the passbook's barcode several times.":
        "प्रिंट प्रोग्राम कई बार पासबुक का बारकोड पढ़ नहीं पाया, या वह मेल नहीं खाया।",
    "The passbook's barcode is damaged, dirty or in the wrong place, or the printer's reading head needs cleaning.":
        "पासबुक का बारकोड खराब, गंदा या गलत जगह है, या प्रिंटर का रीडिंग हेड साफ़ करना है।",
    "Check whether it is the same passbook each time: if so, that passbook's barcode is damaged and needs replacing.":
        "देखें कि हर बार वही पासबुक तो नहीं: अगर हाँ, तो उसका बारकोड खराब है और पासबुक बदलनी होगी।",
    "If it happens with every passbook, clean the printer's reading area gently and try again.":
        "हर पासबुक के साथ हो तो प्रिंटर का रीडिंग वाला हिस्सा धीरे से साफ़ करके फिर कोशिश करें।",
    "If it continues, call the printer service engineer.": "फिर भी हो तो प्रिंटर के सर्विस इंजीनियर को बुलाएँ।",
    "Windows lists the printer, but its status is 'offline', so print jobs are not sent to it.":
        "Windows में प्रिंटर दिखता है, पर उसकी स्थिति 'ऑफ़लाइन' है, इसलिए प्रिंट उसे भेजे नहीं जा रहे।",
    "Windows lists the printer, but its status is 'stopped', so print jobs are not sent to it.":
        "Windows में प्रिंटर दिखता है, पर उसकी स्थिति 'रुका हुआ' है, इसलिए प्रिंट उसे भेजे नहीं जा रहे।",
    "The printer is switched off, its cable or USB port is loose, or Windows lost contact with it.":
        "प्रिंटर बंद है, उसकी केबल या USB पोर्ट ढीला है, या Windows का उससे संपर्क टूट गया।",
    "Check the printer is switched on and its cable is firmly connected at both ends.":
        "देखें कि प्रिंटर चालू है और उसकी केबल दोनों सिरों पर मज़बूती से लगी है।",
    "Switch the printer off and on, then wait a minute.": "प्रिंटर बंद करके चालू करें, फिर एक मिनट रुकें।",
    "If it still shows offline, try another USB port directly on the PC.": "फिर भी ऑफ़लाइन दिखे तो PC के दूसरे USB पोर्ट में सीधे लगाकर देखें।",
    "The agent re-checks every 5 minutes and closes this by itself once the printer is back.":
        "एजेंट हर 5 मिनट में दोबारा जाँचता है और प्रिंटर ठीक होने पर यह अपने-आप बंद हो जाएगा।",
    "The passbook printing program's own log (what it recorded in the last 24 hours: port, jam, paper, print failures)":
        "पासबुक प्रिंट प्रोग्राम का अपना लॉग (पिछले 24 घंटों में उसने क्या दर्ज किया: पोर्ट, जाम, पेपर, प्रिंट विफलता)",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The passbook printing program's own log recorded (\d+) failure\(s\) of this kind in the last (\d+) hours \(latest (.+)\)",
     "पासबुक प्रिंट प्रोग्राम के अपने लॉग में पिछले {1} घंटों में इस तरह की {0} विफलता दर्ज हुई (सबसे हाल की {2})"),
    (r"Printer status code\(s\) reported: (.+)", "प्रिंटर ने ये स्टेटस कोड बताए: {}"),
    (r"'Paper not present' was logged (\d+) times in the last hour \(latest (.+)\)",
     "पिछले एक घंटे में 'पेपर मौजूद नहीं' {0} बार दर्ज हुआ (सबसे हाल का {1})"),
    (r"Barcode read errors logged (\d+) times in the last (\d+) hours \(latest (.+)\)",
     "पिछले {1} घंटों में बारकोड पढ़ने के एरर {0} बार दर्ज हुए (सबसे हाल का {2})"),
    (r"Printer '(.+)' has Windows PrinterStatus (\d+) \((.+)\)", "प्रिंटर '{0}' की Windows PrinterStatus {1} है ({2})"),
    (r"The passbook printing program logged (\d+) '(.+)' failure\(s\) in the last (\d+) hours, then printed successfully \(not flagged\)\.",
     "पासबुक प्रिंट प्रोग्राम ने पिछले {2} घंटों में {0} '{1}' विफलता दर्ज की, फिर प्रिंट सफल रहा (अलर्ट नहीं)।"),
    (r"The passbook printing program's log \(last 24 h\): (\d+) successful step\(s\), (\d+) 'paper not present', (\d+) barcode error\(s\)\. No current problem\.",
     "पासबुक प्रिंट प्रोग्राम का लॉग (पिछले 24 घंटे): {0} सफल चरण, {1} बार 'पेपर मौजूद नहीं', {2} बारकोड एरर। अभी कोई दिक्कत नहीं।"),
]]


# Sub code link and scanner type (L0 / L1) on the CSP page.
EXACT.update({
    'Linked PCs': 'जुड़े हुए PC',
    'This is a sub code (another PC) of the main CSP': 'यह मुख्य CSP का सब कोड है (दूसरा PC)',
    'Sub codes (other PCs of this CSP)': 'सब कोड (इस CSP के दूसरे PC)',
    'Scanner type': 'स्कैनर का प्रकार',
    'L1 scanner (fingerprint)': 'L1 स्कैनर (फिंगरप्रिंट)',
    'L0 scanner': 'L0 स्कैनर',
    "read from the scanner's RD service name": 'स्कैनर की RD सर्विस के नाम से पढ़ा गया',
    'This code is not linked to any other. If this PC is the second PC of a main CSP (for example the one with the L0 scanner), link it here.': 'यह कोड किसी और से जुड़ा नहीं है। अगर यह किसी मुख्य CSP का दूसरा PC है (जैसे L0 स्कैनर वाला), तो इसे यहाँ जोड़ें।',
    'Main CSP code': 'मुख्य CSP कोड',
    'Link as a sub code': 'सब कोड के रूप में जोड़ें',
    'Remove link': 'जुड़ाव हटाएँ',
    'Scanner': 'स्कैनर',
    'not reported yet': 'अभी रिपोर्ट नहीं आई',
    'not set up': 'सेट नहीं है',
    'ok': 'ठीक',
    'problem': 'समस्या',
    'online': 'ऑनलाइन',
    'offline': 'ऑफ़लाइन',
    'Linked. This code now shows as a sub code of its main CSP.': 'जोड़ दिया गया। अब यह कोड अपने मुख्य CSP के सब कोड के रूप में दिखेगा।',
    'The link was removed.': 'जुड़ाव हटा दिया गया।',
    'A code cannot be linked to itself.': 'कोई कोड खुद से नहीं जोड़ा जा सकता।',
    "Enter the main CSP's code (letters and numbers only).": 'मुख्य CSP का कोड डालें (सिर्फ़ अक्षर और अंक)।',
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"The main CSP code (.+) has not reported to the dashboard yet\.", "मुख्य CSP कोड {} ने अभी तक डैशबोर्ड को रिपोर्ट नहीं भेजी है।"),
    (r"(.+) is itself a sub code\. Link to the main CSP instead\.", "{} खुद एक सब कोड है। इसकी जगह मुख्य CSP से जोड़ें।"),
    (r"(.+) already has sub codes linked to it, so it cannot become one\.", "{} से पहले ही सब कोड जुड़े हैं, इसलिए यह खुद सब कोड नहीं बन सकता।"),
]]


# Detection confirmation: RM labels, the question to ask, and the new thresholds.
EXACT.update({
    'Action required': 'कार्रवाई ज़रूरी',
    'Monitor, no call needed yet': 'निगरानी में, अभी कॉल की ज़रूरत नहीं',
    'Possible vendor outage': 'वेंडर की सेवा में संभावित रुकावट',
    'Technical warning, no action': 'तकनीकी चेतावनी, कार्रवाई की ज़रूरत नहीं',
    'Recovered': 'ठीक हो गया',
    'Ask the operator: can you print a passbook right now? If yes, no action is needed.': 'ऑपरेटर से पूछें: क्या अभी पासबुक प्रिंट हो रही है? अगर हाँ, तो कुछ करने की ज़रूरत नहीं।',
    'Ask the operator: is the micro-ATM taking card transactions right now?': 'ऑपरेटर से पूछें: क्या माइक्रो-ATM पर अभी कार्ड से लेन-देन हो रहे हैं?',
    'Ask the operator: does fingerprint authentication work right now?': 'ऑपरेटर से पूछें: क्या अभी फ़िंगरप्रिंट से सत्यापन हो रहा है?',
    'Ask the operator: is the GPS dongle plugged in? GPS is rarely needed, so there is no urgency.': 'ऑपरेटर से पूछें: क्या GPS डोंगल लगा है? GPS की ज़रूरत कम पड़ती है, इसलिए जल्दी नहीं है।',
    'Ask the operator whether the device works right now.': 'ऑपरेटर से पूछें: क्या डिवाइस अभी काम कर रहा है?',
    'No call needed yet. Vaidya keeps watching and will raise it if it lasts or gets worse.': 'अभी कॉल की ज़रूरत नहीं। वैद्य नज़र रखे हुए है और अगर यह बना रहा या बिगड़ा तो बताएगा।',
    'No call needed. This is a technical note, not a sign that the CSP cannot work.': 'कॉल की ज़रूरत नहीं। यह तकनीकी जानकारी है, इसका मतलब यह नहीं कि CSP काम नहीं कर सकता।',
    'Do not call the CSP or replace the scanner: many CSPs have the same problem right now.': 'CSP को कॉल न करें और स्कैनर न बदलें: अभी कई CSP में यही समस्या है।',
    'The problem has gone and the latest checks pass. No action needed.': 'समस्या चली गई है और ताज़ा जाँच ठीक है। कुछ करने की ज़रूरत नहीं।',
    'Checks in a row before a problem is shown': 'समस्या दिखाने से पहले लगातार कितनी जाँच',
    'A finding must appear on this many consecutive agent checks (one every 5 minutes) before it becomes an issue. Findings based on repeated evidence already (crashes, rapid disconnects, outage) are shown at once.': 'कोई समस्या तभी दिखेगी जब वह लगातार इतनी जाँच में आए (हर 5 मिनट में एक)। जो समस्याएँ पहले से बार-बार के सबूत पर टिकी हैं (क्रैश, बार-बार कनेक्शन टूटना, आउटेज) वे तुरंत दिखती हैं।',
    'Clean checks in a row before a problem closes': 'समस्या बंद होने से पहले लगातार कितनी साफ़ जाँच',
    'An open issue closes only after it has been absent on this many consecutive checks. A check where Windows could not be read does not count.': 'खुली समस्या तभी बंद होगी जब वह लगातार इतनी जाँच में न दिखे। जिस जाँच में Windows पढ़ा नहीं जा सका, वह गिनी नहीं जाती।',
    'Minutes before a technical warning becomes an action': 'तकनीकी चेतावनी के कार्रवाई बनने से पहले के मिनट',
    'A stopped service, an offline printer or a not-connected device stays at medium (monitor) until it has lasted this long.': "बंद सर्विस, ऑफ़लाइन प्रिंटर या न जुड़ा डिवाइस तब तक 'मध्यम' (निगरानी) रहता है जब तक वह इतनी देर तक बना न रहे।",
})
_PATTERNS += [(re.compile(rx, re.S), tpl) for rx, tpl in [
    (r"Being observed, not yet a problem: (.+) \(seen on (\d+) of (\d+) checks in a row\)", "निगरानी में, अभी समस्या नहीं: {0} ({2} में से {1} लगातार जाँच में दिखी)"),
]]
EXACT.update({
    'Reported fixed. The 24-hour disconnect count still includes events from before the fix; it clears by itself once the device stays connected for 3 hours':
        'ठीक बताया गया। 24 घंटे की डिस्कनेक्ट गिनती में अभी सुधार से पहले की घटनाएँ शामिल हैं; डिवाइस 3 घंटे लगातार जुड़ा रहे तो यह अपने आप साफ़ हो जाएगी।',
})
EXACT.update({
    "The printing program could not read, or did not match, the passbook's barcode.":
        "प्रिंट प्रोग्राम पासबुक का बारकोड पढ़ नहीं पाया, या वह मेल नहीं खाया।",
})
