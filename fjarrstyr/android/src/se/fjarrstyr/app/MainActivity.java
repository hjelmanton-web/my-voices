package se.fjarrstyr.app;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.Color;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.MimeTypeMap;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.net.MalformedURLException;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Locale;

import org.json.JSONArray;
import org.json.JSONObject;

/** Asks for the PC's address once, then shows the app that the PC serves. */
public class MainActivity extends Activity {
    private static final int TIMEOUT_MS = 12000;
    private static final int LISTEN_MS = 30000;  // in case the speech service never answers
    private static final String TAILSCALE = "com.tailscale.ipn";

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable timeout = new Runnable() {
        @Override public void run() { failed(); }
    };
    private final Runnable tooLong = new Runnable() {
        @Override public void run() { if (recognizer != null) heard("[]"); }
    };
    private SharedPreferences prefs;
    private WebView web;
    private View setup;
    private EditText input;
    private TextView message;
    private Button connect;
    private boolean loading;
    private ValueCallback<Uri[]> picking;  // the page waits for files from the phone
    private String waitingDownload;
    private static final int PICK = 1, STORAGE = 2, SPEAK = 3, MICROPHONE = 4, TALK = 5;
    private boolean listening;
    private String speechLanguage;
    private SpeechRecognizer recognizer;  // while it listens inside the app
    private boolean listenSoon;  // opened with the Röst button on the home screen
    private boolean ready;  // the page has loaded, so it can be told things
    private String unheard;  // what was said before that
    private Talker talker;  // while the phone is the PC's microphone

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("fjarrstyr", MODE_PRIVATE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        FrameLayout root = new FrameLayout(this);
        web = createWeb();
        setup = createSetup();
        root.addView(web);
        root.addView(setup);
        setContentView(root);
        web.setVisibility(View.GONE);
        if (state == null) wasOpenedToListen(getIntent());
        try {
            getSystemService(ShortcutManager.class).setDynamicShortcuts(Collections.singletonList(voiceShortcut()));
        } catch (RuntimeException e) {  // only an extra way in
        }
        String saved = prefs.getString("address", null);
        if (saved != null) {
            input.setText(saved);
            load(saved);
        }
    }

    // ---------- first screen ----------

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private TextView text(String s, int size, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(size);
        t.setTextColor(color);
        return t;
    }

    private void add(LinearLayout parent, View v, int topMargin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(topMargin);
        parent.addView(v, p);
    }

    private View createSetup() {
        int bright = Color.rgb(0xf1, 0xf3, 0xf6), dim = Color.rgb(0xaa, 0xb3, 0xc0);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(48), dp(24), dp(24));

        add(box, text("Fjärrstyr", 28, bright), 0);
        add(box, text("Skriv adressen som visas i Fjärrstyr-fönstret på datorn. Den börjar med 100.", 16, dim), 8);

        input = new EditText(this);
        input.setHint("100.");
        input.setContentDescription("Datorns adress");
        input.setTextSize(22);
        input.setTextColor(bright);
        input.setHintTextColor(dim);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setImeOptions(EditorInfo.IME_ACTION_GO);
        input.setOnEditorActionListener(new TextView.OnEditorActionListener() {
            @Override public boolean onEditorAction(TextView v, int action, KeyEvent e) {
                if (e == null || e.getAction() == KeyEvent.ACTION_DOWN) submit();
                return true;
            }
        });
        add(box, input, 16);

        connect = new Button(this);
        connect.setText("Anslut");
        connect.setAllCaps(false);
        connect.setTextSize(17);
        connect.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { submit(); }
        });
        add(box, connect, 12);

        message = text("", 16, Color.rgb(0xff, 0xc2, 0x47));
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(box, message, 12);

        Button tailscale = new Button(this);
        tailscale.setText("Öppna Tailscale");
        tailscale.setAllCaps(false);
        tailscale.setTextSize(17);
        tailscale.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { openTailscale(); }
        });
        add(box, tailscale, 24);
        add(box, text("Tailscale måste vara igång i mobilen, och Starta.bat måste vara igång på datorn.", 14, dim), 8);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(box);
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        p.gravity = Gravity.CENTER_HORIZONTAL;
        scroll.setLayoutParams(p);
        return scroll;
    }

    void submit() {
        String address = Address.parse(input.getText().toString());
        if (address == null) {
            message.setText("Det där är ingen Tailscale-adress. Den ser ut ungefär så här: 100.101.102.103");
            return;
        }
        prefs.edit().putString("address", address).apply();
        InputMethodManager keyboard = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (keyboard != null) keyboard.hideSoftInputFromWindow(input.getWindowToken(), 0);
        load(address);
    }

    private void openTailscale() {
        Intent i = getPackageManager().getLaunchIntentForPackage(TAILSCALE);
        if (i == null) i = new Intent(Intent.ACTION_VIEW,
                Uri.parse("https://play.google.com/store/apps/details?id=" + TAILSCALE));
        try {
            startActivity(i);
        } catch (RuntimeException e) {
            message.setText("Tailscale gick inte att öppna. Öppna appen själv.");
        }
    }

    // ---------- the PC's page ----------

    private void load(String address) {
        loading = true;
        ready = false;
        connect.setEnabled(false);
        message.setText("Ansluter till datorn…");
        handler.removeCallbacks(timeout);
        handler.postDelayed(timeout, TIMEOUT_MS);
        web.loadUrl(address + "/");
    }

    private void showPage() {
        if (!loading) return;
        loading = false;
        handler.removeCallbacks(timeout);
        connect.setEnabled(true);
        message.setText("");
        setup.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.requestFocus();
    }

    private void showSetup(String text) {
        loading = ready = listening = false;
        unheard = null;
        stopRecognizer();
        stopTalking();
        handler.removeCallbacks(timeout);
        web.stopLoading();
        web.loadUrl("about:blank");  // closes the connection to the PC
        connect.setEnabled(true);
        message.setText(text);
        web.setVisibility(View.GONE);
        setup.setVisibility(View.VISIBLE);
    }

    void failed() {
        showSetup("Når inte datorn. Kolla att Tailscale är på i mobilen, att datorn är igång "
                + "och att adressen stämmer.");
    }

    private WebView createWeb() {
        WebView w = new WebView(this);
        w.setBackgroundColor(Color.BLACK);
        WebSettings s = w.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
        s.setUserAgentString(s.getUserAgentString() + " FjarrstyrApp/5");  // tells the page that files work
        w.setWebChromeClient(new WebChromeClient() {  // also needed for confirm()
            @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> done, FileChooserParams p) {
                if (picking != null) picking.onReceiveValue(null);
                picking = done;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(pick, PICK);
                } catch (ActivityNotFoundException e) {
                    picking = null;
                    return false;
                }
                return true;
            }
        });
        w.addJavascriptInterface(new Voice(), "FjarrstyrVoice");  // only the PC's own page is ever shown
        w.setDownloadListener(new DownloadListener() {
            @Override public void onDownloadStart(String url, String agent, String disposition, String type, long size) {
                download(url);
            }
        });
        w.setWebViewClient(new WebViewClient() {
            @SuppressWarnings("deprecation")
            @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
                // Never leave the PC's own page.
                return !url.startsWith(prefs.getString("address", "") + "/");
            }
            @Override public void onPageCommitVisible(WebView v, String url) {
                if (!"about:blank".equals(url)) showPage();
            }
            @Override public void onPageFinished(WebView v, String url) {
                if (ready || "about:blank".equals(url) || setup.getVisibility() == View.VISIBLE && !loading) return;
                ready = true;
                if (listening) tell("window.onListening && onListening()");
                if (unheard != null) tell("onHeard(" + unheard + ")");
                unheard = null;
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) failed();
            }
            @Override public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
                if (r.isForMainFrame()) failed();
            }
            @Override public void onReceivedSslError(WebView v, SslErrorHandler h, SslError e) {
                h.cancel();
                failed();
            }
        });
        return w;
    }

    // ---------- voice ----------

    /** What the page can ask the app to do. */
    private class Voice {
        @JavascriptInterface public void listen(final String language) {
            handler.post(new Runnable() {
                @Override public void run() { startListening(language); }
            });
        }

        /** Done talking: don't wait for silence. */
        @JavascriptInterface public void stop() {
            handler.post(new Runnable() {
                @Override public void run() { if (recognizer != null) recognizer.stopListening(); }
            });
        }

        /** The language to listen for next time the Röst button on the home screen is used. */
        @JavascriptInterface public void language(String language) {
            prefs.edit().putString("language", language).apply();
        }

        /** Put a Röst button on the home screen. */
        @JavascriptInterface public void pin() {
            handler.post(new Runnable() {
                @Override public void run() { pinVoice(); }
            });
        }

        /** Be the PC's microphone, or no longer. */
        @JavascriptInterface public void talk(final boolean on) {
            handler.post(new Runnable() {
                @Override public void run() { if (on) startTalking(); else stopTalking(); }
            });
        }
    }

    /** Runs this in the page. */
    private void tell(String script) {
        web.evaluateJavascript(script, null);
    }

    /** The Röst button for the home screen. It opens the app and listens at once. */
    private ShortcutInfo voiceShortcut() {
        Intent open = new Intent(Intent.ACTION_VIEW).setClassName(this, "se.fjarrstyr.app.Listen");
        return new ShortcutInfo.Builder(this, "voice").setShortLabel("Röst").setLongLabel("Säg ett kommando")
                .setIcon(Icon.createWithResource(this, R.mipmap.voice)).setIntent(open).build();
    }

    private void pinVoice() {
        try {
            ShortcutManager shortcuts = getSystemService(ShortcutManager.class);
            if (shortcuts.isRequestPinShortcutSupported() && shortcuts.requestPinShortcut(voiceShortcut(), null)) return;
        } catch (RuntimeException e) {  // some phones forbid it
        }
        Toast.makeText(this, "Mobilen tillåter det inte härifrån. Håll in Fjärrstyr-ikonen på hemskärmen och dra ut Röst.",
                Toast.LENGTH_LONG).show();
    }

    private void wasOpenedToListen(Intent intent) {
        boolean again = (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0;
        if (again || intent.getComponent() == null || !intent.getComponent().getClassName().endsWith(".Listen")) return;
        listenSoon = prefs.getString("address", null) != null;
    }

    private void listenNow() {
        listenSoon = false;
        if (listening) return;
        // Without a page there is nobody to tell, so get one while the user talks.
        if (!ready && !loading) load(prefs.getString("address", ""));
        String usual = Locale.getDefault().getLanguage().equals("sv") ? "sv-SE" : "en-US";
        startListening(prefs.getString("language", usual));
        if (!ready) message.setText("Lyssnar… Säg vad datorn ska göra.");
        else tell("window.onListening && onListening()");
    }

    private void startTalking() {
        if (talker != null) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, TALK);
            return;
        }
        String address = prefs.getString("address", "");
        final Talker[] mine = {null};
        try {
            talker = mine[0] = new Talker(new URL(address), CookieManager.getInstance().getCookie(address), new Talker.Listener() {
                @Override public void started() { report(true, null); }
                @Override public void ended(String why) { report(false, why); }
                private void report(final boolean on, final String why) {
                    handler.post(new Runnable() {
                        @Override public void run() {
                            if (talker != mine[0]) return;
                            if (!on) talker = null;
                            tell("onTalk(" + on + "," + (why == null ? "null" : JSONObject.quote(why)) + ")");
                        }
                    });
                }
            });
        } catch (MalformedURLException e) {
            return;
        }
        talker.pause(listening);
        talker.start();
    }

    private void stopTalking() {
        if (talker != null) talker.finish();
    }

    private void startListening(String language) {
        if (listening) return;
        listening = true;
        if (talker != null) talker.pause(true);  // commands are not for the one you talk to
        speechLanguage = language;
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            listenInWindow();
        } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, MICROPHONE);
        } else {
            listenHere();
        }
    }

    /** Listens inside the app until it goes quiet. */
    private void listenHere() {
        try {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this);
            recognizer.setRecognitionListener(new Listener());
            recognizer.startListening(speechIntent().putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true));
            handler.postDelayed(tooLong, LISTEN_MS);
        } catch (RuntimeException e) {
            listenInWindow();
        }
    }

    private void stopRecognizer() {
        handler.removeCallbacks(tooLong);
        if (recognizer != null) recognizer.destroy();
        recognizer = null;
    }

    private class Listener implements RecognitionListener {
        @Override public void onReadyForSpeech(Bundle b) {
            handler.removeCallbacks(tooLong);  // the time it took to get ready doesn't count
            if (recognizer != null) handler.postDelayed(tooLong, LISTEN_MS);
            hearing("");
        }
        @Override public void onPartialResults(Bundle b) {
            ArrayList<String> texts = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
            if (texts != null && !texts.isEmpty()) hearing(texts.get(0));
        }
        @Override public void onResults(Bundle b) {
            if (recognizer == null) return;
            ArrayList<String> texts = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
            heard(texts == null ? "[]" : new JSONArray(texts).toString());
        }
        @Override public void onError(int error) {
            if (recognizer == null) return;  // it has already answered
            if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) {
                heard("[]");
            } else {  // some phones only let their own window listen
                stopRecognizer();
                listenInWindow();
            }
        }
        @Override public void onBeginningOfSpeech() { }
        @Override public void onEndOfSpeech() { }
        @Override public void onRmsChanged(float level) { }
        @Override public void onBufferReceived(byte[] sound) { }
        @Override public void onEvent(int type, Bundle b) { }
    }

    /** What it has heard so far. */
    private void hearing(String text) {
        if (recognizer == null) return;
        if (ready) tell("window.onHearing && onHearing(" + JSONObject.quote(text) + ")");
        else if (!text.isEmpty()) message.setText("Lyssnar… ”" + text + "”");
    }

    private Intent speechIntent() {
        return new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, speechLanguage)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, speechLanguage)
                .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, getPackageName())
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5)
                .putExtra(RecognizerIntent.EXTRA_PROMPT, "Vad ska datorn göra?");
    }

    /** The phone's own "speak now" window. It works without access to the microphone. */
    private void listenInWindow() {
        try {
            startActivityForResult(speechIntent(), SPEAK);
        } catch (RuntimeException e) {
            heard("null");
        }
    }

    private void heard(String texts) {
        stopRecognizer();
        if (!listening) return;  // it was called off
        listening = false;
        if (talker != null) talker.pause(false);
        if (ready) {
            tell("onHeard(" + texts + ")");
        } else {
            unheard = texts;
            message.setText("Ansluter till datorn…");
        }
    }

    // ---------- files ----------

    @Override protected void onActivityResult(int request, int result, Intent data) {
        if (request == SPEAK) {
            ArrayList<String> texts = result == RESULT_OK && data != null
                    ? data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS) : null;
            heard(texts == null ? "[]" : new JSONArray(texts).toString());
            return;
        }
        if (request != PICK || picking == null) return;
        Uri[] files = null;
        if (result == RESULT_OK && data != null) {
            ClipData many = data.getClipData();
            if (many != null) {
                files = new Uri[many.getItemCount()];
                for (int i = 0; i < files.length; i++) files[i] = many.getItemAt(i).getUri();
            } else if (data.getData() != null) {
                files = new Uri[] {data.getData()};
            }
        }
        picking.onReceiveValue(files);
        picking = null;
    }

    /** Lets Android fetch a file from the PC into the phone's Downloads folder. */
    private void download(String url) {
        if (!url.startsWith(prefs.getString("address", "") + "/api/file?")) return;
        if (Build.VERSION.SDK_INT < 29
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            waitingDownload = url;
            requestPermissions(new String[] {Manifest.permission.WRITE_EXTERNAL_STORAGE}, STORAGE);
            return;
        }
        String path = Uri.parse(url.replace("+", "%20")).getQueryParameter("path");
        String name = path == null ? "" : path.substring(path.lastIndexOf('/') + 1);
        if (name.isEmpty()) return;
        try {
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null) r.addRequestHeader("Cookie", cookie);
            int dot = name.lastIndexOf('.');
            String type = dot < 0 ? null
                    : MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substring(dot + 1).toLowerCase());
            if (type != null) r.setMimeType(type);
            r.setTitle(name);
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(r);
            Toast.makeText(this, "Hämtar " + name, Toast.LENGTH_SHORT).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, "Det gick inte att hämta filen.", Toast.LENGTH_LONG).show();
        }
    }

    @Override public void onRequestPermissionsResult(int request, String[] names, int[] results) {
        if (request == MICROPHONE) {
            if (!listening) return;
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) listenHere();
            else listenInWindow();
            return;
        }
        if (request == TALK) {
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) startTalking();
            else tell("onTalk(false, 'Fjärrstyr får inte använda mikrofonen. Tillåt det i mobilens inställningar för appen.')");
            return;
        }
        String url = waitingDownload;
        waitingDownload = null;
        if (request == STORAGE && url != null && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            download(url);
        }
    }

    // ---------- lifecycle ----------

    @Override protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();  // remember the pairing
        if (!listening) web.onPause();  // the page then stops the picture, so it uses no mobile data
    }

    @Override protected void onResume() {
        super.onResume();
        web.onResume();
        if (listenSoon) listenNow();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        wasOpenedToListen(intent);
    }

    @Override protected void onStop() {
        super.onStop();
        stopTalking();  // the same for the PC's microphone
        if (recognizer != null) {  // never listen when the app isn't on the screen
            heard("[]");
            web.onPause();
        }
    }

    @Override protected void onDestroy() {
        stopRecognizer();
        stopTalking();
        talker = null;
        handler.removeCallbacks(timeout);
        web.destroy();
        super.onDestroy();
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() {
        if (setup.getVisibility() == View.VISIBLE) super.onBackPressed();
        else showSetup("");
    }
}
