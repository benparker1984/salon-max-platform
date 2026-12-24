package uk.co.salonmax.customer;

import android.app.*;
import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import android.os.*;
import android.content.*;
import android.graphics.Color;
import android.net.Uri;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import org.json.JSONObject;
import java.net.URL;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

/** Native Android container for the same salon-scoped customer portal used on iPhone. */
public final class MainActivity extends ComponentActivity {
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private WebView web;
    private FrameLayout content;
    private TextView status;
    private Button back, refresh;
    private String salon = "";
    private boolean binding;
    
    private boolean destroyed;
    private static final String ORIGIN = "https://www.salonmax.co.uk";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        salon = getPreferences(MODE_PRIVATE).getString("salonCode", "");
        if (!SalonScope.validCode(salon)) salon = "";
        LinearLayout root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setBackgroundColor(Color.WHITE);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else { v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(), insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom()); }
            return insets;
        });
        LinearLayout toolbar = new LinearLayout(this); toolbar.setGravity(Gravity.CENTER_VERTICAL);
        back = new Button(this); back.setText("Back"); back.setContentDescription("Go back"); back.setOnClickListener(v -> goBack()); toolbar.addView(back);
        TextView title = new TextView(this); title.setText("Salon Max"); title.setTextSize(20); toolbar.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        refresh = new Button(this); refresh.setText("Refresh"); refresh.setOnClickListener(v -> { if (web != null) { showWeb(); web.reload(); } }); toolbar.addView(refresh);
        root.addView(toolbar);
        status = new TextView(this); status.setPadding(16, 8, 16, 8); status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE); root.addView(status);
        content = new FrameLayout(this); root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1)); setContentView(root);
        if (salon.isEmpty()) showSetup(); else openPortal();
        handleEntry(getIntent());
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() { goBack(); }
        });
    }
    private void showSetup() {
        content.removeAllViews(); back.setEnabled(false); refresh.setEnabled(false); status.setText("");
        LinearLayout box = new LinearLayout(this); box.setOrientation(LinearLayout.VERTICAL); box.setPadding(32, 36, 32, 32);
        TextView help = new TextView(this); help.setText("Scan your salonÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢s QR code with your phone camera, or enter the salon code they gave you. Only your salon will appear here."); help.setTextSize(18); box.addView(help);
        EditText input = new EditText(this); input.setSingleLine(true); input.setHint("Salon code"); input.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS); box.addView(input);
        Button open = new Button(this); open.setText("Open my salon"); open.setOnClickListener(v -> bindSalon(input.getText().toString().trim())); box.addView(open); content.addView(box);
    }
    private void bindSalon(String code) {
        if (!SalonScope.validCode(code)) { status.setText("Check the salon code with your salon."); return; }
        if (!salon.isEmpty()) {
            if (!salon.equals(code)) new AlertDialog.Builder(this).setTitle("Your salon").setMessage("This app is already linked to your salon. A code for another business cannot change your account or minutes.").setPositiveButton("OK", null).show();
            else if (web != null) web.reload();
            return;
        }
        if (binding) return;
        binding = true; status.setText("Checking your salonÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€šÃ‚Â¦");
        executor.execute(() -> {
            boolean valid = false;
            HttpURLConnection connection = null;
            try {
                URL url = new URL(ORIGIN + "/salon/" + code + "/manifest.webmanifest");
                connection = (HttpURLConnection) url.openConnection(); connection.setInstanceFollowRedirects(false); connection.setConnectTimeout(15000); connection.setReadTimeout(15000);
                if (connection.getResponseCode() == 200) {
                    java.io.ByteArrayOutputStream buffer = new java.io.ByteArrayOutputStream();
                    try (java.io.InputStream stream = connection.getInputStream()) {
                        byte[] chunk = new byte[4096]; int count;
                        while (buffer.size() <= 65536 && (count = stream.read(chunk)) != -1) buffer.write(chunk, 0, count);
                    }
                    byte[] data = buffer.toByteArray();
                    if (data.length <= 65536) valid = new JSONObject(new String(data, StandardCharsets.UTF_8)).optString("id").equals("/salon/" + code + "/");
                }
            } catch (Exception ignored) { }
            finally { if (connection != null) connection.disconnect(); }
            boolean accepted = valid;
            ui.post(() -> {
                if (destroyed) return;
                binding = false;
                if (!accepted) { status.setText("Unable to verify your salon. Check the code and connection, then try again."); return; }
                salon = code; getPreferences(MODE_PRIVATE).edit().putString("salonCode", code).apply(); openPortal();
            });
        });
    }
    private void openPortal() {
        web = new WebView(this);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false); settings.setAllowContentAccess(false); settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setSupportMultipleWindows(false); settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE); settings.setMediaPlaybackRequiresUserGesture(true);
        CookieManager.getInstance().setAcceptCookie(true); CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                if (!req.isForMainFrame()) return !SalonScope.allows(req.getUrl().toString(), salon);
                String url = req.getUrl().toString();
                if (SalonScope.allows(url, salon)) return false;
                if (SalonScope.externalCheckout(url) || (req.hasGesture() && SalonScope.externalHelp(url))) { launchExternal(req.getUrl()); return true; }
                if (req.hasGesture() && "mailto".equals(req.getUrl().getScheme())) launchExternal(req.getUrl());
                return true;
            }
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) { status.setText("Connecting to your salonÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€šÃ‚Â¦"); }
            @Override public void onPageFinished(WebView view, String url) {
                status.setText(""); back.setEnabled(view.canGoBack()); CookieManager.getInstance().flush();
                
                if (url.contains("/customer/deletion-status/") || url.endsWith("/customer/information/account-deleted")) {
                    CookieManager.getInstance().removeAllCookies(null); WebStorage.getInstance().deleteAllData(); view.clearCache(true); view.clearHistory(); CookieManager.getInstance().flush();
                }
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError error) { if (req.isForMainFrame()) showFailure(); }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest req, WebResourceResponse response) { if (req.isForMainFrame() && response.getStatusCode() >= 500) showFailure(); }
            @Override public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, android.net.http.SslError error) { handler.cancel(); showFailure(); }
        });
        showWeb(); web.loadUrl(SalonScope.portal(salon)); refresh.setEnabled(true);
    }
    private void showWeb() { content.removeAllViews(); if (web != null) content.addView(web, new FrameLayout.LayoutParams(-1, -1)); }
    private void showFailure() {
        status.setText("Unable to connect"); content.removeAllViews();
        LinearLayout box = new LinearLayout(this); box.setOrientation(LinearLayout.VERTICAL); box.setPadding(32, 32, 32, 32);
        TextView message = new TextView(this); message.setText("Check your connection and try again. If a purchase was interrupted, check your account before ordering again."); message.setTextSize(18); box.addView(message);
        Button retry = new Button(this); retry.setText("Try again"); retry.setOnClickListener(v -> { showWeb(); web.loadUrl(SalonScope.portal(salon)); }); box.addView(retry); content.addView(box);
    }
    private void launchExternal(Uri uri) {
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE)); }
        catch (ActivityNotFoundException e) { status.setText("No app is available to open this link."); }
    }
    private void handleEntry(Intent intent) {
        if (intent == null || intent.getData() == null) return;
        String code = SalonScope.entryCode(intent.getData().toString());
        if (code != null) bindSalon(code);
    }
    @Override protected void onNewIntent(Intent intent) { super.onNewIntent(intent); setIntent(intent); handleEntry(intent); }
    private void goBack() { if (web != null && web.canGoBack()) web.goBack(); else finish(); }
    @Override protected void onDestroy() { destroyed = true; executor.shutdownNow(); if (web != null) { content.removeAllViews(); web.destroy(); } super.onDestroy(); }
}
