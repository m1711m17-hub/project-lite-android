package com.projectlite.mobile;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
  private WebView web;
  private final Handler handler = new Handler(Looper.getMainLooper());
  @Override public void onCreate(Bundle state) {
    super.onCreate(state);
    web = new WebView(this); setContentView(web);
    WebSettings s = web.getSettings(); s.setJavaScriptEnabled(true); s.setDomStorageEnabled(true);
    s.setAllowFileAccess(true); s.setLoadsImagesAutomatically(true);
    web.setWebViewClient(new WebViewClient()); web.setWebChromeClient(new WebChromeClient());
    try {
      if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
      Python.getInstance().getModule("app").callAttr("start_server", getFilesDir().getAbsolutePath() + "/project-lite-data");
      waitForServer(0);
    } catch (Exception e) {
      Toast.makeText(this, "تعذر تشغيل محرك التطبيق: " + e.getMessage(), Toast.LENGTH_LONG).show();
    }
  }
  private void waitForServer(int attempt) {
    new Thread(() -> {
      boolean ready = false;
      try { java.net.HttpURLConnection c = (java.net.HttpURLConnection)new java.net.URL("http://127.0.0.1:8865/").openConnection(); c.setConnectTimeout(800); c.setReadTimeout(800); ready = c.getResponseCode() == 200; c.disconnect(); } catch(Exception ignored) {}
      final boolean ok = ready;
      handler.post(() -> { if (ok) web.loadUrl("http://127.0.0.1:8865/"); else if (attempt < 30) handler.postDelayed(() -> waitForServer(attempt + 1), 400); else Toast.makeText(this, "لم يبدأ خادم التطبيق. أعد فتح التطبيق.", Toast.LENGTH_LONG).show(); });
    }).start();
  }
  @Override public void onBackPressed() { if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed(); }
  @Override protected void onDestroy() { if (web != null) web.destroy(); super.onDestroy(); }
}