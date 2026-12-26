# Project Lite — Android

هذا مستودع مشروع تحويل Project Lite إلى تطبيق Android باستخدام Java WebView وChaquopy.

## الحالة الحالية
ملفات إعداد Android وملف GitHub Actions مرفوعة. يلزم أيضاً رفع الملفين الأصليين التاليين قبل أن ينجح البناء:
- `app/src/main/python/app.py`
- `app/src/main/python/index.html`

ضع الملفين في المسارين المذكورين تماماً، ثم سيبدأ البناء تلقائياً عند كل push.

## البناء
GitHub Actions workflow: **Build Android APK**. بعد نجاحه نزّل artifact باسم `project-lite-android-apk`.

ملاحظة: هذا إصدار أولي ويجب اختباره على جهاز Android قبل الاعتماد عليه. لا ترفع كلمات مرور أو بيانات مستخدمين حقيقية إلى المستودع.