from pathlib import Path
import re
import xml.etree.ElementTree as ET

main = Path("mahi-build/app/src/main/java/com/mahi/assistant/MainActivity.kt")
s = main.read_text()

# Add the JavaScript bridge annotation import.
imp = "import android.webkit.JavascriptInterface"
if imp not in s:
    anchor = "import android.webkit.PermissionRequest"
    if anchor not in s:
        raise SystemExit("PermissionRequest import missing")
    s = s.replace(anchor, anchor + "\n" + imp, 1)

# Store a WebView camera permission request until Android responds.
builder = "    private fun buildVoiceFirstScreen() {"
if builder not in s:
    raise SystemExit("WebView builder not found")
if "pendingCameraRequest" not in s:
    s = s.replace(builder, "    private var pendingCameraRequest: PermissionRequest? = null\n\n" + builder, 1)

# Expose only the native voice-command entry point to the trusted Mahi page.
webview_line = "            settings.javaScriptEnabled = true"
if webview_line not in s:
    raise SystemExit("WebView JavaScript setting not found")
if 'addJavascriptInterface(MahiAndroidBridge(), "MahiAndroid")' not in s:
    s = s.replace(webview_line, webview_line + '\n            addJavascriptInterface(MahiAndroidBridge(), "MahiAndroid")', 1)

# Request CAMERA only when the page actually asks for video capture.
old_handler = """                override fun onPermissionRequest(request: PermissionRequest) {
                    runOnUiThread {
                        val audio = request.resources.filter { it == PermissionRequest.RESOURCE_AUDIO_CAPTURE }
                        if (audio.isNotEmpty() && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) request.grant(audio.toTypedArray()) else request.deny()
                    }
                }"""
new_handler = """                override fun onPermissionRequest(request: PermissionRequest) {
                    runOnUiThread {
                        if (request.resources.contains(PermissionRequest.RESOURCE_VIDEO_CAPTURE) &&
                            checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                            pendingCameraRequest = request
                            requestPermissions(arrayOf(Manifest.permission.CAMERA), 8421)
                            return@runOnUiThread
                        }
                        val allowed = request.resources.filter { resource ->
                            (resource == PermissionRequest.RESOURCE_AUDIO_CAPTURE &&
                                checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) ||
                            (resource == PermissionRequest.RESOURCE_VIDEO_CAPTURE &&
                                checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
                        }
                        if (allowed.isNotEmpty()) request.grant(allowed.toTypedArray()) else request.deny()
                    }
                }"""
if old_handler not in s:
    raise SystemExit("Original WebView permission handler not found")
s = s.replace(old_handler, new_handler, 1)

# Forward web voice commands to the existing Android call/WhatsApp handlers.
bridge = """    private inner class MahiAndroidBridge {
        @JavascriptInterface
        fun handleVoiceCommand(command: String) {
            if (command.isBlank() || command.length > 500) return
            runOnUiThread {
                if (!isFinishing && !isDestroyed) handleCommand(command)
            }
        }
    }

"""
rounded = "    private fun rounded"
if "private inner class MahiAndroidBridge" not in s:
    if rounded not in s:
        raise SystemExit("MainActivity insertion point not found")
    s = s.replace(rounded, bridge + rounded, 1)

# Complete the pending WebView request after the Android permission dialog.
start = s.index("    override fun onRequestPermissionsResult(")
end = s.index("    private fun startListening()", start)
callback = s[start:end]
if "requestCode == 8421" not in callback:
    close = """        }
    }

"""
    if close not in callback:
        raise SystemExit("Permission callback closing block not found")
    extra = """        } else if (requestCode == 8421) {
            val pending = pendingCameraRequest
            pendingCameraRequest = null
            if (pending != null && checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                pending.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
            } else {
                pending?.deny()
            }
        }
    }

"""
    callback = callback.replace(close, extra, 1)
    s = s[:start] + callback + s[end:]

# Restrict the privileged WebView to trusted Mahi HTTPS origins.
client_anchor = "                override fun onPageFinished(view: WebView, url: String) {"
guard = """                override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean {
                    val uri = Uri.parse(url)
                    val allowedHosts = setOf("mahi-bilingual-chat-companion-vct7.vercel.app", "mahi-bilingual-chat-companion.vercel.app", "mahi-bilingual-chat-companion.lovable.app")
                    if (uri.scheme == "https" && uri.host in allowedHosts) return false
                    try { startActivity(Intent(Intent.ACTION_VIEW, uri)) } catch (_: Exception) {}
                    return true
                }

"""
if "override fun shouldOverrideUrlLoading(view: WebView, url: String)" not in s:
    if client_anchor not in s: raise SystemExit("WebViewClient navigation insertion point not found")
    s = s.replace(client_anchor, guard + client_anchor, 1)

main.write_text(s)

# Declare camera capability without asking for it at app startup.
manifest = Path("mahi-build/app/src/main/AndroidManifest.xml")
xml = manifest.read_text()
permission = '    <uses-permission android:name="android.permission.CAMERA" />'
if permission not in xml:
    app = "    <application"
    if app not in xml:
        raise SystemExit("Manifest application element not found")
    xml = xml.replace(app, permission + "\n" + app, 1)
if "<queries>" not in xml:
    query_block = """    <queries>
        <package android:name="com.whatsapp" />
        <package android:name="com.whatsapp.w4b" />
    </queries>
"""
    xml = xml.replace("    <application", query_block + "    <application", 1)
xml = re.sub(r'android:allowBackup="true"', 'android:allowBackup="false"', xml, count=1)
manifest.write_text(xml)

print("Native command bridge added; camera permission is on demand; WebView navigation and backup hardened.")
