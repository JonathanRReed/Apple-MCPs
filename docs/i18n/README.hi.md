[English](../../README.md) | [简体中文](README.zh-CN.md) | हिन्दी | [Español](README.es.md) | [العربية](README.ar.md)

> यह मशीनी अनुवाद है। हिन्दी अच्छी तरह जानने वाले किसी व्यक्ति ने इसे अभी तक नहीं जाँचा है। कहीं अंतर हो, तो [अंग्रेज़ी README](../../README.md) को सही मानें। `setup`, त्रुटि संदेश और बाकी दस्तावेज़ केवल अंग्रेज़ी में हैं।

# Apple-MCPs

ये MCP सर्वर किसी AI ऐप को आपके Mac पर Apple के ऐप इस्तेमाल करने देते हैं। एक ही सर्वर ([Apple-Tools-MCP](../../Apple-Tools-MCP/README.md)) में दस ऐप शामिल हैं। यह केवल macOS पर चलता है और [MIT लाइसेंस](../../LICENSE) के तहत उपलब्ध है।

## आप क्या कह सकते हैं

- "गुरुवार को एक घंटे का खाली समय ढूँढो और माया को वही समय सुझाते हुए जवाब का ड्राफ़्ट बनाओ।"
- "आज सुबह मुझे किन चीज़ों पर ध्यान देना है?"
- "मुझे पाँच बजे डेंटिस्ट को फ़ोन करने की याद दिलाना।"

## इंस्टॉल करना

आपको [uv](https://docs.astral.sh/uv/getting-started/installation/), Xcode Command Line Tools (`xcode-select --install`) और Python 3.11 या उसके बाद का संस्करण चाहिए। Claude Code, Codex, Claude Desktop या Cursor को जोड़ने के लिए, या किसी और ऐप के लिए JSON पाने के लिए, यह एक कमांड चलाएँ:

```bash
uvx apple-tools-mcp setup
```

`setup` पूछता है कि कितना ऐक्सेस देना है, सेव करने से पहले बदलाव दिखाता है, और macOS की अनुमतियाँ देने में मदद करता है। ऐक्सेस के तीन स्तर हैं:

- `read` में असिस्टेंट केवल पढ़ सकता है और आपके ऐप में कुछ नहीं बदलता।
- `drafts` में वह मेल का ड्राफ़्ट बना सकता है और आइटम संपादित कर सकता है, लेकिन मेल और संदेश भेजना और शॉर्टकट चलाना बंद रहता है (वह फिर भी मेल, इवेंट और नोट मिटा सकता है)।
- `full` में वह भेज सकता है, बदल सकता है, मिटा सकता है और कोई भी शॉर्टकट चला सकता है।

अगर आप चाहते हैं कि आपका AI ऐप ही आपको रास्ता दिखाए, तो वैकल्पिक प्लगइन इंस्टॉल करें और उससे Apple Tools सेट अप करने को कहें। प्लगइन में सेटअप और अनुमतियों के लिए एक ही skill है, और सर्वर को `setup` ही जोड़ता है।

- Claude Code: `/plugin install apple-tools --marketplace JonathanRReed/Apple-MCPs`
- Codex: पहले `codex plugin marketplace add JonathanRReed/Apple-MCPs`, फिर `codex plugin add apple-tools@apple-mcps`

<details>
<summary>खुद जोड़ना</summary>

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
codex mcp add apple-tools -- uvx apple-tools-mcp
```

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"]
    }
  }
}
```

</details>

Claude Desktop में टर्मिनल के बिना इस्तेमाल करने के लिए [Releases](https://github.com/JonathanRReed/Apple-MCPs/releases) से `.mcpb` बंडल डाउनलोड करें, उस पर डबल-क्लिक करें, और Settings > Extensions > Apple Tools > Configure में सेटिंग बदलें। बंडल या `setup` में से एक ही इस्तेमाल करें, क्योंकि दोनों साथ होने पर हर टूल दो बार दिखता है।

बाद में अपडेट करने के लिए अपना AI ऐप फिर से शुरू करें। `uvx` लगभग दस मिनट के भीतर नया संस्करण अपने आप ले लेता है। किसी एक संस्करण पर बने रहने के लिए कॉन्फ़िगरेशन में `apple-tools-mcp` की जगह `apple-tools-mcp@1.4.0` लिखें।

## पहली बार चलाना और अनुमतियाँ

जब कोई टूल पहली बार किसी ऐप तक पहुँचता है, तो macOS पूछता है, और मंज़ूरी केवल आप दे सकते हैं। Mail, Notes और Messages की अनुमति उस ऐप को मिलती है जो सर्वर चला रहा है, इसलिए दूसरा AI ऐप फिर से पूछेगा। Calendar, Reminders और Contacts किसी सहायक प्रोग्राम के नाम से पूछ सकते हैं, जैसे Apple Calendar MCP Helper। संदेशों के इतिहास के लिए Full Disk Access (पूरी डिस्क का ऐक्सेस) चाहिए। macOS इसके लिए कभी नहीं पूछता, और इतिहास की ज़रूरत न हो तो आप इसे छोड़ सकते हैं। अपने Mac और सेटिंग की जाँच के लिए कभी भी `uvx apple-tools-mcp doctor` चलाएँ। यह कुछ नहीं बदलता।

## यह आपसे पूछे बिना क्या कर सकता है

अगर आप खुद जोड़ते हैं और डिफ़ॉल्ट सेटिंग नहीं बदलते, तो Messages भेज सकता है, Notes मिटा सकता है और Shortcuts कोई भी शॉर्टकट चला सकता है। Calendar, Mail, Reminders, Contacts, Files और System भी बदलाव कर सकते हैं। डिफ़ॉल्ट रूप से Mail ड्राफ़्ट सेव करता है और भेज नहीं सकता, लेकिन मिटा सकता है। Claude Desktop के बंडल में Mail डिफ़ॉल्ट रूप से भेज भी सकता है।

आप Mail और Messages के लिए पुष्टि के प्रॉम्प्ट चालू कर सकते हैं। ये डिफ़ॉल्ट रूप से बंद रहते हैं और इनके लिए ऐसा AI ऐप चाहिए जो MCP फ़ॉर्म दिखा सके। सुरक्षा मोड बदलावों को सीमित करते हैं, पढ़ने को कभी नहीं। सर्वर जो कुछ पढ़ता है, वह आपके AI ऐप के पास जाता है, और वह ऐप उसे अपने मॉडल प्रदाता को भेज सकता है। पूरी तालिका [SECURITY.md](../../SECURITY.md) में है।

## ऐप

| ऐप | क्या करता है | macOS का ऐक्सेस |
| --- | --- | --- |
| [Mail (मेल)](../../AppleMail-MCP/README.md) | खोजना, पढ़ना, ड्राफ़्ट बनाना, भेजना, दूसरी जगह ले जाना, मिटाना, अटैचमेंट सेव करना | Automation |
| [Calendar (कैलेंडर)](../../Apple-Calendar-MCP/README.md) | इवेंट पढ़ना, बनाना, बदलना, मिटाना, खाली समय ढूँढना | Calendars |
| [Reminders (रिमाइंडर)](../../AppleReminders-MCP/README.md) | रिमाइंडर और सूचियाँ पढ़ना, बनाना, बदलना, पूरा करना, मिटाना | Reminders |
| [Messages (संदेश)](../../AppleMessages-MCP/README.md) | इतिहास पढ़ना, संदेश और फ़ाइलें भेजना, पढ़ा हुआ चिह्नित करना | Automation, और इतिहास तथा फ़ाइलें भेजने के लिए Full Disk Access |
| [Contacts (संपर्क)](../../AppleContacts-MCP/README.md) | संपर्क खोजना, डुप्लिकेट ढूँढना, बनाना, बदलना, मिटाना | Contacts |
| [Notes (नोट्स)](../../AppleNotes-MCP/README.md) | नोट और फ़ोल्डर खोजना, पढ़ना, बनाना, बदलना, दूसरी जगह ले जाना, मिटाना | Automation |
| [Shortcuts (शॉर्टकट)](../../AppleShortcuts-MCP/README.md) | शॉर्टकट की सूची देखना, उन्हें देखना और चलाना | आम तौर पर कुछ नहीं |
| [Files (फ़ाइलें)](../../AppleFiles-MCP/README.md) | फ़ाइलों की सूची देखना, खोजना, पढ़ना, दूसरी जगह ले जाना, टैग लगाना, संपादित करना, खोलना | डिफ़ॉल्ट रूप से Desktop, Documents, Downloads और iCloud Drive |
| [System (सिस्टम)](../../AppleSystem-MCP/README.md) | Mac की जानकारी, क्लिपबोर्ड, सेटिंग, सूचनाएँ, अनुमति वाले ऐप का इंटरफ़ेस | कुछ कामों के लिए Accessibility या Automation |
| [Maps (नक़्शे)](../../AppleMaps-MCP/README.md) | जगहें खोजना, रास्ता पाना, Apple Maps खोलना | कुछ नहीं |

पाँच सर्वर पहली बार इस्तेमाल होने पर छोटे Swift सहायक प्रोग्राम बनाते हैं (Calendar, Reminders, Contacts, Maps और System)। वैकल्पिक टूल तब तक बंद रहते हैं जब तक आप उन्हें सेट न करें: [Photos, Music और Home के स्नैपशॉट](../../Apple-Tools-MCP/README.md#photos-music-and-home) और [Apple Health से एक्सपोर्ट किया गया डेटा](../../Apple-Tools-MCP/README.md#apple-health-and-fitness)।

## केवल एक ऐप, या छोटी टूल सूची

हर ऐप का अपना अलग पैकेज भी है, जैसे `uvx apple-mcp-mail`। पैकेज का सही नाम उसके README में है। अगर आपका AI ऐप सभी टूल कॉन्टेक्स्ट में लोड करता है, तो `APPLE_AGENT_MCP_TOOL_LIST=search` सेट करें, या `calendar,mail` जैसे ऐप के नाम दें। सूची में न दिखने वाले टूल को नाम से फिर भी बुलाया जा सकता है, इसलिए इससे केवल सूची छोटी होती है। यह सुरक्षा की सेटिंग नहीं है।

## HTTP पर टोकन ज़रूरी है

डिफ़ॉल्ट ट्रांसपोर्ट `stdio` है और उसे टोकन नहीं चाहिए। Streamable HTTP केवल इसी Mac के loopback पते पर सुनता है और हमेशा bearer टोकन माँगता है। सेटअप की जानकारी और Codex का कॉन्फ़िगरेशन [Streamable HTTP authentication](../../SECURITY.md#streamable-http-authentication) में है।

## लिंक

देखरेख: [Jonathan R. Reed](../../AUTHORS.md)। अनुमतियाँ और टेस्ट कैसे काम करते हैं, यह [केस स्टडी](https://jonathanrreed.com/projects/apple-mcps/) में बताया गया है।

ये पेज अंग्रेज़ी में हैं: [सुरक्षा](../../SECURITY.md) | [समस्याएँ सुलझाना](../troubleshooting.md) | [योगदान](../../CONTRIBUTING.md) | [बदलावों की सूची](../../CHANGELOG.md) | [MCP संगतता](../mcp-compatibility.md) | [प्रकाशन](../publishing.md) | [AI एजेंट के लिए](../../llms-install.md) | [ट्रेडमार्क सूचना](../../NOTICE.md)
