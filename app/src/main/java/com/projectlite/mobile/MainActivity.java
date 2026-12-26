package com.projectlite.mobile;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebSettings;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
  private WebView web;
  private final Handler handler = new Handler(Looper.getMainLooper());
  private volatile String startupStage = "تهيئة التطبيق";
  private volatile boolean serverReady = false;

  @Override public void onCreate(Bundle state) {
    super.onCreate(state);
    web = new WebView(this);
    setContentView(web);
    WebSettings s = web.getSettings();
    s.setJavaScriptEnabled(true);
    s.setDomStorageEnabled(true);
    s.setDatabaseEnabled(true);
    s.setAllowFileAccess(true);
    s.setAllowContentAccess(true);
    s.setLoadsImagesAutomatically(true);
    s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
    web.setWebChromeClient(new WebChromeClient());
    web.setWebViewClient(new WebViewClient() {
      @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
        if (request.isForMainFrame()) showError("تعذر تحميل واجهة التطبيق", error.getDescription().toString());
      }
    });
    showLoading(startupStage);

    handler.postDelayed(() -> {
      if (!serverReady) showError("توقف تشغيل التطبيق أثناء البدء",
        "آخر مرحلة وصل إليها التطبيق: " + startupStage
        + "\\nانتهت مهلة الانتظار. أرسل صورة هذه الرسالة حتى نحدد سبب المشكلة.");
    }, 60000);

    new Thread(() -> {
      try {
        setStage("تشغيل محرك Python");
        if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
        setStage("تحميل ملفات التطبيق");
        com.chaquo.python.PyObject module = Python.getInstance().getModule("app");
        setStage("تهيئة قاعدة البيانات وتشغيل الخادم المحلي");
        int serverPort = module.callAttr("start_server", getFilesDir().getAbsolutePath() + "/project-lite-data").toInt();
        setStage("فحص اتصال الواجهة بالخادم");
        handler.post(() -> waitForServer(0, serverPort));

      } catch (Throwable e) {
        String msg = e.getClass().getSimpleName() + ": " + String.valueOf(e.getMessage());
        handler.post(() -> showError("تعذر تشغيل التطبيق", "المرحلة: " + startupStage + "\\n" + msg));
      }
    }, "project-lite-startup").start();
  }

  private void setStage(String stage) {
    startupStage = stage;
    handler.post(() -> showLoading(stage));
  }

  private void showLoading(String stage) {
    if (web == null) return;
    web.loadDataWithBaseURL(null,
      "<html dir='rtl'><meta charset='utf-8'><body style='font-family:sans-serif;text-align:center;padding:48px;color:#234'>"
      + "<h3>جاري تشغيل مساعد المدير الميداني…</h3><p>" + stage + "</p>"
      + "<p style='color:#777;font-size:13px'>يرجى إبقاء التطبيق مفتوحاً</p></body></html>",
      "text/html", "UTF-8", null);
  }

  private void showError(String title, String details) {
    if (web == null) return;
    String safe = details == null ? "سبب غير معروف" : details
      .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    web.loadDataWithBaseURL(null,
      "<html dir='rtl'><meta charset='utf-8'><body style='font-family:sans-serif;padding:24px;color:#233'>"
      + "<h3 style='color:#b3261e'>" + title + "</h3><p>أرسل صورة هذه الرسالة للدعم.</p>"
      + "<pre style='white-space:pre-wrap;background:#f3f4f6;padding:12px;border-radius:8px'>" + safe + "</pre>"
      + "</body></html>", "text/html", "UTF-8", null);
  }

  private void waitForServer(int attempt, int serverPort) {
    new Thread(() -> {
      int code = -1;
      String failure = "";
      try {
        java.net.HttpURLConnection c = (java.net.HttpURLConnection)
          new java.net.URL("http://127.0.0.1:" + serverPort + "/").openConnection();
        c.setConnectTimeout(1200);
        c.setReadTimeout(2500);
        code = c.getResponseCode();
        c.disconnect();
      } catch (Exception e) {
        failure = e.getClass().getSimpleName() + ": " + e.getMessage();
      }
      final int status = code;
      final String reason = failure;
      handler.post(() -> {
        if (status == 200) {
          serverReady = true;
          web.loadUrl("http://127.0.0.1:" + serverPort + "/");
        } else if (attempt < 40) {
          handler.postDelayed(() -> waitForServer(attempt + 1, serverPort), 500);
        } else {
          showError("خادم التطبيق لم يستجب", "HTTP " + status + (reason.isEmpty() ? "" : "\\n" + reason));
        }
      });
    }, "project-lite-server-check").start();
  }

  @Override public void onBackPressed() {
    if (web != null && web.canGoBack()) web.goBack();
    else super.onBackPressed();
  }
  @Override protected void onDestroy() {
    if (web != null) web.destroy();
    super.onDestroy();
  }
}
