package se.fjarrstyr.app;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.SslErrorHandler;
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

/** Asks for the PC's address once, then shows the app that the PC serves. */
public class MainActivity extends Activity {
    private static final int TIMEOUT_MS = 12000;
    private static final String TAILSCALE = "com.tailscale.ipn";

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable timeout = new Runnable() {
        @Override public void run() { failed(); }
    };
    private SharedPreferences prefs;
    private WebView web;
    private View setup;
    private EditText input;
    private TextView message;
    private Button connect;
    private boolean loading;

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
        loading = false;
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
        w.setWebChromeClient(new WebChromeClient());  // needed for confirm()
        w.setWebViewClient(new WebViewClient() {
            @SuppressWarnings("deprecation")
            @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
                // Never leave the PC's own page.
                return !url.startsWith(prefs.getString("address", "") + "/");
            }
            @Override public void onPageCommitVisible(WebView v, String url) {
                if (!"about:blank".equals(url)) showPage();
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

    // ---------- lifecycle ----------

    @Override protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();  // remember the pairing
        web.onPause();  // the page then stops the picture, so it uses no mobile data
    }

    @Override protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override protected void onDestroy() {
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
