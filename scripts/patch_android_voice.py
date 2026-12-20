from pathlib import Path
import re

p = Path("mahi-build/app/src/main/java/com/mahi/assistant/MainActivity.kt")
s = p.read_text()

# The legacy recognizer in the original activity also auto-started from onResume.
# The WebView now owns the single voice session; remove the competing native loop.
old_resume = "override fun onResume() { super.onResume(); screenActive = true; if (::status.isInitialized && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) scheduleRestart(500) }"
new_resume = "override fun onResume() { super.onResume(); screenActive = true }"
if old_resume in s:
    s = s.replace(old_resume, new_resume, 1)
old_pause = "override fun onPause() { screenActive = false; super.onPause(); listening = false; try { recognizer?.cancel() } catch (_: Exception) {} }"
new_pause = "override fun onPause() { screenActive = false; stopWebVoiceRecognition(); super.onPause(); listening = false; try { recognizer?.cancel() } catch (_: Exception) {} }"
if old_pause in s:
    s = s.replace(old_pause, new_pause, 1)

# Do not request or start microphone recognition during app startup.
s = s.replace("        requestNeededPermissions()", "        // Permissions are requested when the user taps the matching feature.")

# Keep a reference to the WebView so native recognition can return its transcript.
if "private var mahiWebView: WebView? = null" not in s:
    anchor = "    private var pendingCameraRequest: PermissionRequest? = null"
    if anchor not in s:
        raise SystemExit("WebView permission patch marker missing")
    s = s.replace(anchor, anchor + "\n    private var mahiWebView: WebView? = null\n    private var webRecognizer: SpeechRecognizer? = null\n    private var pendingWebVoiceLocale: String? = null\n    private var pendingContactCommand: String? = null", 1)

s = s.replace("        setContentView(web)", "        mahiWebView = web\n        setContentView(web)", 1)

# The webpage owns the microphone button. Do not start a second hidden listener on app launch.
s = s.replace(
    "if (needed.isNotEmpty()) requestPermissions(needed.toTypedArray(), REQ_PERMISSIONS)",
    "if (needed.isNotEmpty()) requestPermissions(needed.toTypedArray(), REQ_PERMISSIONS)",
    1,
)
# Extend the JavaScript bridge: recognition starts only after the user taps the webpage mic.
old_bridge = """    private inner class MahiAndroidBridge {
        @JavascriptInterface
        fun handleVoiceCommand(command: String) {
            if (command.isBlank() || command.length > 500) return
            runOnUiThread {
                if (!isFinishing && !isDestroyed) handleCommand(command)
            }
        }
    }"""
new_bridge = """    private inner class MahiAndroidBridge {
        @JavascriptInterface
        fun handleVoiceCommand(command: String) {
            if (command.isBlank() || command.length > 500) return
            runOnUiThread {
                if (!isFinishing && !isDestroyed) handleCommand(command)
            }
        }

        @JavascriptInterface
        fun startListening(locale: String) {
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                    pendingWebVoiceLocale = locale
                    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 8422)
                } else {
                    startWebVoiceRecognition(locale)
                }
            }
        }

        @JavascriptInterface
        fun stopListening() {
            runOnUiThread { stopWebVoiceRecognition() }
        }

        @JavascriptInterface
        fun speakText(text: String, locale: String) {
            if (text.isBlank() || text.length > 5000) return
            runOnUiThread {
                try {
                    val requested = if (locale.startsWith("ur", true)) Locale("ur", "PK") else Locale("en", "PK")
                    val languageResult = tts.setLanguage(requested)
                    if (languageResult == TextToSpeech.LANG_MISSING_DATA || languageResult == TextToSpeech.LANG_NOT_SUPPORTED) {
                        tts.setLanguage(if (locale.startsWith("ur", true)) Locale("ur") else Locale.US)
                    }
                    // Prefer an installed feminine Urdu voice when the Android TTS engine exposes one.
                    // Voice names vary by engine/device, so keep a safe language-matched fallback.
                    val languageVoices = tts.voices?.filter {
                        it.locale.language.equals(requested.language, ignoreCase = true)
                    } ?: emptyList()
                    val preferredFemaleVoice = languageVoices.firstOrNull {
                        Regex("female|woman|uzma|mahnoor|asma|noor|sara|sarah|fatima|hira|aisha|ayesha|sana", RegexOption.IGNORE_CASE)
                            .containsMatchIn(it.name)
                    } ?: languageVoices.firstOrNull {
                        it.locale.country.equals("PK", ignoreCase = true)
                    } ?: languageVoices.firstOrNull()
                    if (preferredFemaleVoice != null) tts.voice = preferredFemaleVoice
                    // A slightly slower pace and gentle pitch lift soften the delivery;
                    // the actual voice character still depends on voices installed on the phone.
                    tts.setSpeechRate(0.94f)
                    tts.setPitch(1.10f)
                    tts.setOnUtteranceProgressListener(object : android.speech.tts.UtteranceProgressListener() {
                        override fun onStart(utteranceId: String?) {}
                        override fun onDone(utteranceId: String?) {
                            runOnUiThread { mahiWebView?.evaluateJavascript("window.dispatchEvent(new Event('mahi-native-speech-ended'))", null) }
                        }
                        override fun onError(utteranceId: String?) {
                            runOnUiThread { mahiWebView?.evaluateJavascript("window.dispatchEvent(new Event('mahi-native-speech-ended'))", null) }
                        }
                    })
                    tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "MAHI_REPLY_" + System.currentTimeMillis())
                } catch (_: Exception) {
                    mahiWebView?.evaluateJavascript("window.dispatchEvent(new Event('mahi-native-speech-ended'))", null)
                }
            }
        }

        @JavascriptInterface
        fun stopSpeaking() {
            runOnUiThread {
                tts.stop()
                mahiWebView?.evaluateJavascript("window.dispatchEvent(new Event('mahi-native-speech-ended'))", null)
            }
        }
    }"""
if old_bridge not in s:
    raise SystemExit("Native JavaScript bridge block not found")
s = s.replace(old_bridge, new_bridge, 1)

# Replace the legacy permission callback: it must never start the old always-on listener.
callback_pattern = r"    override fun onRequestPermissionsResult\(requestCode: Int, permissions: Array<out String>, results: IntArray\) \{.*?\n    \}"
callback_replacement = """    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        if (requestCode == 8422) {
            val locale = pendingWebVoiceLocale
            pendingWebVoiceLocale = null
            if (results.isNotEmpty() && results[0] == PackageManager.PERMISSION_GRANTED && locale != null) {
                startWebVoiceRecognition(locale)
            } else {
                dispatchWebTranscript("denied")
            }
        } else if (requestCode == 8421) {
            val pending = pendingCameraRequest
            pendingCameraRequest = null
            if (pending != null && checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                pending.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
            } else {
                pending?.deny()
            }
        } else if (requestCode == 8423) {
            val command = pendingContactCommand
            pendingContactCommand = null
            if (results.isNotEmpty() && results[0] == PackageManager.PERMISSION_GRANTED && !command.isNullOrBlank()) {
                handleCommand(command)
            } else {
                speak("Contacts ki permission zaroori hai. Android Settings mein Mahi ko Contacts access dein.")
            }
        }
    }"""
s, callback_count = re.subn(callback_pattern, callback_replacement, s, count=1, flags=re.S)
if callback_count != 1:
    raise SystemExit("Could not replace legacy microphone permission callback")

# Request Contacts only when a voice command actually needs a contact.
contact_gate = """        if ((q.contains("whatsapp") || q.contains("wtsapp") || q.contains("what's app") ||
             q.contains("واٹس ایپ") || q.contains("واٹس اپ") ||
             q.contains("call") || q.contains("phone") || q.contains("کال") || q.contains("فون")) &&
            checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            pendingContactCommand = command
            requestPermissions(arrayOf(Manifest.permission.READ_CONTACTS), 8423)
            speak("Contacts access ki ijazat dein, phir main aapka kaam jari rakhungi.")
            return
        }
"""
dispatch_anchor = '        val q = command.lowercase(Locale.ROOT)\n        when {'
if contact_gate not in s:
    if dispatch_anchor not in s:
        raise SystemExit("Could not find command routing point for Contacts permission")
    s = s.replace(dispatch_anchor, '        val q = command.lowercase(Locale.ROOT)\n' + contact_gate + '        when {', 1)

s = s.replace(
    'q.contains("whatsapp") || q.contains("واٹس ایپ") || q.contains("واٹس اپ") -> handleWhatsApp(command)',
    'q.contains("whatsapp") || q.contains("wtsapp") || q.contains("واٹس ایپ") || q.contains("واٹس اپ") -> handleWhatsApp(command)'
)

helper = r"""    private fun extractContactName(command: String): String {
        val patterns = listOf(
            Regex("(?iu)(?:mere\\s+liye|mery\\s+liye|meray\\s+liye)\\s+([\\p{L}][\\p{L}\\p{M}0-9'-]{1,30})\\s+ko"),
            Regex("(?iu)([\\p{L}][\\p{L}\\p{M}0-9'-]{1,30})\\s+ko\\s+(?:whatsapp|wtsapp|message|msg|call|phone)"),
            Regex("(?iu)(?:to|for)\\s+([\\p{L}][\\p{L}\\p{M}0-9'-]{1,30})"),
            Regex("(?iu)(?:whatsapp|wtsapp|واٹس\\s*ایپ|واٹس\\s*اپ)\\s+(?:pe|par|per)\\s+(?:mere\\s+liye\\s+|mery\\s+liye\\s+)?([\\p{L}][\\p{L}\\p{M}0-9'-]{1,30})\\s+ko")
        )
        for (pattern in patterns) {
            val match = pattern.find(command)
            if (match != null) return match.groupValues[1].trim()
        }
        return extractPerson(command, listOf("whatsapp", "wtsapp", "what's app", "واٹس ایپ", "واٹس اپ", "ko message", "ko msg", "message bhejo", "msg bhejo"))
    }

"""
if "private fun extractContactName(command: String)" not in s:
    s = s.replace('    private fun extractPerson(command: String, markers: List<String>): String {', helper + '    private fun extractPerson(command: String, markers: List<String>): String {', 1)
s = s.replace(
    'val name = extractPerson(command, listOf("whatsapp", "واٹس ایپ", "واٹس اپ", "ko message", "ko msg", "message bhejo", "msg bhejo"))',
    'val name = extractContactName(command)'
)

s = s.replace(
    'val name = extractPerson(command, listOf("call", "phone", "ko call", "ko phone", "کال", "فون", "milao", "karo"))',
    'val name = extractContactName(command)'
)

s = s.replace(
    'Regex("(?i)(?:message|msg)\\\\s+(?:bhejo|send(?:\\\\s+kar(?:\\\\s+do)?)?)\\\\s*[:,-]?\\\\s*(.+)$"),',
    'Regex("(?iu)(?:message|msg)\\\\s+(?:bhejo|send|karo|kry|krdo|kar\\\\s+do|likho|likh\\\\s+do)\\\\s*(?:ke|that)?\\\\s*[:,-]?\\\\s*(.+)$"),'
)
s = s.replace(
    'Regex("(?i)(?:likho|keh\\\\s+do)\\\\s*[:,-]?\\\\s*(.+)$"),',
    'Regex("(?iu)(?:likho|likh\\\\s+do|keh\\\\s+do|bolo|batao)\\\\s*[:,-]?\\\\s*(.+)$"),'
)

methods = """    private fun dispatchWebTranscript(statusValue: String, textValue: String = "") {
        val detail = JSONObject().put("status", statusValue).put("text", textValue)
        val js = "window.dispatchEvent(new CustomEvent('mahi-native-transcript',{detail:$detail}));"
        mahiWebView?.post { mahiWebView?.evaluateJavascript(js, null) }
    }

    private fun stopWebVoiceRecognition() {
        webRecognizer?.cancel()
        webRecognizer?.destroy()
        webRecognizer = null
    }

    private fun startWebVoiceRecognition(locale: String) {
        stopWebVoiceRecognition()
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingWebVoiceLocale = locale
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 8422)
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            dispatchWebTranscript("failed")
            return
        }
        try {
            val sr = SpeechRecognizer.createSpeechRecognizer(this)
            webRecognizer = sr
            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onError(error: Int) {
                    dispatchWebTranscript(if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) "denied" else "nothing")
                    stopWebVoiceRecognition()
                }
                override fun onResults(results: Bundle?) {
                    val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                    dispatchWebTranscript(if (spoken.isBlank()) "nothing" else "heard", spoken)
                    stopWebVoiceRecognition()
                }
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                // Urdu is primary; supported Android speech services may switch to English for English commands.
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ur-PK")
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "ur-PK")
                putExtra("android.speech.extra.ENABLE_LANGUAGE_DETECTION", true)
                putExtra("android.speech.extra.ENABLE_LANGUAGE_SWITCH", "balanced")
                putStringArrayListExtra("android.speech.extra.LANGUAGE_SWITCH_ALLOWED_LANGUAGES", arrayListOf("ur-PK", "en-PK", "en-US"))
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            }
            sr.startListening(intent)
        } catch (_: Exception) {
            stopWebVoiceRecognition()
            dispatchWebTranscript("failed")
        }
    }

"""
marker = "    private fun rounded"
if methods not in s:
    if marker not in s:
        raise SystemExit("Native method insertion point not found")
    s = s.replace(marker, methods + marker, 1)

# Release the tap-to-listen recognizer when the activity is destroyed.
if "stopWebVoiceRecognition()" not in s[s.find("override fun onDestroy"):]:
    destroy = s.find("override fun onDestroy")
    if destroy >= 0:
        close = s.find("\n    }", destroy)
        if close >= 0:
            s = s[:close] + "\n        stopWebVoiceRecognition()" + s[close:]

lines = s.splitlines()
print("\\n".join(f"{i + 1}: {lines[i]}" for i in range(194, min(214, len(lines)))))
p.write_text(s)
print("Native microphone starts only from the visible mic button; Android Urdu TTS now speaks Mahi replies.")
