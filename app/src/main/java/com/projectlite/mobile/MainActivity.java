package com.projectlite.mobile;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebChromeClient;
import android.webkit.JavascriptInterface;
import android.app.Dialog;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Toast;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebSettings;
import java.net.HttpURLConnection;
import java.net.URL;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
  private WebView web;
  private volatile int serverPort = 8865;
  private Dialog radiusDialog;
  private WebView radiusWeb;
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
    web.addJavascriptInterface(new RadiusBridge(), "AndroidBridge");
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
    this.serverPort = serverPort;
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


  private class RadiusBridge {
    @JavascriptInterface public void openRadiusBrowser() {
      runOnUiThread(() -> showRadiusBrowser());
    }
    @JavascriptInterface public void onRadiusData(String json) {
      new Thread(() -> {
        HttpURLConnection c = null;
        try {
          c = (HttpURLConnection) new URL("http://127.0.0.1:" + serverPort + "/__radius/import").openConnection();
          c.setRequestMethod("POST"); c.setDoOutput(true);
          c.setConnectTimeout(10000); c.setReadTimeout(30000);
          c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
          byte[] bytes = json.getBytes("UTF-8");
          c.getOutputStream().write(bytes); c.getOutputStream().close();
          int code = c.getResponseCode();
          java.io.InputStream in = code >= 200 && code < 300 ? c.getInputStream() : c.getErrorStream();
          java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
          byte[] buf = new byte[4096]; int n;
          while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
          String response = new String(out.toByteArray(), "UTF-8");
          org.json.JSONObject result = new org.json.JSONObject(response);
          final String message = result.optBoolean("ok")
            ? "تم استيراد " + result.optInt("count") + " مشترك من YASAR-RADIUS"
            : result.optString("error", "تعذر استيراد البيانات");
          runOnUiThread(() -> Toast.makeText(MainActivity.this, message, Toast.LENGTH_LONG).show());
          if (code >= 200 && code < 300) runOnUiThread(() -> { if (radiusDialog != null) radiusDialog.dismiss(); if (web != null) web.reload(); });
        } catch (Exception e) {
          final String message = "تعذر استيراد الجدول: " + e.getMessage();
          runOnUiThread(() -> Toast.makeText(MainActivity.this, message, Toast.LENGTH_LONG).show());
        } finally { if (c != null) c.disconnect(); }
      }, "radius-table-import").start();
    }
  }

  private void showRadiusBrowser() {
    if (radiusDialog != null && radiusDialog.isShowing()) return;
    radiusWeb = new WebView(this);
    WebSettings settings = radiusWeb.getSettings();
    settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
    settings.setDatabaseEnabled(true); settings.setLoadsImagesAutomatically(true);
    settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
    radiusWeb.setWebChromeClient(new WebChromeClient());
    radiusWeb.addJavascriptInterface(new RadiusBridge(), "RadiusBridge");
    radiusWeb.setWebViewClient(new WebViewClient() {
      @Override public void onPageFinished(WebView view, String url) {
        super.onPageFinished(view, url);
        if (url != null && url.startsWith("http://yasarnet.org:22132/")) {
          String js = "(function(){"
            + "function install(){if(!document.body||document.getElementById('radiusReadImport'))return;"
            + "var b=document.createElement('button');b.id='radiusReadImport';"
            + "b.textContent='استيراد جدول المشتركين إلى التطبيق';"
            + "b.style.cssText='position:fixed;z-index:2147483647;top:12px;left:12px;padding:12px 14px;border:2px solid #168cff;border-radius:12px;background:#092b50;color:white;font:bold 14px sans-serif;box-shadow:0 3px 14px #0008';"
            + "b.onclick=function(){try{var headers=[],rows=[],visible=function(e){var r=e&&e.getBoundingClientRect();return !!(r&&r.width&&r.height)};"
            + "var tables=Array.from(document.querySelectorAll('table')).filter(visible).sort(function(a,c){return c.querySelectorAll('tr').length-a.querySelectorAll('tr').length});"
            + "var table=tables[0];if(table){var hr=table.querySelector('thead tr')||table.querySelector('tr');headers=Array.from(hr?hr.querySelectorAll('th,td'):[]).map(function(x){return x.innerText.trim()});"
            + "var trs=Array.from(table.querySelectorAll('tbody tr'));if(!trs.length)trs=Array.from(table.querySelectorAll('tr')).slice(1);"
            + "rows=trs.filter(visible).map(function(tr){return Array.from(tr.querySelectorAll('td')).map(function(x){return x.innerText.trim()})}).filter(function(r){return r.some(Boolean)});}"
            + "if(!headers.length||!rows.length){var containers=Array.from(document.querySelectorAll('[role=grid],[role=table],.el-table,.ant-table,.v-data-table,[class*=table],[class*=grid]')).filter(visible);"
            + "var root=containers.sort(function(a,c){return c.querySelectorAll('[role=row],tr').length-a.querySelectorAll('[role=row],tr').length})[0]||document;"
            + "var rr=Array.from(root.querySelectorAll('[role=row]')).filter(visible);"
            + "if(rr.length){var hrow=rr.find(function(x){return x.querySelector('[role=columnheader],th')})||rr[0];"
            + "headers=Array.from(hrow.querySelectorAll('[role=columnheader],th,[role=gridcell]')).map(function(x){return x.innerText.trim()}).filter(Boolean);"
            + "rows=rr.filter(function(x){return x!==hrow}).map(function(x){return Array.from(x.querySelectorAll('[role=gridcell],td')).map(function(c){return c.innerText.trim()})}).filter(function(r){return r.some(Boolean)});}}"
            + "if(!headers.length||!rows.length){alert('لم أتمكن من قراءة صفوف المشتركين. تأكد أنك داخل صفحة جميع المشتركين وأن البيانات ظاهرة، ثم أعد المحاولة.');return;}"
            + "RadiusBridge.onRadiusData(JSON.stringify({headers:headers,rows:rows}));"
            + "}catch(e){alert('تعذر قراءة الجدول: '+e.message)}};document.body.appendChild(b);}"
            + "install();new MutationObserver(install).observe(document.documentElement,{childList:true,subtree:true});})();";
          view.evaluateJavascript(js, null);
        }
      }
    });
    radiusDialog = new Dialog(this);
    radiusDialog.setContentView(radiusWeb);
    radiusDialog.setTitle("YASAR-RADIUS — قراءة فقط");
    radiusDialog.setOnDismissListener(d -> { if (radiusWeb != null) { radiusWeb.stopLoading(); radiusWeb.destroy(); radiusWeb = null; } radiusDialog = null; });
    radiusDialog.show();
    Window w = radiusDialog.getWindow();
    if (w != null) { w.setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT); w.setBackgroundDrawable(new ColorDrawable(Color.WHITE)); }
    radiusWeb.loadUrl("http://yasarnet.org:22132/#/users/all");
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
