# -*- coding: utf-8 -*-
"""مساعد المدير الميداني — نسخة الكمبيوتر بنفس واجهة index.html الأصلية.

• بايثون يعرض index.html كما هو ويؤدي دور "إضافة الشبكة" (لوحة النظام فقط — لا راديوس).
• كل البيانات تُحفظ في مجلد  data/inc/  بجانب البرنامج (قاعدة بيانات من ملفات).
  أي ملف يوضع مباشرة في data/ (مثل users_export*.csv) يُنقل تلقائياً إلى data/inc/:
    config.json        إعدادات الدخول الدائمة (لوحة النظام) — تبقى بعد كل تحديث
    users.csv          آخر قائمة مشتركين (تُجلب من لوحة النظام بزر «تصدير Excel»)
    users_export*.csv  نسخة التصدير الخام من اللوحة (تُحفظ تلقائياً) — منها يُؤخذ ID + المتصلون/غير المتصلين (عمود اخر عنوان ايبي / اخر ظهور)
    wifi.json          IP / WiFi / كلمات المرور لكل مشترك
    favorites.json     المفضلة
    addresses.json     عنوان كل مشترك: {"n401": "25/8"} = حارة 25 بيت 8، أو نص مثل "سوق النخيل" (يُعدَّل من زر ➕/✏️ في الجدول)
                       (الحارة/البيت من التصدير تُضاف تلقائياً عند كل جلب، ولا تستبدل ما عُدِّل يدوياً)
    columns.json       إعدادات الأعمدة
    column-widths.json عرض كل عمود بالبكسل (يُضبط بسحب حافة رأس العمود في الشاشات الكبيرة)
    log.json           سجل التعديلات
    snapshots.json     لقطات كشف الجدد/التغييرات
    settings.json      إعدادات الواجهة
    backups/           النسخ الاحتياطية (آخر 5 نسخ فقط)

التشغيل:  python app.py     خيارات: --port 8865  --data المسار  --no-browser
"""
import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import shutil
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, 'index.html')
PORT = 8865
BACKUP_KEEP = 5            # أقصى عدد نسخ احتياطية؛ الأقدم يُحذف تلقائياً

SHIM = r"""<script>
(function () {
  window.__desktop = true;
  var LS = window.localStorage;
  var rawSet = Storage.prototype.setItem, rawRem = Storage.prototype.removeItem, rawClear = Storage.prototype.clear;
  var firstRun = false;

  /* ---- 1) localStorage <-> مجلد البيانات ---- */
  try {
    var x = new XMLHttpRequest(); x.open('GET', '/__db/ls', false); x.send();
    var st = JSON.parse(x.responseText);
    if (st.empty) { firstRun = true; }
    else { rawClear.call(LS); Object.keys(st.items).forEach(function (k) { rawSet.call(LS, k, st.items[k]); }); }
  } catch (e) { console.warn('db load failed', e); }

  var pending = { set: {}, remove: [], clear: false }, timer = null;
  function flush() {
    timer = null;
    var body = pending; pending = { set: {}, remove: [], clear: false };
    var s = JSON.stringify(body);
    fetch('/__db/ls', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: s, keepalive: s.length < 60000 }).catch(function () {});
  }
  function later() { if (!timer) timer = setTimeout(flush, 150); }
  Storage.prototype.setItem = function (k, v) {
    rawSet.call(this, k, v);
    if (this === LS) { pending.set[k] = String(v); pending.remove = pending.remove.filter(function (r) { return r !== k; }); later(); }
  };
  Storage.prototype.removeItem = function (k) {
    rawRem.call(this, k);
    if (this === LS) { delete pending.set[k]; pending.remove.push(k); later(); }
  };
  Storage.prototype.clear = function () {
    rawClear.call(this);
    if (this === LS) { pending = { set: {}, remove: [], clear: true }; later(); }
  };
  window.addEventListener('pagehide', function () { if (timer) { clearTimeout(timer); flush(); } });
  document.addEventListener('visibilitychange', function () { if (document.hidden && timer) { clearTimeout(timer); flush(); } });
  if (firstRun) { try { for (var i = 0; i < LS.length; i++) { var k = LS.key(i); pending.set[k] = LS.getItem(k); } if (LS.length) later(); } catch (_) {} }

  /* ---- 2) بديل IndexedDB: ملفات في المجلد ---- */
  function url(store, key) { return '/__db/file?store=' + encodeURIComponent(store) + '&key=' + encodeURIComponent(key); }
  async function putRaw(store, key, val) {
    var r = await fetch(url(store, key), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(val === undefined ? null : val) });
    if (!r.ok) throw new Error('db put failed');
  }
  var ready = (async function () {          /* نقل بيانات النسخة القديمة (المتصفح) مرة واحدة */
    if (!firstRun) return;
    try {
      await new Promise(function (res) {
        var rq = indexedDB.open('SubscribersDatabase');
        rq.onerror = function () { res(); };
        rq.onupgradeneeded = function () { try { rq.transaction.abort(); } catch (_) {} res(); };
        rq.onsuccess = function () {
          var db = rq.result;
          if (!db.objectStoreNames.contains('files')) { db.close(); res(); return; }
          var tx = db.transaction('files', 'readonly'), os = tx.objectStore('files'), ks = os.getAllKeys(), vs = os.getAll();
          tx.oncomplete = async function () {
            db.close();
            for (var i = 0; i < ks.result.length; i++) { try { await putRaw('files', ks.result[i], vs.result[i]); } catch (_) {} }
            res();
          };
          tx.onerror = function () { db.close(); res(); };
        };
      });
    } catch (_) {}
  })();
  window.__dbApi = {
    ready: ready,
    put: async function (store, key, val) { await ready; return putRaw(store, key, val); },
    get: async function (store, key) {
      await ready;
      var r = await fetch(url(store, key));
      if (!r.ok) return null;
      return await r.json();
    }
  };

  /* ---- 3) أيقونات صغيرة: مجلد البيانات / نسخة احتياطية / تصدير / استيراد ---- */
  window.__dbCancelPending = function () { clearTimeout(timer); timer = null; pending = { set: {}, remove: [], clear: false }; };
  function say(m) { alert(m); }
  async function jpost(u, body, headers) {
    var r = await fetch(u, { method: 'POST', headers: headers || {}, body: body });
    var j = await r.json().catch(function () { return {}; });
    if (!r.ok || j.error) throw new Error(j.error || ('HTTP ' + r.status));
    return j;
  }
  async function doRestore(send) {
    if (!confirm('سيتم استبدال كل البيانات الحالية بالنسخة المختارة (وتُحفظ نسخة من الحالية أولاً). متابعة؟')) return;
    try { window.__dbCancelPending(); await send(); location.reload(); } catch (e) { say('❌ ' + e.message); }
  }
  function panel() {
    var o = document.createElement('div');
    o.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:99999;display:flex;align-items:center;justify-content:center;padding:14px';
    o.innerHTML = '<div style="background:#fff;border-radius:14px;padding:16px;width:100%;max-width:460px;direction:rtl;max-height:88vh;overflow:auto">' +
      '<b>⬆️ استرجاع بيانات</b><div style="font-size:13px;color:#555;margin:8px 0">النسخ الاحتياطية في المجلد (آخر 5):</div><div id="bkList">...</div>' +
      '<div style="margin-top:12px;display:flex;gap:8px"><button id="bkFile" style="padding:9px 12px;border:0;border-radius:8px;background:#e3f2fd;cursor:pointer">📂 اختيار ملف zip…</button>' +
      '<button id="bkX" style="padding:9px 12px;border:0;border-radius:8px;background:#ddd;cursor:pointer">إغلاق</button></div>' +
      '<input type="file" id="bkInp" accept=".zip" style="display:none"></div>';
    document.body.appendChild(o);
    o.querySelector('#bkX').onclick = function () { o.remove(); };
    o.querySelector('#bkFile').onclick = function () { o.querySelector('#bkInp').click(); };
    o.querySelector('#bkInp').onchange = function (e) {
      var f = e.target.files[0]; if (!f) return;
      doRestore(function () { return f.arrayBuffer().then(function (buf) { return jpost('/__db/import', buf, { 'Content-Type': 'application/zip' }); }); });
    };
    fetch('/__db/backups').then(function (r) { return r.json(); }).then(function (list) {
      var box = o.querySelector('#bkList');
      if (!list.length) { box.textContent = 'لا توجد نسخ بعد. اضغط 💾 لإنشاء نسخة.'; return; }
      box.innerHTML = '';
      list.slice().reverse().forEach(function (b) {
        var row = document.createElement('div');
        row.style.cssText = 'display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid #eee;font-size:13px';
        var d = new Date(b.time * 1000);
        row.innerHTML = '<span dir="ltr">' + d.toLocaleString('en-GB') + ' — ' + Math.max(1, Math.round(b.size / 1024)) + ' KB</span>';
        var btn = document.createElement('button'); btn.textContent = 'استرجاع';
        btn.style.cssText = 'padding:6px 10px;border:0;border-radius:8px;background:#2e7d32;color:#fff;cursor:pointer';
        btn.onclick = function () { doRestore(function () { return jpost('/__db/import?name=' + encodeURIComponent(b.name)); }); };
        row.appendChild(btn); box.appendChild(row);
      });
    });
  }
  /* أدوات المجلد والنسخ الاحتياطي: لا تُرسم أيقونات عائمة — تظهر داخل نافذة 🧰 «الأدوات» في index.html (توفيراً للمساحة) */
  window.__dbTools = [
    { icon: '📁', label: 'فتح مجلد البيانات', title: 'فتح مجلد البيانات (data/inc)', fn: function () { fetch('/__db/open', { method: 'POST' }); } },
    { icon: '💾', label: 'نسخة احتياطية الآن', title: 'حفظ نسخة احتياطية في المجلد (أقصى 5 نسخ، الأقدم يُحذف)', fn: async function () {
      try { var j = await jpost('/__db/backup'); say('✅ تم حفظ نسخة احتياطية\n(' + j.backups.length + ' من ' + j.keep + ' نسخ)'); } catch (e) { say('❌ ' + e.message); }
    } },
    { icon: '⬇️', label: 'تصدير كل البيانات (zip)', title: 'تصدير كل البيانات كملف zip', fn: function () { location.href = '/__db/export'; } },
    { icon: '⬆️', label: 'استيراد / استرجاع نسخة', title: 'استيراد / استرجاع نسخة', fn: panel }
  ];

  /* ---- 4) إضافة الشبكة (بدل Capacitor) ---- */
  window.Capacitor = {
    isNativePlatform: function () { return true; },
    Plugins: { CapacitorHttp: { request: async function (o) {
      var r = await fetch('/__http', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: o.url, method: o.method || 'GET', headers: o.headers || {}, data: o.data == null ? null : o.data }) });
      var j = await r.json();
      if (!r.ok || j.error) throw new Error(j.error || ('HTTP ' + r.status));
      return j;
    } } }
  };
})();
</script>"""


# ---------------------------------------------------------------- مجلد البيانات
class Store:
    FILEMAP = {'users.csv': 'users.csv', 'extraData.json': 'wifi.json',
               'columnsPref.json': 'columns.json', 'columnWidths.json': 'column-widths.json',
               'favorites.json': 'favorites.json'}
    LS_FILES = {'rdExpLog': 'log.json', 'rdSnap': 'snapshots.json'}   # الباقي في settings.json

    SUBDIR = 'inc'          # كل الملفات تُجمع في  data/inc/

    def __init__(self, root):
        self.base = os.path.abspath(root)                    # data/
        self.root = os.path.join(self.base, self.SUBDIR)     # data/inc/  (مكان كل الملفات)
        os.makedirs(self.root, exist_ok=True)
        self._migrate_to_inc()
        os.makedirs(os.path.join(self.root, 'backups'), exist_ok=True)
        os.makedirs(os.path.join(self.root, 'misc'), exist_ok=True)
        self.lock = threading.RLock()
        self.marker = os.path.join(self.root, '.initialized')
        self.ls = self._load_ls()
        self.ensure_config()
        readme = os.path.join(self.root, 'README.txt')
        if not os.path.exists(readme):
            with open(readme, 'w', encoding='utf-8') as f:
                f.write(__doc__.split('التشغيل')[0])
        self.backup()

    # ---- جمع كل الملفات داخل data/inc
    def _migrate_to_inc(self):
        """ينقل كل ما هو مباشرة في data/ (ملفات ومجلدات النسخة القديمة) إلى data/inc/.
        لا يستبدل ملفاً موجوداً مسبقاً في inc."""
        try:
            names = os.listdir(self.base)
        except OSError:
            return
        for name in names:
            if name == self.SUBDIR:
                continue
            src, dst = os.path.join(self.base, name), os.path.join(self.root, name)
            if os.path.exists(dst):
                continue
            try:
                shutil.move(src, dst)
            except OSError:
                pass                       # ملف مفتوح في برنامج آخر: يُنقل في التشغيل القادم

    def adopt_new(self):
        """ملف يُوضع يدوياً في data/ (تصدير جديد، تقرير مركز العملاء، أو ملف بيانات معروف) يُنقل إلى data/inc/
        ويحل محل القديم."""
        try:
            names = os.listdir(self.base)
        except OSError:
            return
        for fn in names:
            low, src = fn.lower(), os.path.join(self.base, fn)
            if fn.startswith('~') or fn.endswith('.tmp') or not os.path.isfile(src):
                continue
            if ((low.startswith('users_export') and low.endswith('.csv')) or
                    fn in self.ALLOWED):
                try:
                    os.replace(src, self.p(fn))
                except OSError:
                    pass
        old_sl = os.path.join(self.base, SAS_DIR)          # data/session_logs  ->  data/inc/session_logs
        if os.path.isdir(old_sl):
            new_sl = self.p(SAS_DIR)
            os.makedirs(new_sl, exist_ok=True)
            for fn in os.listdir(old_sl):
                try:
                    os.replace(os.path.join(old_sl, fn), os.path.join(new_sl, fn))
                except OSError:
                    pass
            try:
                os.rmdir(old_sl)
            except OSError:
                pass

    # ---- أدوات ملفات
    def p(self, *a):
        return os.path.join(self.root, *a)

    def _write(self, path, text):
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)

    def _read(self, path):
        try:
            with open(path, encoding='utf-8') as f:
                return f.read()
        except OSError:
            return None

    def touch(self):
        if not os.path.exists(self.marker):
            open(self.marker, 'w').close()

    @property
    def initialized(self):
        return os.path.exists(self.marker)

    # ---- الإعدادات الدائمة: data/inc/config.json (تُنشأ بالقيم الافتراضية أول مرة وتبقى بعد كل تحديث)
    def ensure_config(self):
        cfg = self.get_config()                       # يدمج الناقص مع الافتراضي
        if not os.path.exists(self.p('config.json')):
            self._write(self.p('config.json'), json.dumps(cfg, ensure_ascii=False, indent=2))

    def get_config(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        t = self._read(self.p('config.json'))
        if t:
            try:
                saved = json.loads(t)
                for sec in cfg:
                    if isinstance(saved.get(sec), dict):
                        cfg[sec].update({k: v for k, v in saved[sec].items() if k in cfg[sec]})
            except ValueError:
                pass
        return cfg

    def set_config(self, patch):
        with self.lock:
            cfg = self.get_config()
            for sec, vals in (patch or {}).items():
                if sec in cfg and isinstance(vals, dict):
                    for k, v in vals.items():
                        if k in cfg[sec]:
                            cfg[sec][k] = int(v) if k == 'port' and str(v).strip().isdigit() else v
            self._write(self.p('config.json'), json.dumps(cfg, ensure_ascii=False, indent=2))
            return cfg

    # ---- localStorage
    def _load_ls(self):
        items = {}
        s = self._read(self.p('settings.json'))
        if s:
            try:
                items.update(json.loads(s).get('items', {}))
            except ValueError:
                pass
        for k, fn in self.LS_FILES.items():
            t = self._read(self.p(fn))
            if t:
                try:
                    items[k] = json.dumps(json.loads(t), ensure_ascii=False, separators=(',', ':'))
                except ValueError:
                    pass
        return items

    def _save_ls(self, only=None):
        for k, fn in self.LS_FILES.items():
            if only is not None and k not in only:
                continue
            v = self.ls.get(k)
            if v is None:
                if os.path.exists(self.p(fn)):
                    os.remove(self.p(fn))
                continue
            try:
                self._write(self.p(fn), json.dumps(json.loads(v), ensure_ascii=False, indent=1 if k == 'rdExpLog' else None))
            except ValueError:
                self.ls.pop(k, None)
        if only is None or any(k not in self.LS_FILES for k in only):
            rest = {k: v for k, v in self.ls.items() if k not in self.LS_FILES}
            self._write(self.p('settings.json'), json.dumps({'items': rest}, ensure_ascii=False, indent=1))

    def ls_apply(self, body):
        with self.lock:
            touched = None
            if body.get('clear'):
                self.ls = {}
            else:
                touched = set()
            for k in body.get('remove', []):
                self.ls.pop(k, None)
                if touched is not None:
                    touched.add(k)
            for k, v in (body.get('set') or {}).items():
                self.ls[str(k)] = str(v)
                if touched is not None:
                    touched.add(k)
            self._save_ls(touched)
            self.touch()

    # ---- IndexedDB (ملفات)
    def _file_for(self, store, key):
        if store != 'files':
            return None
        if key in self.FILEMAP:
            return self.p(self.FILEMAP[key])
        return self.p('misc', re.sub(r'[^A-Za-z0-9_.-]', '_', key)[:100] + '.json')

    def file_get(self, store, key):
        path = self._file_for(store, key)
        with self.lock:
            t = self._read(path) if path else None
            if t is None:
                return None
            if key == 'users.csv':
                return {'text': t, 'savedAt': datetime.fromtimestamp(os.path.getmtime(path)).isoformat()}
            try:
                return json.loads(t)
            except ValueError:
                return None

    def file_put(self, store, key, value):
        path = self._file_for(store, key)
        if not path:
            return
        with self.lock:
            if key == 'users.csv':
                self._write(path, (value or {}).get('text', '') if isinstance(value, dict) else str(value or ''))
            else:
                self._write(path, json.dumps(value, ensure_ascii=False, indent=1))
            self.touch()

    # ---- أرقام ID للمشتركين (من ملف users_export*.csv الذي يُضاف يدوياً إلى data)
    def ids_map(self):
        """يبحث في مجلد data عن أحدث ملف users_export*.csv (الأحدث بتاريخ اسمه ثم بوقت التعديل)
        ويرجع لكل مشترك: ID وتاريخ الانتهاء والباقة (اسم المستخدم بحروف صغيرة).
        أعمدة الملف تُكتشف تلقائياً بأسمائها، والباقة تُكتشف أيضاً من قيمها إن تغيّر اسم العمود.
        يُعاد القراءة تلقائياً عند تغيّر الملف، فيكفي استبدال الملف ثم العودة للصفحة."""
        import re
        with self.lock:
            self.adopt_new()
            cands = []
            for fn in os.listdir(self.root):
                low = fn.lower()
                if low.startswith('users_export') and low.endswith('.csv'):
                    md = re.search(r'(\d{4})[-_.]?(\d{2})[-_.]?(\d{2})', fn)
                    cands.append((''.join(md.groups()) if md else '', os.path.getmtime(self.p(fn)), fn))
            if not cands:
                self._ids_cache = None
                return {'file': None, 'count': 0, 'map': {}, 'exp': {}, 'plan': {}, 'seen': {}, 'ip': {}}
            cands.sort(reverse=True)
            _, mtime, fn = cands[0]
            c = getattr(self, '_ids_cache', None)
            if c and c['file'] == fn and c['mtime'] == mtime:
                return c['data']
            with open(self.p(fn), 'rb') as f:
                raw = f.read()
            text = None
            for enc in ('utf-8-sig', 'cp1256', 'utf-8'):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                text = raw.decode('utf-8', errors='replace')
            first = text.split('\n', 1)[0]
            delim = ';' if first.count(';') > first.count(',') else ('\t' if first.count('\t') > first.count(',') else ',')
            rd = csv.reader(io.StringIO(text), delimiter=delim)
            head = [h.strip().lstrip('\ufeff') for h in next(rd, [])]
            rows = [r for r in rd if any(x.strip() for x in r)]

            def nz(t):  # توحيد الحروف العربية والمسافات للمقارنة
                t = re.sub('[\u064b-\u0652\u0640\u200b-\u200f\u202a-\u202e]', '', t)
                t = t.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ى', 'ي')
                return re.sub(r'\s+', ' ', t).strip().lower()
            nh = [nz(h) for h in head]

            def col(*names):
                for n in names:
                    n = nz(n)
                    if n in nh:
                        return nh.index(n)
                return -1
            i_id = col('ID')
            i_user = col('إسم المستخدم', 'اسم المستخدم', 'User name', 'Username')
            i_exp = col('تاريخ الانتهاء', 'Expiration')
            i_seen = col('اخر ظهور', 'آخر ظهور', 'Last seen', 'Last Logoff')
            i_ip = col('اخر عنوان ايبي', 'آخر عنوان ايبي', 'Last IP', 'Framed IP')
            i_plan = col('الباقة الحالية', 'الباقة', 'Plan', 'Package', 'Profile')
            if i_plan < 0:                                   # أي عنوان فيه «باقة» / plan / package
                for i, h in enumerate(nh):
                    if 'باقة' in h or 'plan' in h or 'package' in h or 'profile' in h:
                        i_plan = i
                        break
            if i_plan < 0 and rows:                          # من القيم: العمود الذي أغلب قيمه مثل 2M yasar
                best, best_n = -1, 0
                for i in range(len(head)):
                    n = sum(1 for r in rows if len(r) > i and re.search(r'\b\d+\s*M\b', r[i], re.I))
                    if n > best_n:
                        best, best_n = i, n
                if best_n >= max(3, len(rows) // 3):
                    i_plan = best
            m, ex, pl, sn, ipm = {}, {}, {}, {}, {}
            if i_id >= 0 and i_user >= 0:
                for row in rows:
                    if len(row) <= max(i_id, i_user):
                        continue
                    u, i = row[i_user].strip().lower(), row[i_id].strip()
                    if u and i:
                        m[u] = i
                        if i_exp >= 0 and len(row) > i_exp:
                            ex[u] = row[i_exp].strip()
                        if i_plan >= 0 and len(row) > i_plan:
                            pl[u] = row[i_plan].strip()
                        sn[u] = row[i_seen].strip() if 0 <= i_seen < len(row) else ''
                        ipm[u] = row[i_ip].strip() if 0 <= i_ip < len(row) else ''
            err = None
            if i_id < 0 or i_user < 0:
                err = 'لم أجد عمودي ID و«إسم المستخدم» في الملف'
            data = {'file': fn, 'mtime': mtime, 'count': len(m), 'map': m, 'exp': ex, 'plan': pl, 'seen': sn, 'ip': ipm,
                    'ip_col': i_ip if i_ip >= 0 else None,
                    'plan_col': head[i_plan] if i_plan >= 0 else None, 'columns': head, 'error': err}
            self._ids_cache = {'file': fn, 'mtime': mtime, 'data': data}
            return data


    # ---- ملفات التصدير الخام: نُبقي أحدث نسخة فقط
    def prune_exports(self, keep=None):
        """يحذف كل ملفات users_export*.csv من مجلد data ما عدا keep."""
        with self.lock:
            for fn in os.listdir(self.root):
                low = fn.lower()
                if fn != keep and low.startswith('users_export') and low.endswith('.csv'):
                    try:
                        os.remove(self.p(fn))
                    except OSError:
                        pass          # ملف مفتوح في Excel مثلاً: يُحذف في المرة القادمة

    # ---- نسخ احتياطي / تصدير / استرجاع
    ALLOWED = ('users.csv', 'wifi.json', 'favorites.json', 'free.json', 'columns.json',
               'log.json', 'snapshots.json', 'settings.json', 'config.json', 'history.json', 'sessions.jsonl', 'traffic.json', 'usage.json', 'addresses.json', 'column-widths.json')
    KEEP_IF_ABSENT = ('config.json', 'column-widths.json')      # لا تُحذف عند استرجاع نسخة قديمة لا تحويها

    def _zip_bytes(self):
        import io
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for d, dirs, files in os.walk(self.root):
                dirs[:] = [x for x in dirs if x != 'backups' and not x.startswith('.')]
                for fn in files:
                    if fn.endswith('.tmp') or fn.startswith('.'):
                        continue
                    full = os.path.join(d, fn)
                    z.write(full, os.path.relpath(full, self.root).replace(os.sep, '/'))
        return buf.getvalue()

    def export_bytes(self):
        with self.lock:
            return self._zip_bytes()

    def list_backups(self):
        out = []
        for f in sorted(os.listdir(self.p('backups'))):
            if f.startswith('backup-') and f.endswith('.zip'):
                fp = self.p('backups', f)
                out.append({'name': f, 'size': os.path.getsize(fp), 'time': int(os.path.getmtime(fp))})
        return out

    def backup(self, force=False):
        """force=True: نسخة يدوية الآن. وإلا: نسخة تلقائية مرة كل يوم. الحد الأقصى BACKUP_KEEP."""
        with self.lock:
            if not self.initialized:
                return None
            today = datetime.now().strftime('%Y-%m-%d')
            if not force and any(b['name'].startswith('backup-' + today) for b in self.list_backups()):
                return None
            name = 'backup-%s.zip' % datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
            with open(self.p('backups', name), 'wb') as f:
                f.write(self._zip_bytes())
            for b in self.list_backups()[:-BACKUP_KEEP]:      # حذف الأقدم بعد تجاوز الحد
                os.remove(self.p('backups', b['name']))
            return name

    def restore(self, data):
        """استرجاع من محتوى zip. يحفظ نسخة من الوضع الحالي أولاً."""
        import io
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ValueError('الملف ليس نسخة احتياطية صالحة (zip)')
        members = {}
        for n in z.namelist():
            n2 = n.replace('\\', '/')
            ok = (n2 in self.ALLOWED or re.match(r'^misc/[A-Za-z0-9_.-]+\.json$', n2) is not None
                  or re.match(r'^users_export[A-Za-z0-9_.-]*\.csv$', n2) is not None)
            if ok and not n.endswith('/'):
                if z.getinfo(n).file_size > 200 * 1024 * 1024:
                    raise ValueError('ملف كبير جداً')
                members[n2] = n
        if not members:
            raise ValueError('لا توجد بيانات معروفة داخل الملف')
        with self.lock:
            if self.initialized:
                self.backup(force=True)                       # حماية: نسخة من الحالي قبل الاستبدال
            for fn in self.ALLOWED:
                if fn in self.KEEP_IF_ABSENT and fn not in members:
                    continue
                if os.path.exists(self.p(fn)):
                    os.remove(self.p(fn))
            for fn in os.listdir(self.p('misc')):
                os.remove(self.p('misc', fn))
            exports = sorted(k for k in members if k.startswith('users_export'))
            if exports:                        # النسخة تحوي تصديراً: يحل أحدثه محل الموجود
                self.prune_exports()
                for old in exports[:-1]:       # النسخ القديمة قد تحوي عدة ملفات
                    del members[old]
            for n2, n in members.items():
                self._write_bytes(self.p(*n2.split('/')), z.read(n))
            self.ls = self._load_ls()
            self.touch()
            return sorted(members)

    def _write_bytes(self, path, b):
        tmp = path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(b)
        os.replace(tmp, path)


STORE = None


# ---------------------------------------------------------------- الإعدادات الدائمة (data/inc/config.json)
DEFAULT_CONFIG = {
    'sas': {'url': '', 'user': '', 'pass': ''},
    'mikrotik': {'host': '192.200.201.111', 'port': 8728, 'user': '', 'pass': ''},   # API (ليس منفذ WinBox) — حساب قراءة فقط
}
ISTANBUL = datetime.now().astimezone().tzinfo or timezone.utc  # توقيت الجهاز المحلي (ساعة الروم)


def norm_ar(t):
    """توحيد الحروف العربية والمسافات لمقارنة عناوين الأعمدة."""
    t = re.sub('[\u064b-\u0652\u0640\u200b-\u200f\u202a-\u202e]', '', str(t or ''))
    t = t.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ى', 'ي').replace('ة', 'ه')
    return re.sub(r'\s+', ' ', t).strip().lower()


# ---------------------------------------------------------------- قراءة جداول Excel / CSV (بدون مكتبات خارجية)
def _col_index(ref):
    letters = re.match(r'[A-Za-z]+', ref or '')
    n = 0
    for ch in (letters.group(0).upper() if letters else 'A'):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _excel_serial(v, with_time=True):
    base = datetime(1899, 12, 30)
    d = base + timedelta(days=float(v))
    d = d.replace(microsecond=0)
    if d.hour == 0 and d.minute == 0 and d.second == 0 and not with_time:
        return d.strftime('%Y-%m-%d')
    return d.strftime('%Y-%m-%d %H:%M:%S') if (d.hour or d.minute or d.second) else d.strftime('%Y-%m-%d')


def xlsx_sheet_names(raw):
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    z = zipfile.ZipFile(io.BytesIO(raw))
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    return [sh.get('name') for sh in wb.find('m:sheets', ns).findall('m:sheet', ns)]


def read_xlsx(raw, sheet_name=None):
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = set(z.namelist())
    shared = []
    if 'xl/sharedStrings.xml' in names:
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall('m:si', ns):
            shared.append(''.join(t.text or '' for t in si.iter('{%s}t' % ns['m'])))
    date_xf = set()
    if 'xl/styles.xml' in names:
        st = ET.fromstring(z.read('xl/styles.xml'))
        custom = {}
        for nf in st.iter('{%s}numFmt' % ns['m']):
            custom[int(nf.get('numFmtId'))] = nf.get('formatCode') or ''
        builtin = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))
        xfs = st.find('m:cellXfs', ns)
        for i, xf in enumerate(xfs.findall('m:xf', ns) if xfs is not None else []):
            fid = int(xf.get('numFmtId') or 0)
            code = re.sub(r'"[^"]*"|\[[^\]]*\]', '', custom.get(fid, ''))
            if fid in builtin or (fid in custom and re.search(r'[ymdh]', code, re.I) and not re.search(r'0\.0|#', code)):
                date_xf.add(i)
    sheet = 'xl/worksheets/sheet1.xml'
    if 'xl/workbook.xml' in names and 'xl/_rels/workbook.xml.rels' in names:
        try:
            wb = ET.fromstring(z.read('xl/workbook.xml'))
            shs = wb.find('m:sheets', ns).findall('m:sheet', ns)
            sh = next((x for x in shs if x.get('name') == sheet_name), None) if sheet_name else shs[0]
            if sh is None:
                raise ValueError('ورقة غير موجودة: %s' % sheet_name)
            rid = sh.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
            rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
            for rel in rels:
                if rel.get('Id') == rid:
                    tgt = rel.get('Target').lstrip('/')
                    sheet = tgt if tgt.startswith('xl/') else 'xl/' + tgt
        except Exception:
            if sheet_name:
                raise
    root = ET.fromstring(z.read(sheet))
    rows = []
    for r in root.iter('{%s}row' % ns['m']):
        cells = {}
        for c in r.findall('m:c', ns):
            t, s = c.get('t'), int(c.get('s') or 0)
            v = c.find('m:v', ns)
            val = ''
            if t == 'inlineStr':
                val = ''.join(x.text or '' for x in c.iter('{%s}t' % ns['m']))
            elif v is not None and v.text is not None:
                if t == 's':
                    val = shared[int(v.text)]
                elif t in ('str', 'e'):
                    val = v.text
                elif t == 'b':
                    val = 'TRUE' if v.text == '1' else 'FALSE'
                else:
                    try:
                        f = float(v.text)
                        if s in date_xf:
                            val = _excel_serial(f)
                        else:
                            val = str(int(f)) if f == int(f) and abs(f) < 1e15 else repr(f)
                    except ValueError:
                        val = v.text
            cells[_col_index(c.get('r'))] = val
        if cells:
            row = [''] * (max(cells) + 1)
            for k, val in cells.items():
                row[k] = val
            rows.append(row)
    return rows


def read_csv_bytes(raw):
    text = None
    for enc in ('utf-8-sig', 'cp1256', 'utf-8'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode('utf-8', errors='replace')
    first = text.split('\n', 1)[0]
    delim = ';' if first.count(';') > first.count(',') else ('\t' if first.count('\t') > first.count(',') else ',')
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def read_table(raw):
    """يرجع (العناوين، الصفوف) من ملف Excel أو CSV؛ يكتشف صف العناوين تلقائياً."""
    rows = read_xlsx(raw) if raw[:2] == b'PK' else read_csv_bytes(raw)
    rows = [[str(x).strip() for x in r] for r in rows if any(str(x).strip() for x in r)]
    if not rows:
        raise ValueError('الملف المصدَّر فارغ')
    hi = 0
    for i, r in enumerate(rows[:6]):
        hs = [norm_ar(x) for x in r]
        if any(h in ('اسم المستخدم', 'user name', 'username', 'user') for h in hs):
            hi = i
            break
    return rows[hi], rows[hi + 1:]


def _find(heads, exact, pattern=None):
    nh = [norm_ar(h) for h in heads]
    for n in exact:
        n = norm_ar(n)
        if n in nh:
            return nh.index(n)
    if pattern:
        for i, h in enumerate(nh):
            if re.search(pattern, h):
                return i
    return -1


def build_users_csv(head, rows):
    """يحوّل جدول تصدير النظام الجديد إلى users.csv بالأعمدة التي تقرؤها الواجهة."""
    i_user = _find(head, ['إسم المستخدم', 'اسم المستخدم', 'username', 'user name', 'user', 'المستخدم'])
    if i_user < 0:
        raise ValueError('لم أجد عمود «اسم المستخدم» في ملف التصدير. الأعمدة: ' + ' | '.join(head))
    i_first = _find(head, ['الاسم الأول', 'الاسم الاول', 'first name', 'firstname', 'الاسم'])
    i_last = _find(head, ['اسم العائلة', 'العائلة', 'الكنية', 'الشهرة', 'last name', 'lastname'])
    i_full = _find(head, ['الاسم الكامل', 'full name', 'name'])
    i_exp = _find(head, ['تاريخ الانتهاء', 'انتهاء', 'expiration', 'expiry', 'expires', 'ينتهي'], r'انتها|expir')
    i_plan = _find(head, ['الباقة الحالية', 'الباقة', 'بروفيل', 'profile', 'plan', 'package', 'service'], r'باقه|plan|package|profile')
    if i_plan < 0 and rows:
        best, best_n = -1, 0
        for i in range(len(head)):
            n = sum(1 for r in rows if len(r) > i and re.search(r'\b\d+\s*M\b', r[i], re.I))
            if n > best_n:
                best, best_n = i, n
        if best_n >= max(3, len(rows) // 3):
            i_plan = best
    i_addr = _find(head, ['العنوان', 'address'], r'عنوان|address')
    i_comm = _find(head, ['تعليق', 'ملاحظات', 'ملاحظة', 'comment', 'notes', 'note'], r'تعليق|ملاحظ|comment|note')
    i_created = _find(head, ['تاريخ الانشاء', 'تاريخ الإنشاء', 'created', 'created at', 'registered on'],
                      r'انشاء|تسجيل|creat|regist')

    def g(r, i):
        return r[i].strip() if 0 <= i < len(r) else ''
    out = io.StringIO()
    w = csv.writer(out, delimiter=';', quoting=csv.QUOTE_ALL, lineterminator='\n')
    w.writerow(['User name', 'First name', 'Last name', 'Expiration', 'Service', 'Address', 'Comment', 'Registered on'])
    n = 0
    seen = set()
    for r in rows:
        u = g(r, i_user)
        if not u or u.lower() in seen:
            continue
        seen.add(u.lower())
        first, last = g(r, i_first), g(r, i_last)
        if i_first < 0 or (i_full >= 0 and not first and not last):
            first = g(r, i_full) or first
        w.writerow([u, first, last, g(r, i_exp), g(r, i_plan), g(r, i_addr), g(r, i_comm), g(r, i_created)])
        n += 1
    if not n:
        raise ValueError('لا يوجد مشتركون في الملف')
    return out.getvalue(), n


def rows_to_csv_text(head, rows):
    out = io.StringIO()
    w = csv.writer(out, delimiter=';', quoting=csv.QUOTE_ALL, lineterminator='\n')
    w.writerow(head)
    for r in rows:
        w.writerow(r + [''] * (len(head) - len(r)))
    return out.getvalue()


# ---------------------------------------------------------------- جلب المشتركين من لوحة النظام الجديد (متصفح آلي)
JOB = {'state': 'idle', 'msg': '', 'log': [], 'count': 0, 'at': 0, 'error': None, 'pct': 0, 'since': 0}
JOB_LOCK = threading.Lock()


def job_log(msg, state=None, pct=None, job=None):
    JOB = job if job is not None else globals()['JOB']
    if pct is not None:
        JOB['pct'] = pct
    JOB['msg'] = msg
    JOB['log'].append(datetime.now().strftime('%H:%M:%S ') + msg)
    JOB['log'] = JOB['log'][-60:]
    if state:
        JOB['state'] = state


def _is_android_runtime():
    """True when this Python process is running inside the Chaquopy Android app."""
    return (hasattr(sys, 'getandroidapilevel')
            or 'ANDROID_ARGUMENT' in os.environ
            or os.path.exists('/system/build.prop'))


def _playwright_android_message():
    return (
        'ميزة المتصفح الآلي Playwright غير مدعومة داخل نسخة Android الحالية؛ '
        'لذلك لن نحاول تثبيتها عبر pip. لجلب البيانات استخدم تصدير CSV من لوحة SAS '
        'ثم استورد الملف من داخل التطبيق. أما التحديث الآلي لآخر ظهور فيحتاج تشغيل '
        'نسخة الكمبيوتر التي تدعم Playwright.'
    )


def ensure_playwright(job=None):
    if _is_android_runtime():
        raise RuntimeError(_playwright_android_message())
    try:
        import playwright.sync_api  # noqa
        return
    except ImportError:
        pass
    import importlib
    job_log('تثبيت مكتبة playwright لأول مرة (دقيقة أو أقل)...', pct=5, job=job)
    r = subprocess.run([sys.executable, '-m', 'pip', 'install', 'playwright'], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError('تعذّر تثبيت playwright تلقائياً. نفّذ في الطرفية:\n  pip install playwright\n' + (r.stderr or '')[-300:])
    importlib.invalidate_caches()


def sas_download_export(cfg, dest_dir):
    """يفتح لوحة النظام، يسجّل الدخول (الجلسة محفوظة)، يضغط «تصدير Excel» ويرجع bytes الملف."""
    ensure_playwright()
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    url = cfg.get('url') or ''
    if not url:
        raise RuntimeError('رابط لوحة النظام غير مُدخل في ⚙️ الإعدادات')
    base = url.split('#')[0]
    target = base + '#/users/all'
    state_file = os.path.join(dest_dir, '.sas_session.json')
    dbg = os.path.join(dest_dir, '.debug')
    os.makedirs(dbg, exist_ok=True)
    export_sel = 'button[title="تصدير CSV"], button:has-text("تصدير Excel"), button:has-text("تصدير")'
    login_sel = 'input[type="password"]:visible'

    with sync_playwright() as pw:
        browser, last_err = None, None
        for opts in ({'channel': 'chrome'}, {}):
            try:
                browser = pw.chromium.launch(headless=True, **opts)
                break
            except Exception as e:  # noqa
                last_err = e
        if browser is None:
            job_log('تنزيل متصفح Chromium لأول مرة...', pct=8)
            r = subprocess.run([sys.executable, '-m', 'playwright', 'install', 'chromium'], capture_output=True, text=True)
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as e:  # noqa
                raise RuntimeError('لا يوجد متصفح للأتمتة. نفّذ: python -m playwright install chromium\n%s\n%s' % (last_err, r.stderr[-200:]))
        try:
            kw = {'accept_downloads': True, 'ignore_https_errors': True, 'locale': 'ar', 'viewport': {'width': 1500, 'height': 900}}
            if os.path.exists(state_file):
                kw['storage_state'] = state_file
            ctx = browser.new_context(**kw)
            page = ctx.new_page()
            page.set_default_timeout(30000)
            job_log('فتح لوحة النظام ' + base, pct=15)
            page.goto(target, wait_until='domcontentloaded', timeout=60000)

            def state():
                if page.locator(export_sel).first.is_visible():
                    return 'ready'
                if page.locator(login_sel).count():
                    return 'login'
                return 'wait'
            st = 'wait'
            for i in range(60):
                st = state()
                if st != 'wait':
                    break
                if i == 20:       # الجلسة المحفوظة قد تفتح الصفحة الرئيسية بدل قائمة المشتركين
                    page.evaluate("location.hash = '#/users/all'")
                page.wait_for_timeout(500)
            if st == 'login':
                job_log('تسجيل الدخول باسم ' + cfg['user'], pct=30)
                user_in = page.locator('input:visible:not([type="password"]):not([type="checkbox"]):not([type="hidden"]):not([type="radio"])').first
                user_in.fill(cfg['user'])
                page.locator(login_sel).first.fill(cfg['pass'])
                page.locator(login_sel).first.press('Enter')
                ok = False
                for _ in range(24):
                    page.wait_for_timeout(500)
                    if not page.locator(login_sel).count():
                        ok = True
                        break
                if not ok:
                    try:
                        page.locator('button[type="submit"]:visible, form button:visible').first.click(timeout=3000)
                    except Exception:
                        pass
                    for _ in range(24):
                        page.wait_for_timeout(500)
                        if not page.locator(login_sel).count():
                            ok = True
                            break
                if not ok:
                    page.screenshot(path=os.path.join(dbg, 'sas_login_failed.png'))
                    alert = ''
                    try:
                        alert = page.locator('.alert:visible, .text-danger:visible, .error:visible, [role="alert"]:visible').first.inner_text(timeout=1500)
                    except Exception:
                        pass
                    raise RuntimeError('فشل تسجيل الدخول إلى النظام — تحقق من الاسم وكلمة المرور. ' + alert.strip())
                ctx.storage_state(path=state_file)
                job_log('تم الدخول وحُفظت الجلسة', pct=42)
                page.evaluate("location.hash = '#/users/all'")
                page.wait_for_timeout(800)
            elif st == 'ready':
                job_log('الجلسة المحفوظة ما زالت صالحة', pct=42)
            else:
                page.screenshot(path=os.path.join(dbg, 'sas_unknown.png'))
                raise RuntimeError('لم تظهر صفحة الدخول ولا زر التصدير خلال 30 ثانية (راجع data/inc/.debug/sas_unknown.png)')

            job_log('انتظار تحميل جدول المشتركين', pct=52)
            page.locator(export_sel).first.wait_for(state='visible', timeout=40000)
            try:
                page.locator('table tbody tr').first.wait_for(state='visible', timeout=20000)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            try:      # رفع عدد الصفوف في الصفحة إلى الأكبر إن وُجد قائمة أحجام صفحات
                for sel in page.locator('select:visible').all():
                    opts = [o.strip() for o in sel.locator('option').all_inner_texts()]
                    nums = [int(o) for o in opts if o.isdigit()]
                    if len(opts) >= 3 and len(nums) >= 2 and len(nums) >= len(opts) - 2:
                        sel.select_option(label=str(max(nums)))
                        page.wait_for_timeout(2500)
                        job_log('عدد الصفوف في الصفحة: %d' % max(nums), pct=68)
                        break
            except Exception:
                pass

            job_log('الضغط على زر «تصدير Excel»', pct=80)
            btn = page.locator(export_sel).first
            data = None
            for attempt in range(2):
                try:
                    with page.expect_download(timeout=40000 if attempt == 0 else 25000) as dl:
                        if attempt == 0:
                            btn.click()
                        else:     # نافذة تأكيد/خيارات تصدير
                            page.locator('.modal:visible button:visible, [role="dialog"] button:visible').filter(
                                has_text=re.compile('تصدير|تحميل|تأكيد|موافق|export|download|ok', re.I)).first.click()
                    path = dl.value.path()
                    with open(path, 'rb') as f:
                        data = f.read()
                    break
                except PWTimeout:
                    continue
            if data is None:
                page.screenshot(path=os.path.join(dbg, 'sas_export_failed.png'))
                raise RuntimeError('لم يبدأ تنزيل ملف التصدير بعد الضغط على الزر (راجع data/inc/.debug/sas_export_failed.png)')
            ctx.storage_state(path=state_file)
            return data
        finally:
            browser.close()


def process_export(raw):
    """ملف التصدير (xlsx/csv) -> data/inc/users.csv + data/inc/users_export_<التاريخ>.csv. يرجع عدد المشتركين."""
    head, rows = read_table(raw)
    text, n = build_users_csv(head, rows)
    STORE.file_put('files', 'users.csv', {'text': text})
    day = datetime.now().strftime('%Y-%m-%d')
    name = 'users_export_%s.csv' % day
    with STORE.lock:
        STORE._write(STORE.p(name), '\ufeff' + rows_to_csv_text(head, rows))
        STORE.prune_exports(keep=name)        # بعد نجاح حفظ الجديد فقط
    try:
        addr_from_export(head, rows)      # عناوين حارة/بيت من التصدير -> addresses.json (فشلها لا يوقف التحديث)
    except Exception:  # noqa
        pass
    STORE._ids_cache = None
    STORE.touch()
    return n


def run_sas_refresh():
    try:
        cfg = STORE.get_config()['sas']
        raw = sas_download_export(cfg, STORE.root)
        job_log('تم تنزيل ملف التصدير — حفظ المشتركين في مجلد data', pct=90)
        n = process_export(raw)
        JOB.update(count=n, at=int(time.time() * 1000), error=None)
        job_log('✅ تم التحديث: %d مشترك' % n, 'done', pct=95)

    except Exception as e:  # noqa
        JOB['error'] = str(e)
        job_log('❌ ' + str(e), 'error')


def start_job():
    with JOB_LOCK:
        if JOB['state'] == 'running':
            return False
        JOB.update(state='running', msg='بدء التحديث...', log=[], error=None, count=0, pct=2, since=int(time.time() * 1000))
    threading.Thread(target=run_sas_refresh, daemon=True).start()
    return True



















# ---------------------------------------------------------------- العناوين (data/inc/addresses.json): {"user": "25/8"} = حارة/بيت
ADDR_LOCK = threading.Lock()
ADDR_RE = re.compile(r'^\s*(\d+)\s*[/\\\-]\s*(\d+)\s*$')
_AR_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def addr_norm(block, house=None):
    """'25','8' أو '25/8' أو '٢٥/٨' -> '25/8'. ValueError إن لم تكن أرقاماً."""
    t = (str(block) if house is None else '%s/%s' % (block, house)).translate(_AR_DIGITS)
    m = ADDR_RE.match(t)
    if not m:
        raise ValueError('اكتب الحارة والبيت أرقاماً فقط، مثل 25 و 8 (يُحفظ 25/8)')
    return '%d/%d' % (int(m.group(1)), int(m.group(2)))


def addr_text(t):
    """عنوان نصي حر (مثل «سوق النخيل») بلا حارة/بيت."""
    t = re.sub(r'\s+', ' ', str(t or '')).strip()
    if not t or len(t) > 60 or re.search(r'[\x00-\x1f<>]', t):
        raise ValueError('العنوان النصي فارغ أو طويل (الحد 60 حرفاً)')
    return t


def addr_any(v):
    """رقمي ('25/8') أو نصي حر."""
    try:
        return addr_norm(v)
    except ValueError:
        return addr_text(v)


def addr_path():
    return STORE.p('addresses.json')


def addr_get():
    with ADDR_LOCK:
        if not os.path.exists(addr_path()):
            return {'map': {}, 'exists': False}
        try:
            return {'map': json.loads(STORE._read(addr_path()) or '{}'), 'exists': True}
        except ValueError:
            return {'map': {}, 'exists': True}


def addr_set(body):
    with ADDR_LOCK:
        exists = os.path.exists(addr_path())
        try:
            m = json.loads(STORE._read(addr_path()) or '{}') if exists else {}
        except ValueError:
            m = {}
        if body.get('seed'):                                   # استيراد لمرة واحدة من الطريقة القديمة (فقط إن لم يوجد الملف)
            if not exists:
                for u, v in (body.get('bulk') or {}).items():
                    try:
                        m[str(u).strip().lower()] = addr_any(v)
                    except ValueError:
                        pass
                STORE._write(addr_path(), json.dumps(m, ensure_ascii=False, indent=0, sort_keys=True))
            return {'ok': True, 'map': m, 'count': len(m)}
        if body.get('import'):                                 # عناوين نصية قديمة: تُضاف الناقصة فقط ولا تستبدل شيئاً
            n = 0
            for u, v in (body.get('import') or {}).items():
                u = str(u).strip().lower()
                if u and u not in m:
                    try:
                        m[u] = addr_any(v)
                        n += 1
                    except ValueError:
                        pass
            if n:
                STORE._write(addr_path(), json.dumps(m, ensure_ascii=False, indent=0, sort_keys=True))
            return {'ok': True, 'map': m, 'count': n}
        u = str(body.get('u', '')).strip().lower()
        if not u:
            raise ValueError('اسم المشترك مفقود')
        if body.get('delete'):
            m.pop(u, None)
            addr = ''
        else:
            addr = addr_text(body['text']) if body.get('text') else addr_norm(body.get('block', ''), body.get('house', ''))
            m[u] = addr
        STORE._write(addr_path(), json.dumps(m, ensure_ascii=False, indent=0, sort_keys=True))
        return {'ok': True, 'addr': addr}


# «الحارة 25 / البيت 8» أو «حارة 25 بيت 8» (الفاصل اختياري)
ADDR_COMMENT_RE = re.compile(r'(?:ال)?حار[ةه]\s*:?\s*(\d+)\s*(?:[/\\\-،,|]\s*)?(?:و\s*)?(?:ال)?بيت\s*:?\s*(\d+)')


def addr_from_export(head, rows):
    """يضيف عناوين «حارة/بيت» من ملف التصدير إلى addresses.json. يرجع عدد المضاف.
    المصدر: عمود «العنوان» إن كان رقمياً (25/8)، وإلا الملاحظات («25/8» وحدها أو «حارة 25 بيت 8»)،
    وإلا نص عمود «العنوان» كما هو (إن لم يكن في اسم المشترك أرقام حارة/بيت).
    يضيف الناقص فقط ولا يستبدل عنواناً محفوظاً، فالتعديل اليدوي له الأولوية.
    """
    i_user = _find(head, ['إسم المستخدم', 'اسم المستخدم', 'username', 'user name', 'user', 'المستخدم'])
    i_addr = _find(head, ['العنوان', 'address'], r'عنوان|address')
    i_comm = _find(head, ['تعليق', 'ملاحظات', 'ملاحظة', 'comment', 'notes', 'note'], r'تعليق|ملاحظ|comment|note')
    i_names = [_find(head, ['الاسم الأول', 'الاسم الاول', 'first name', 'firstname', 'الاسم']),
               _find(head, ['اسم العائلة', 'العائلة', 'الكنية', 'الشهرة', 'last name', 'lastname'])]
    if i_user < 0:
        return 0

    def g(r, i):
        return r[i].strip() if 0 <= i < len(r) else ''

    found = {}
    for r in rows:
        u = g(r, i_user).lower()
        if not u or u in found:
            continue
        address = g(r, i_addr)
        comment = g(r, i_comm).translate(_AR_DIGITS)
        m = (ADDR_RE.match(address.translate(_AR_DIGITS)) or ADDR_RE.match(comment)
             or ADDR_COMMENT_RE.search(comment))
        if m:
            found[u] = '%d/%d' % (int(m.group(1)), int(m.group(2)))
            continue
        # عنوان نصي: لا نأخذه إن كان الاسم يحمل الحارة/البيت (الجدول يقرؤها منه)
        names = ' '.join(g(r, i) for i in i_names).translate(_AR_DIGITS)
        if re.search(r'\d\s*[/\\]\s*\d|النهض[ةه]\D{0,3}\d+\s*-\s*\d', names):
            continue
        if re.search(r'[^\W\d_]', address):          # فيه حروف (ليس «-» أو أرقاماً فقط)
            try:
                found[u] = addr_text(address)
            except ValueError:
                pass
    if not found:
        return 0
    with ADDR_LOCK:
        exists = os.path.exists(addr_path())
        try:
            m = json.loads(STORE._read(addr_path()) or '{}') if exists else {}
        except ValueError:
            return 0                      # ملف تالف: لا نكتب فوقه
        n = 0
        for u, addr in found.items():
            if u not in m:
                m[u] = addr
                n += 1
        if n:
            STORE._write(addr_path(), json.dumps(m, ensure_ascii=False, indent=0, sort_keys=True))
        return n


# ---------------------------------------------------------------- المتصلون / غير المتصلين (من users_export*.csv)
# لا اتصال بأي خادم: كل شيء يُقرأ من أحدث ملف users_export*.csv (يُحدَّث بزر «تحديث من النظام»).
#   متصل      = لديه قيمة في عمود «اخر عنوان ايبي»
#   غير متصل  = بلا IP، و«آخر خروج» = عمود «اخر ظهور»
def parse_ts(txt):
    """'2026-12-07 07:14:27' -> ms مطلقة (توقيت الشبكة = إسطنبول). 0 إن لم يُفهم."""
    m = re.match(r'\s*(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?', str(txt or ''))
    if not m:
        return 0
    y, mo, d, h, mi, sc = (int(x or 0) for x in m.groups())
    try:
        return int(datetime(y, mo, d, h, mi, sc, tzinfo=ISTANBUL).timestamp() * 1000)
    except ValueError:
        return 0


def seen_ms_map(d):
    """«اخر ظهور» → ms. لوحة النظام تصدّر الوقت بنظام 12 ساعة بلا AM/PM (23:08 تظهر 11:08).
    نكتشف ذلك تلقائياً (لا توجد أي ساعة > 12 في العمود كله) ثم نصحّح قيم يوم التصدير:
    نختار أحدث وقت ممكن (h أو h+12) لا يتجاوز وقت التصدير. الأيام الأقدم تبقى كما هي (لا يمكن معرفتها)."""
    seen = d.get('seen') or {}
    ref = int(d.get('mtime', 0) * 1000) or int(time.time() * 1000)
    out, hrs = {}, []
    for u, t in seen.items():
        ms = parse_ts(t)
        if ms:
            out[u] = ms
            hrs.append(datetime.fromtimestamp(ms / 1000, ISTANBUL).hour)
    if len(hrs) < 10 or max(hrs) > 12:          # عمود 24 ساعة (أو بيانات قليلة): لا تصحيح
        return out
    rd = datetime.fromtimestamp(ref / 1000, ISTANBUL)
    for u, ms in list(out.items()):
        dt = datetime.fromtimestamp(ms / 1000, ISTANBUL)
        if dt.date() != rd.date():
            continue
        h, best = dt.hour % 12, None
        for add in (0, 12):
            c = dt.replace(hour=h + add)
            if c <= rd + timedelta(minutes=1):
                best = c
        out[u] = int((best or dt.replace(hour=h)).timestamp() * 1000)
    return out


# ---------------------------------------------------------------- الميكروتك (RouterOS API) — قراءة فقط
# يقرأ /ppp/active/print فقط (المتصلون الآن + IP + مدة الاتصال). لا يرسل أي أمر تعديل أبداً.
import socket


class ROSError(Exception):
    pass


class ROSApi:
    def __init__(self, host, port=8728, timeout=8):
        try:
            self.s = socket.create_connection((host, int(port)), timeout=timeout)
        except OSError as e:
            raise ROSError('تعذّر الاتصال بالميكروتك %s:%s (%s) — تأكد أن خدمة API مفعّلة في IP ← Services وأن المنفذ صحيح (الافتراضي 8728، وليس منفذ WinBox)' % (host, port, e))
        self.s.settimeout(timeout)

    def _w(self, word):
        b = word.encode('utf-8')
        n = len(b)
        if n < 0x80:
            h = bytes([n])
        elif n < 0x4000:
            h = (n | 0x8000).to_bytes(2, 'big')
        elif n < 0x200000:
            h = (n | 0xC00000).to_bytes(3, 'big')
        elif n < 0x10000000:
            h = (n | 0xE0000000).to_bytes(4, 'big')
        else:
            h = b'\xf0' + n.to_bytes(4, 'big')
        self.s.sendall(h + b)

    def _recv(self, n):
        buf = b''
        while len(buf) < n:
            c = self.s.recv(n - len(buf))
            if not c:
                raise ROSError('انقطع الاتصال بالميكروتك')
            buf += c
        return buf

    def _len(self):
        c = self._recv(1)[0]
        if not c & 0x80:
            return c
        if (c & 0xC0) == 0x80:
            return ((c & 0x3F) << 8) | self._recv(1)[0]
        if (c & 0xE0) == 0xC0:
            return int.from_bytes(bytes([c & 0x1F]) + self._recv(2), 'big')
        if (c & 0xF0) == 0xE0:
            return int.from_bytes(bytes([c & 0x0F]) + self._recv(3), 'big')
        return int.from_bytes(self._recv(4), 'big')

    def _sentence(self):
        words = []
        while True:
            n = self._len()
            if n == 0:
                return words
            words.append(self._recv(n).decode('utf-8', 'replace'))

    def talk(self, words):
        for w in words:
            self._w(w)
        self._w('')
        rows, err = [], None
        while True:
            sen = self._sentence()
            if not sen:
                continue
            kind, attrs = sen[0], {}
            for w in sen[1:]:
                if w.startswith('='):
                    k, _, v = w[1:].partition('=')
                    attrs[k] = v
            if kind == '!re':
                rows.append(attrs)
            elif kind == '!trap':
                err = attrs.get('message', 'خطأ من الميكروتك')
            elif kind == '!fatal':
                raise ROSError(' '.join(sen[1:]) or 'خطأ من الميكروتك')
            elif kind == '!done':
                if err:
                    raise ROSError(err)
                return rows

    def login(self, user, pwd):
        r = self.talk(['/login', '=name=' + user, '=password=' + pwd])
        return r

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def parse_uptime(v):
    """1w2d3h4m5s -> ثوانٍ"""
    mult = {'w': 604800, 'd': 86400, 'h': 3600, 'm': 60, 's': 1}
    return sum(int(n) * mult[u] for n, u in re.findall(r'(\d+)([wdhms])', str(v or '')))


_MT = {'key': None, 'api': None}
_MT_LOCK = threading.RLock()


def mt_call(cfg, words):
    """جلسة واحدة دائمة (لا سطر «logged in» في لوغ الراوتر مع كل طلب) وتُعاد تلقائياً عند الانقطاع. أوامر print فقط."""
    key = (cfg['host'], int(cfg.get('port') or 8728), cfg.get('user', ''), cfg.get('pass', ''))
    with _MT_LOCK:
        for attempt in (0, 1):
            api, fresh = (_MT['api'] if _MT['key'] == key else None), False
            if api is None:
                if _MT['api']:
                    _MT['api'].close()
                    _MT['api'] = None
                api = ROSApi(key[0], key[1])
                try:
                    api.login(key[2], key[3])
                except Exception:
                    api.close()
                    raise
                _MT.update(key=key, api=api)
                fresh = True
            try:
                return api.talk(words)
            except (ROSError, OSError):
                api.close()
                _MT['api'] = None
                if fresh or attempt:
                    raise


def mt_active(cfg):
    return mt_call(cfg, ['/ppp/active/print', '=.proplist=.id,name,address,uptime,caller-id'])


def _un(name):
    """اسم المشترك من اسم طابور/لوغ مثل <pppoe-n401>"""
    n = str(name or '').strip().strip('<>').lower()
    return n[6:] if n.startswith('pppoe-') else n


def mt_queues(cfg, top=10):
    rows = mt_call(cfg, ['/queue/simple/print', '=.proplist=name,rate,bytes,max-limit'])
    out = []
    for r in rows:
        try:
            up, dn = (int(x or 0) for x in (r.get('rate', '0/0').split('/') + ['0'])[:2])
            bu, bd = (int(x or 0) for x in (r.get('bytes', '0/0').split('/') + ['0'])[:2])
        except ValueError:
            continue
        out.append({'u': _un(r.get('name')), 'up': up, 'down': dn, 'bup': bu, 'bdown': bd, 'limit': r.get('max-limit', '')})
    out.sort(key=lambda x: -(x['down'] + x['up']))
    return out[:top]


LOG_RE = re.compile(r'fail|reject|terminat|timeout|timed out|disconnect|invalid|logged out|authenticat|not allowed|already', re.I)


def mt_log(cfg, limit=120):
    rows = mt_call(cfg, ['/log/print', '=.proplist=time,topics,message'])
    out = []
    for r in rows:
        msg = r.get('message', '')
        if 'ppp' not in r.get('topics', '').lower() or not LOG_RE.search(msg):
            continue
        m = re.search(r'<?pppoe-([^>\s:]+)>?', msg) or re.match(r'\s*([^\s:]+):', msg)
        out.append({'time': r.get('time', ''), 'u': (m.group(1).lower() if m else ''), 'msg': msg})
    return out[-limit:][::-1]


# ---- سجل الدخول/الخروج + الذروة + الأجهزة (data/inc/history.json)
HIST = None
HIST_LOCK = threading.Lock()


def hist_load():
    global HIST
    if HIST is None:
        try:
            HIST = json.loads(STORE._read(STORE.p('history.json')) or '{}')
        except ValueError:
            HIST = {}
        for k, v in (('online', None), ('events', []), ('hourly', {}), ('macs', {}), ('at', 0), ('saved', 0)):
            HIST.setdefault(k, v)
    return HIST


def hist_record(ips, macs, now):
    with HIST_LOCK:
        H = hist_load()
        cur, changed = set(ips), False
        if H['online'] is not None and now - H['at'] < 600000:          # فجوة > 10 دقائق: لا نخمّن الأحداث
            prev = set(H['online'])
            for u in sorted(cur - prev):
                H['events'].append([now, u, 'i'])
                changed = True
            for u in sorted(prev - cur):
                H['events'].append([now, u, 'o'])
                changed = True
        H['online'], H['at'] = sorted(cur), now
        hk = datetime.fromtimestamp(now / 1000, ISTANBUL).strftime('%Y-%m-%d %H')
        h = H['hourly'].setdefault(hk, {'max': 0, 'min': 10 ** 9})
        h['max'], h['min'] = max(h['max'], len(cur)), min(h['min'], len(cur))
        for u, m in macs.items():
            lst = H['macs'].setdefault(u, [])
            if m and m not in lst:
                lst.append(m)
                del lst[:-6]
                changed = True
        if len(H['events']) > 30000:
            del H['events'][:-30000]
        for k in sorted(H['hourly'])[:-400]:
            del H['hourly'][k]
        if changed or now - H['saved'] > 120000:
            H['saved'] = now
            STORE._write(STORE.p('history.json'), json.dumps(H, ensure_ascii=False, separators=(',', ':')))


def flap_stats(days=7):
    """عدد مرات الفصل (o) والوصل (i) لكل مشترك خلال آخر N يوم، من سجل الأحداث في history.json."""
    days = max(1, min(90, int(days)))
    cut = int(time.time() * 1000) - days * 86400000
    acc, last = {}, {}
    with HIST_LOCK:
        for ts, u, k in hist_load()['events']:
            if ts < cut:
                continue
            c = acc.setdefault(u, [0, 0])          # [فصل، وصل]
            c[0 if k == 'o' else 1] += 1
            if ts > last.get(u, 0):
                last[u] = ts
    top = sorted(acc.items(), key=lambda x: (-(x[1][0] + x[1][1]), x[0]))[:100]
    return {'days': days, 'items': [{'u': u, 'd': d, 'c': c, 'at': last[u]} for u, (d, c) in top]}


def hist_view(user=None, flap_only=False):
    with HIST_LOCK:
        H = hist_load()
        now = int(time.time() * 1000)
        flap = {}                                          # عدد الانقطاعات خلال 24 ساعة — من sessions.jsonl
        S = sess_load()
        with SESS_LOCK:
            for c in reversed(S['closed']):
                if c['e'] < now - 86400000 - 600000:
                    break
                if c['e'] >= now - 86400000 and not c.get('ns'):
                    flap[c['u']] = flap.get(c['u'], 0) + 1
        if flap_only:
            return {'flap': flap}
        ev = [e for e in H['events'] if not user or e[1] == user][-400:][::-1]
        hk = sorted(H['hourly'])[-72:]
        return {'flap': flap, 'events': ev, 'hourly': [[k, H['hourly'][k]['max'], H['hourly'][k]['min']] for k in hk],
                'macs': {u: m for u, m in H['macs'].items() if len(m) >= 3}}


# ---------------------------------------------------------------- سجل الجلسات الدقيق (data/inc/sessions.jsonl)
# كل جلسة PPPoE = سطر JSON واحد عند الإغلاق، والأوقات ms مطلقة (UTC epoch) + نص إسطنبول للقراءة اليدوية. لا تتأثر بتوقيت الجهاز.
#   open : دخول — البداية = (لحظة القراءة − uptime) وتُصقَل بأصغر قيمة عبر القراءات (دقة ≈ ثانية)
#   close: خروج — النهاية تقدير أولي ثم يُصحَّح بوقت سطر "logged out" الحقيقي من لوغ الراوتر (src=log)
#   fix  : تصحيح نهاية جلسة مغلقة (يُدمج عند الضغط)
# src: poll = منتصف آخر قراءتين (±2.5ث) | reconnect = أعاد الاتصال بين قراءتين | gap = البرنامج/الراوتر كان غير متاح (آخر مشاهدة) | log = من لوغ الراوتر
import calendar

SESS_FILE = 'sessions.jsonl'
SESS_BEAT = 'sessions.beat'         # آخر لحظة كان فيها البرنامج يراقب (لتقدير الجلسات التي انتهت أثناء إيقافه)
SESS_POLL = 5                       # ثوانٍ بين قراءتين من الميكروتك
SESS_KEEP_DAYS = 180
SESS_MAX = 60000
SESS = None
SESS_LOCK = threading.RLock()
LOGOUT_RE = re.compile(r'\s*<?(?:pppoe-)?([^>\s:,]+)>?:?\s+logged out', re.I)
_MON = {m: i + 1 for i, m in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split())}
_CLK = {'t': 0, 'off': 3 * 3600000, 'skew': 0}


def _ist(ms):
    return datetime.fromtimestamp(ms / 1000, ISTANBUL).strftime('%Y-%m-%d %H:%M:%S')


def _sess_append(*recs):
    try:
        with open(STORE.p(SESS_FILE), 'a', encoding='utf-8') as f:
            f.write(''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in recs))
    except OSError:
        pass


def _close_rec(c):
    r = {'k': 'close', 'u': c['u'], 's': c['s'], 'e': c['e'], 'd': max(0, (c['e'] - c['s']) // 1000), 'src': c['src'],
         'ip': c.get('ip', ''), 'mac': c.get('mac', ''), 'st': _ist(c['s']), 'et': _ist(c['e'])}
    if c.get('ns'):
        r['ns'] = 1                                   # البداية غير معروفة (سطر الدخول خرج من لوغ الراوتر): s = e
    if c.get('cause'):
        r['cause'] = c['cause']                       # سبب التوقف من SAS (Lost-Carrier ...)
    if c.get('amb'):
        r['amb'] = 1                                  # صباح/مساء غير مؤكد (ملف SAS بلا AM/PM)
    return r


def _open_rec(u, o):
    return {'k': 'open', 't': o['last'], 'u': u, 's': o['s'], 'ip': o.get('ip', ''), 'mac': o.get('mac', ''), 'id': o.get('id', ''), 'st': _ist(o['s'])}


def sess_load():
    global SESS
    with SESS_LOCK:
        if SESS is not None:
            return SESS
        S = {'open': {}, 'closed': [], 'last': {}, 'beat': 0, 'pending': [], 't': 0, 'beat_saved': 0, 'compact_at': 0, 'lines': 0, 'empty': 0, 'seen': {}}
        try:
            S['beat'] = int((STORE._read(STORE.p(SESS_BEAT)) or '0').strip() or 0)
        except ValueError:
            pass
        for line in (STORE._read(STORE.p(SESS_FILE)) or '').splitlines():
            try:
                r = json.loads(line)
                k, u = r.get('k'), r.get('u')
                if k == 'open' and u:
                    S['open'][u] = {'s': int(r['s']), 'ip': r.get('ip', ''), 'mac': r.get('mac', ''), 'id': r.get('id', ''), 'last': int(r.get('t') or r['s'])}
                elif k == 'close' and u:
                    S['open'].pop(u, None)
                    c = {'u': u, 's': int(r['s']), 'e': int(r['e']), 'src': r.get('src', 'poll'), 'ip': r.get('ip', ''), 'mac': r.get('mac', '')}
                    if r.get('ns'):
                        c['ns'] = True
                    if r.get('cause'):
                        c['cause'] = r['cause']
                    if r.get('amb'):
                        c['amb'] = True
                    S['closed'].append(c)
                    S['last'][u] = c
                elif k == 'seen' and u:
                    S['seen'][u] = int(r['e'])
                elif k == 'fix' and u:
                    for c in reversed(S['closed']):
                        if c['u'] == u and c['s'] == r['s']:
                            c['e'], c['src'] = int(r['e']), r.get('src', 'log')
                            break
                else:
                    continue
                S['lines'] += 1
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        S['closed'].sort(key=lambda c: c['e'])           # الترتيب بالنهاية (قد تُلحق جلسات مستوردة خارج الترتيب)
        S['last'] = {c['u']: c for c in S['closed']}
        for o in S['open'].values():                     # آخر مشاهدة لجلسة مفتوحة = آخر نبضة قبل إيقاف البرنامج
            o['last'] = max(o['last'], S['beat'])
        del S['closed'][:-SESS_MAX]
        SESS = S
        if S['lines'] > len(S['closed']) + len(S['open']) + 2000:
            _sess_compact(S, int(time.time() * 1000))
        return S


def _sess_compact(S, now):
    """إعادة كتابة الملف: إدماج التصحيحات + حذف ما هو أقدم من SESS_KEEP_DAYS."""
    cutoff = now - SESS_KEEP_DAYS * 86400000
    S['closed'] = [c for c in S['closed'] if c['e'] >= cutoff][-SESS_MAX:]
    keep = set(id(c) for c in S['closed'])
    S['last'] = {u: c for u, c in S['last'].items() if id(c) in keep}
    lines = ([_close_rec(c) for c in S['closed']] + [_open_rec(u, o) for u, o in S['open'].items()]
             + [{'k': 'seen', 't': now, 'u': u, 'e': e, 'et': _ist(e)} for u, e in S['seen'].items()])
    STORE._write(STORE.p(SESS_FILE), ''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in lines))
    S['lines'], S['compact_at'] = len(lines), now


def _same_sess(o, c):
    if o.get('id') and c.get('id') and o['id'] != c['id']:
        return False
    return c['s'] is None or abs(c['s'] - o['s']) <= 30000


def _close_sess(S, u, o, now, nxt, out):
    gap = now - o['last']
    if gap <= (3 * SESS_POLL + 2) * 1000:              # مراقبة متواصلة: النهاية بين آخر مشاهدة ولحظة الاكتشاف
        if nxt:
            e, src = max(o['last'], min(nxt, now)), 'reconnect'
        else:
            e, src = (o['last'] + now) // 2, 'poll'
    else:                                              # فجوة: لا نخمّن أكثر من آخر مشاهدة
        e, src = o['last'], 'gap'
    c = {'u': u, 's': o['s'], 'e': max(o['s'], int(e)), 'src': src, 'ip': o.get('ip', ''), 'mac': o.get('mac', '')}
    S['open'].pop(u, None)
    S['closed'].append(c)
    S['last'][u] = c
    S['pending'].append({'c': c, 'hi': (now if src == 'gap' else c['e']) + 120000, 'at': now})
    out.append(_close_rec(c))


def sess_record(rows, now):
    """يُستدعى مع كل قراءة ناجحة لـ /ppp/active (rows) — يفتح/يغلق الجلسات ويكتب السجل."""
    S = sess_load()
    with SESS_LOCK:
        if now < S['t']:
            return
        if not rows and len(S['open']) >= 5 and S['empty'] < 1:   # قائمة فارغة مفاجئة: نتأكد بقراءة ثانية قبل إغلاق كل الجلسات
            S['empty'] += 1
            return
        S['empty'] = 0
        S['t'] = now
        cur = {}
        for r in rows:
            u = (r.get('name') or '').strip().lower()
            if u:
                up = r.get('uptime')
                cur[u] = {'s': (now - parse_uptime(up) * 1000) if up else None, 'ip': r.get('address', ''),
                          'mac': (r.get('caller-id') or '').upper(), 'id': r.get('.id', '')}
        out = []
        for u in list(S['open']):
            o, c = S['open'][u], cur.get(u)
            if c and _same_sess(o, c):
                continue
            _close_sess(S, u, o, now, (c['s'] if c['s'] is not None else now) if c else None, out)
        for u, c in cur.items():
            o = S['open'].get(u)
            if o:
                o['last'] = now
                if c['s'] is not None and c['s'] < o['s']:
                    o['s'] = c['s']
                o['ip'], o['mac'] = c['ip'] or o.get('ip', ''), c['mac'] or o.get('mac', '')
                continue
            S['open'][u] = {'s': c['s'] if c['s'] is not None else now, 'ip': c['ip'], 'mac': c['mac'], 'id': c['id'], 'last': now}
            out.append(_open_rec(u, S['open'][u]))
        if out:
            _sess_append(*out)
            S['lines'] += len(out)
        if now - S['beat_saved'] >= 30000:
            S['beat_saved'] = now
            try:
                STORE._write(STORE.p(SESS_BEAT), str(now))
            except OSError:
                pass
        S['beat'] = now
        if len(S['closed']) > SESS_MAX + 1000:
            del S['closed'][:-SESS_MAX]
        if not S['compact_at']:
            S['compact_at'] = now
        elif now - S['compact_at'] > 86400000:
            _sess_compact(S, now)


def sess_since(ips):
    """بداية الجلسة الحالية (ms مطلقة) لكل متصل — ثابتة بين القراءات."""
    S = sess_load()
    with SESS_LOCK:
        return {u: S['open'][u]['s'] for u in ips if u in S['open']}


def apply_router_off(last_off, ips):
    """آخر ظهور لغير المتصلين من sessions.jsonl: الأحدث بين (آخر جلسة مسجَّلة) و(«اخر ظهور» الصريح AM/PM من صفحة SAS)."""
    S = sess_load()
    with SESS_LOCK:
        for u in set(S['last']) | set(S['seen']):
            if u in ips:
                continue
            c, sn = S['last'].get(u), S['seen'].get(u)
            e = max((c['e'] if c and not (c.get('amb') and sn) else 0), sn or 0)    # جلسة غامضة AM/PM تُهمَل إن وُجد «اخر ظهور» صريح
            if e:
                last_off[u] = e
    return last_off


def sess_view(user=None, limit=200):
    S = sess_load()
    with SESS_LOCK:
        now = int(time.time() * 1000)
        lim = now - 86400000
        op = [{'u': u, 's': o['s'], 'st': _ist(o['s']), 'ip': o.get('ip', ''), 'mac': o.get('mac', ''), 'open': True}
              for u, o in S['open'].items() if not user or u == user]
        cl, n24, up24, longest = [], 0, 0, 0
        for c in reversed(S['closed']):
            if user and c['u'] != user:
                continue
            if len(cl) < limit:
                cl.append(dict(c, st=_ist(c['s']), et=_ist(c['e']), d=None if c.get('ns') else max(0, (c['e'] - c['s']) // 1000)))
            if user and c['e'] >= lim and not c.get('ns'):
                n24 += 1
                up24 += max(0, c['e'] - max(c['s'], lim))
            if user and not c.get('ns'):
                longest = max(longest, c['e'] - c['s'])
        out = {'open': op, 'closed': cl, 'total': len(S['closed']), 'file': SESS_FILE,
               'sync': {'router': {'at': BF['at'], 'added': BF['added']}, 'sas': SAS_LAST[-10:],
                        'lastseen': {k: LS_JOB.get(k) for k in ('state', 'at', 'count', 'rows', 'skipped', 'error')}}}
        if user:
            for o in op:
                up24 += max(0, now - max(o['s'], lim))
            out['stats'] = {'sessions24h': n24, 'online24hSec': up24 // 1000, 'longestSec': longest // 1000}
        return out


# ---- تصحيح نهاية الجلسة من لوغ الراوتر (سطر "logged out" بوقته الحقيقي بالثانية)
def _router_local_ms(txt, ref):
    """نص وقت الراوتر (محلي) → ms 'محلية'. ref = الآن بالتوقيت المحلي للراوتر لاستنتاج التاريخ/السنة الناقصة."""
    txt = str(txt or '').strip().lower()
    try:
        m = re.match(r'(\d{4})-(\d{2})-(\d{2})[ t](\d{2}):(\d{2}):(\d{2})', txt)
        if m:
            return calendar.timegm(tuple(int(x) for x in m.groups())) * 1000
        m = re.match(r'([a-z]{3})/(\d{1,2})(?:/(\d{4}))?\s+(\d{2}):(\d{2}):(\d{2})', txt)
        if m and m.group(1) in _MON:
            mo, d, y = _MON[m.group(1)], int(m.group(2)), int(m.group(3) or 0)
            h, mi, sc = int(m.group(4)), int(m.group(5)), int(m.group(6))
            if y:
                return calendar.timegm((y, mo, d, h, mi, sc)) * 1000
            ry = datetime.fromtimestamp(ref / 1000, timezone.utc).year
            t = calendar.timegm((ry, mo, d, h, mi, sc)) * 1000
            return t if t <= ref + 86400000 else calendar.timegm((ry - 1, mo, d, h, mi, sc)) * 1000
        m = re.match(r'(\d{2}):(\d{2}):(\d{2})$', txt)
        if m:
            t = ref - ref % 86400000 + ((int(m.group(1)) * 60 + int(m.group(2))) * 60 + int(m.group(3))) * 1000
            return t if t <= ref + 60000 else t - 86400000
    except (ValueError, OverflowError):
        pass
    return 0


def mt_clock(cfg):
    """إزاحة توقيت الراوتر عن UTC وانحراف ساعته عن ساعة هذا الجهاز (يُخزَّن 10 دقائق)."""
    if time.time() * 1000 - _CLK['t'] < 600000:
        return _CLK
    r = (mt_call(cfg, ['/system/clock/print']) or [{}])[0]
    after = int(time.time() * 1000)
    ref = _router_local_ms('%s %s' % (r.get('date', ''), r.get('time', '')), after + 3 * 3600000)
    off = None
    g = re.match(r'([+-])(\d{1,2}):?(\d{2})$', str(r.get('gmt-offset', '')).strip())
    if g:
        off = (1 if g.group(1) == '+' else -1) * (int(g.group(2)) * 3600 + int(g.group(3)) * 60) * 1000
    skew = 0
    if ref:
        if off is None:
            off = int(round((ref - after) / 900000.0)) * 900000
        skew = ref - off - after
        if abs(skew) > 3600000:
            skew = 0
    _CLK.update(t=after, off=off if off is not None else 3 * 3600000, skew=int(skew))
    return _CLK


LOGIN_RE = re.compile(r'\s*<?(?:pppoe-)?([^>\s:,]+)>?:?\s+logged in', re.I)
BF = {'next': 0, 'at': 0, 'added': 0}                                 # حالة المزامنة مع لوغ الراوتر
MIN_VALID_MS = 1577836800000                                          # 2020-01-01: أقدم من ذلك = ساعة الراوتر لم تُضبط بعد


def _merge_events(lst):
    """ترتيب + دمج التكرار (نفس الحدث مرتين خلال 3 ثوانٍ)."""
    lst.sort(key=lambda x: (x[0], x[1] == 'i'))
    out = []
    for e in lst:
        if out and out[-1][1] == e[1] and e[0] - out[-1][0] <= 3000:
            continue
        out.append(e)
    return out


def mt_ppp_log(cfg, now):
    """أحداث الدخول/الخروج من لوغ الراوتر: {مستخدم: [(t, 'i'|'o'), ...]} مرتبة (t ms مطلقة)."""
    clk = mt_clock(cfg)
    rows = mt_call(cfg, ['/log/print', '=.proplist=time,topics,message'])
    ev = {}
    for r in rows:
        if 'ppp' not in (r.get('topics') or '').lower():
            continue
        msg = r.get('message') or ''
        m, k = LOGOUT_RE.match(msg), 'o'
        if not m:
            m, k = LOGIN_RE.match(msg), 'i'
        if not m:
            continue
        loc = _router_local_ms(r.get('time', ''), now + clk['off'])
        t = loc - clk['off'] - clk['skew'] if loc else 0
        if t >= MIN_VALID_MS:
            ev.setdefault(m.group(1).lower(), []).append((t, k))
    return {u: _merge_events(v) for u, v in ev.items()}


def mt_logouts(cfg, now):
    return {u: [t for t, k in v if k == 'o'] for u, v in mt_ppp_log(cfg, now).items()}


def sess_backfill(cfg, now):
    """يملأ من لوغ الراوتر جلسات انتهت والبرنامج متوقف (بقدر ما يحتفظ به اللوغ). آمن للتكرار. يعيد عدد المضاف."""
    S = sess_load()
    ev = mt_ppp_log(cfg, now)                            # طلب شبكة: خارج القفل
    with SESS_LOCK:
        new = _sess_pairs_add(S, ev, now)
        BF['at'], BF['added'] = now, new
        return new


def _sess_pairs_add(S, ev, now):
    known = {}
    for c in S['closed']:
        known.setdefault(c['u'], []).append((c['s'], c['e']))
    for u, o in S['open'].items():
        known.setdefault(u, []).append((o['s'], now + 86400000))

    def dup(u, s, e):
        for ks, ke in known.get(u, ()):
            if abs(ke - e) <= 5000 or (ks < e - 2000 and ke > s + 2000):
                return True
        return False
    new = []
    for u, lst in ev.items():
        cur_in = None
        for t, k in lst:
            if k == 'i':
                cur_in = t
                continue
            s, ns, cur_in = (cur_in if cur_in is not None else t), cur_in is None, None
            if t > now or t < s or dup(u, s, t):
                continue
            c = {'u': u, 's': s, 'e': t, 'src': 'log', 'ip': '', 'mac': ''}
            if ns:
                c['ns'] = True
            known.setdefault(u, []).append((s, t))
            new.append(c)
    _sess_add_closed(S, new)
    return len(new)


def _sess_add_closed(S, new):
    if new:
        S['closed'].extend(new)
        S['closed'].sort(key=lambda c: c['e'])
        S['last'] = {c['u']: c for c in S['closed']}
        _sess_append(*[_close_rec(c) for c in new])
        S['lines'] += len(new)


# ---------------------------------------------------------------- «اخر ظهور» لغير المتصلين من صفحة SAS (#/users/filter?online=0)
# الصفحة تعرض الوقت مع am/pm صريحة (على عكس ملف التصدير) فلا غموض. يُقرأ الجدول بمتصفح آلي ويُحفظ في sessions.jsonl (k=seen).
LS_JOB = {'state': 'idle', 'at': 0, 'count': 0, 'rows': 0, 'skipped': 0, 'error': None}
LS_LOCK = threading.Lock()
LASTSEEN_JS = r"""() => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const txt = e => e.innerText.replace(/\s+/g, ' ').trim();
  /* 1) جدول SAS الفعلي: ngx-datatable (أدوار ARIA: columnheader / row / cell) */
  const hc = [...document.querySelectorAll('[role="columnheader"]')].filter(vis);
  if (hc.length) {
    const head = hc.map(h => h.getAttribute('title') || txt(h));
    const rows = [...document.querySelectorAll('[role="row"]')].filter(r => vis(r) && r.querySelector('[role="cell"]'))
      .map(r => [...r.querySelectorAll('[role="cell"]')].map(txt));
    return {head, rows};
  }
  /* 2) جدول HTML عادي (احتياط) */
  const tabs = [...document.querySelectorAll('table')].filter(vis);
  let head = null, best = null;
  for (const t of tabs) {
    const h = [...t.querySelectorAll('thead th, thead td')].map(txt);
    if (!head && h.some(x => x.includes('المستخدم'))) head = h;
    const rows = [...t.querySelectorAll('tbody tr')].filter(vis);
    if (!best || rows.length > best.length) best = rows;
  }
  if (!head) return null;
  return {head, rows: (best || []).map(tr => [...tr.querySelectorAll('td')].map(txt))};
}"""


def sas_seen_ms(txt):
    """«pm 06:57:05 2026/12/15» أو «2026/12/15 06:57:05 pm» → ms مطلقة (توقيت إسطنبول). 0 إن لم يوجد وقت واضح (بلا am/pm مع ساعة ≤ 12 = غامض)."""
    t = str(txt or '').translate(_AR_DIGITS)
    d = re.search(r'(\d{4})/(\d{1,2})/(\d{1,2})', t)
    c = re.search(r'(\d{1,2}):(\d{2}):(\d{2})', t)
    if not (d and c):
        return 0
    mer = re.search(r'(?<![A-Za-z])(am|pm)(?![A-Za-z])|(ص|م)', t, re.I)
    h = int(c.group(1))
    if mer:
        pm = (mer.group(1) or mer.group(2) or '').lower() in ('pm', 'م')
        h = h % 12 + (12 if pm else 0)
    elif h <= 12:
        return 0
    try:
        return _abs_ms(int(d.group(1)), int(d.group(2)), int(d.group(3)), h, int(c.group(2)), int(c.group(3)))
    except ValueError:
        return 0


def sas_lastseen_parse(data):
    """{head, rows} من الجدول → ({مستخدم: ms}, عدد الصفوف, عدد المتجاهَل)."""
    if not data or not data.get('head'):
        raise ValueError('لم أجد جدول المشتركين في الصفحة (راجع data/inc/.debug/sas_lastseen.html)')
    head = data['head']
    iu = next((i for i, h in enumerate(head) if 'المستخدم' in h), None)
    iv = next((i for i, h in enumerate(head) if 'ظهور' in h), None)
    if iu is None or iv is None:
        raise ValueError('لم أجد عمودي «اسم المستخدم» و«اخر ظهور» في الجدول: ' + ' | '.join(head))
    out, skipped = {}, 0
    for r in data.get('rows', []):
        if len(r) <= max(iu, iv):
            continue
        u = (r[iu].split() or [''])[0].strip().lower()
        ms = sas_seen_ms(r[iv])
        if u and ms:
            out[u] = ms
        elif u and r[iv].strip():
            skipped += 1
    return out, len(data.get('rows', [])), skipped


def sess_set_seen(seen, now):
    """يحفظ «اخر ظهور» في sessions.jsonl (سطر فقط عند تغيّر القيمة). يعيد عدد المحدَّث."""
    S = sess_load()
    with SESS_LOCK:
        out = []
        for u, e in seen.items():
            if e <= now + 60000 and S['seen'].get(u) != e:
                S['seen'][u] = e
                out.append({'k': 'seen', 't': now, 'u': u, 'e': e, 'et': _ist(e)})
        if out:
            _sess_append(*out)
            S['lines'] += len(out)
        return len(out)


def _sas_open_page(pw, cfg, dest_dir, target_hash, is_ready):
    """يفتح لوحة SAS بالجلسة المحفوظة أو بتسجيل الدخول ثم يصل إلى target_hash. يعيد (browser, ctx, page, state_file)."""
    url = cfg.get('url') or ''
    if not url:
        raise RuntimeError('رابط لوحة النظام غير مُدخل في ⚙️ الإعدادات')
    base = url.split('#')[0]
    state_file = os.path.join(dest_dir, '.sas_session.json')
    dbg = os.path.join(dest_dir, '.debug')
    os.makedirs(dbg, exist_ok=True)
    login_sel = 'input[type="password"]:visible'
    browser = None
    for opts in ({'channel': 'chrome'}, {}):
        try:
            browser = pw.chromium.launch(headless=True, **opts)
            break
        except Exception:  # noqa
            pass
    if browser is None:
        raise RuntimeError('لا يوجد متصفح للأتمتة. نفّذ: python -m playwright install chromium')
    try:
        kw = {'ignore_https_errors': True, 'locale': 'ar', 'viewport': {'width': 1500, 'height': 900}}
        if os.path.exists(state_file):
            kw['storage_state'] = state_file
        ctx = browser.new_context(**kw)
        page = ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(base + target_hash, wait_until='domcontentloaded', timeout=60000)
        st = 'wait'
        for i in range(60):
            if is_ready(page):
                st = 'ready'
                break
            if page.locator(login_sel).count():
                st = 'login'
                break
            if i == 20:
                page.evaluate('h => { location.hash = h; }', target_hash)
            page.wait_for_timeout(500)
        if st == 'login':
            page.locator('input:visible:not([type="password"]):not([type="checkbox"]):not([type="hidden"]):not([type="radio"])').first.fill(cfg['user'])
            page.locator(login_sel).first.fill(cfg['pass'])
            page.locator(login_sel).first.press('Enter')
            for _ in range(48):
                page.wait_for_timeout(500)
                if not page.locator(login_sel).count():
                    break
            else:
                page.screenshot(path=os.path.join(dbg, 'sas_login_failed.png'))
                raise RuntimeError('فشل تسجيل الدخول إلى SAS — تحقق من الاسم وكلمة المرور في ⚙️')
            ctx.storage_state(path=state_file)
            page.evaluate('h => { location.hash = h; }', target_hash)
            page.wait_for_timeout(800)
        elif st == 'wait':
            page.screenshot(path=os.path.join(dbg, 'sas_unknown.png'))
            try:
                with open(os.path.join(dbg, 'sas_unknown.html'), 'w', encoding='utf-8') as f:
                    f.write(page.content())
            except Exception:  # noqa
                pass
            raise RuntimeError('لم تظهر صفحة الدخول ولا الجدول خلال 30 ثانية (راجع data/inc/.debug/sas_unknown.png و sas_unknown.html)')
        for _ in range(80):                                   # بعد تسجيل الدخول: ننتظر ظهور الجدول
            if is_ready(page):
                break
            page.wait_for_timeout(500)
        return browser, ctx, page, state_file
    except Exception:
        browser.close()
        raise


def _lastseen_ready(page):
    """الصفحة جاهزة: صفوف ظاهرة في جدول مرئي، أو عبارة «اجمالي النتائج» (حتى لو كان الجدول فارغاً). :visible يتجاوز الجداول المخفية."""
    try:
        return (page.locator('datatable-body-row').count() > 0 or page.locator('table tbody tr:visible').count() > 0
                or page.get_by_text('اجمالي النتائج').count() > 0)
    except Exception:  # noqa
        return False


def sas_scrape_lastseen(cfg, dest_dir, install=False):
    if _is_android_runtime():
        raise RuntimeError(_playwright_android_message())
    if install:
        ensure_playwright()
    else:
        try:
            import playwright.sync_api  # noqa
        except ImportError:
            raise RuntimeError('مكتبة playwright غير مثبتة — اضغط «تحديث» يدوياً مرة واحدة لتثبيتها')
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser, ctx, page, sf = _sas_open_page(pw, cfg, dest_dir, '#/users/filter?online=0', _lastseen_ready)
        try:
            rows_sel = 'datatable-body-row, table tbody tr'
            for _ in range(30):                                   # ننتظر اكتمال ظهور الصفوف (عددها يستقر) ثم نقرأ
                n = page.locator(rows_sel).count()
                page.wait_for_timeout(500)
                if n and n == page.locator(rows_sel).count():
                    break
            try:                                                  # أكبر عدد صفوف في الصفحة
                for sel in page.locator('select:visible').all():
                    opts = [o.strip() for o in sel.locator('option').all_inner_texts()]
                    nums = [int(o) for o in opts if o.isdigit()]
                    if len(opts) >= 3 and len(nums) >= 2 and len(nums) >= len(opts) - 2:
                        sel.select_option(label=str(max(nums)))
                        page.wait_for_timeout(2000)
                        break
            except Exception:  # noqa
                pass
            data = page.evaluate(LASTSEEN_JS)
            if not data or not data.get('rows'):                  # لم نجد جدولاً/صفوفاً: نحفظ الصفحة للتشخيص
                try:
                    dbg = os.path.join(dest_dir, '.debug')
                    os.makedirs(dbg, exist_ok=True)
                    page.screenshot(path=os.path.join(dbg, 'sas_lastseen.png'))
                    with open(os.path.join(dbg, 'sas_lastseen.html'), 'w', encoding='utf-8') as f:
                        f.write(page.content())
                except Exception:  # noqa
                    pass
            ctx.storage_state(path=sf)
        finally:
            browser.close()
    return data


def run_lastseen(install=False):
    try:
        cfg = STORE.get_config()['sas']
        if not (cfg.get('user') and cfg.get('pass')):
            raise RuntimeError('بيانات دخول SAS غير مُدخلة في ⚙️')
        seen, rows, skipped = sas_lastseen_parse(sas_scrape_lastseen(cfg, STORE.root, install))
        now = int(time.time() * 1000)
        n = sess_set_seen(seen, now)
        LS_JOB.update(state='done', at=now, count=len(seen), rows=rows, skipped=skipped, error=None, changed=n)
    except Exception as e:  # noqa
        LS_JOB.update(state='error', error=str(e)[:300], at=int(time.time() * 1000))


def start_lastseen(install=False):
    with LS_LOCK:
        if LS_JOB['state'] == 'running':
            return False
        LS_JOB['state'] = 'running'
    threading.Thread(target=run_lastseen, args=(install,), daemon=True).start()
    return True


# ---------------------------------------------------------------- استيراد «سجل جلسات المشترك» من لوحة SAS (CSV)
# الملف يكتب الوقت بنظام 12 ساعة بلا AM/PM، فيُستنتج الصباح/المساء من: المدة + تاريخ ووقت النهاية + ترتيب الجلسات المتتالية
# (لا تتداخل) + جلسات الراوتر المعروفة في sessions.jsonl. ما بقي غامضاً يُعلَّم amb.
SAS_DIR = 'session_logs'
SAS_LAST = []                                                         # نتائج آخر عمليات استيراد (للعرض)
_AMPM = r'\s*([AaPp][Mm]|ص|م)?'
_TS_RE = re.compile(r'\s*(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2}):(\d{2})' + _AMPM + r'\s*$')


def _sas_ts(txt):
    m = _TS_RE.match(txt or '')
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    mer = (m.group(7) or '').lower()
    return y, mo, d, h, mi, s, ('a' if mer in ('am', 'ص') else 'p' if mer in ('pm', 'م') else '')


def _dur_s(txt):
    m = re.match(r'\s*(\d+):(\d{2}):(\d{2})\s*$', txt or '')
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def _abs_ms(y, mo, d, h, mi, s):
    return int(datetime(y, mo, d, tzinfo=ISTANBUL).timestamp() * 1000) + ((h * 60 + mi) * 60 + s) * 1000


def sas_parse_csv(text, filename=''):
    """→ (user, rows[oldest→newest]) ؛ كل صف {'c': [(s_ms, e_ms)...مرشَّحات], ip, mac, cause, row}."""
    lines = text.lstrip('\ufeff').splitlines()
    hi = next((i for i, l in enumerate(lines) if l.split(',')[0].strip() == '#'), None)
    if hi is None:
        raise ValueError('ليس ملف «سجل جلسات المشترك» من SAS (لا يوجد صف العناوين #)')
    user = ''
    for l in lines[:hi]:
        if 'المشترك' in l:
            user = re.split(r'[—–-]', l)[-1].strip().strip(',').lower()
    if not user:
        m = re.match(r'session_log_(.+?)_\d{4}-\d{2}-\d{2}', os.path.basename(filename), re.I)
        user = m.group(1).lower() if m else ''
    if not user:
        raise ValueError('لم أجد اسم المشترك في الملف')
    head = [h.strip() for h in next(csv.reader([lines[hi]]))]

    def col(words, default):
        for i, h in enumerate(head):
            if any(w in h for w in words):
                return i
        return default
    c_s, c_e, c_ip, c_mac, c_dur, c_why = col(('بداية',), 1), col(('نهاية',), 2), col(('الايبي', 'ايبي'), 3), col(('الماك',), 4), col(('الوقت',), 7), col(('التوقف', 'سبب'), 11)
    raw = []
    for r in csv.reader(lines[hi + 1:]):
        g = lambda i: r[i].strip() if 0 <= i < len(r) else ''
        s, e, dur = _sas_ts(g(c_s)), _sas_ts(g(c_e)), _dur_s(g(c_dur))
        if not (r and r[0].strip().isdigit() and s and e):      # صف ناقص/تذييل/جلسة ما زالت مفتوحة
            continue
        raw.append({'s': s, 'e': e, 'dur': dur, 'ip': g(c_ip), 'mac': g(c_mac).upper(), 'cause': g(c_why), 'row': int(r[0])})
    if not raw:
        return user, []
    h24 = any(x['s'][3] > 12 or x['e'][3] > 12 or x['s'][3] == 0 or x['e'][3] == 0 or x['s'][6] or x['e'][6] for x in raw)
    for x in raw:
        (y, mo, d, h, mi, sc, mer), E = x['s'], x['e']
        if mer:                                                    # وُجدت علامة AM/PM صريحة
            hh = h % 12 + (12 if mer == 'p' else 0)
            starts = [_abs_ms(y, mo, d, hh, mi, sc)]
        elif h24:                                                  # نظام 24 ساعة: لا غموض
            starts = [_abs_ms(y, mo, d, h, mi, sc)]
        else:
            starts = [_abs_ms(y, mo, d, h % 12, mi, sc), _abs_ms(y, mo, d, h % 12 + 12, mi, sc)]
        e_date = _abs_ms(E[0], E[1], E[2], 0, 0, 0)
        e_clk = (E[3] % 12) * 3600 + E[4] * 60 + E[5]
        if E[6]:
            e_clk = (E[3] % 12 + (12 if E[6] == 'p' else 0)) * 3600 + E[4] * 60 + E[5]
        cands = []
        for st in starts:
            if x['dur'] is None:
                en = e_date + e_clk * 1000
                if h24 or E[6]:
                    cands.append((st, en))
                continue
            en = st + x['dur'] * 1000
            same_day = e_date <= en < e_date + 86400000
            mod = 86400 if (h24 or E[6]) else 43200
            diff = ((en - e_date) // 1000 - e_clk + mod // 2) % mod - mod // 2
            if same_day and abs(diff) <= 15:                       # المدة المسجَّلة تختلف أحياناً بضع ثوانٍ عن (النهاية − البداية)
                cands.append((st, en - diff * 1000))                 # وقت النهاية المعتمد = نص «نهاية الجلسة» حرفياً
        if not cands:                                              # صف غير متسق: نعتمد البداية + المدة ونعلّمه
            cands = [(st, st + (x['dur'] or 0) * 1000) for st in starts]
            x['weird'] = True
        x['c'] = cands
    first, last = raw[0]['s'], raw[-1]['s']
    if (first[0], first[1], first[2]) >= (last[0], last[1], last[2]):      # SAS يعرض الأحدث أولاً
        raw.reverse()
    return user, raw


def sas_resolve(rows, known, now):
    """يختار مرشَّحاً لكل صف (Viterbi): الجلسات المتتالية لا تتداخل، وأقل فجوات، وتطابق جلسات الراوتر المعروفة. → [(s, e, amb)]"""
    n, BIG = len(rows), 5000.0
    if not n:
        return []

    def unary(c):
        s, e = c
        for ks, ke in known:
            if abs(ks - s) <= 120000 or abs(ke - e) <= 120000:
                return -1000.0
        for ks, ke in known:
            if ks < e - 30000 and ke > s + 30000:
                return 1000.0
        return 0.0

    def trans(c0, c1):                                             # c0 أقدم من c1
        gap = c1[0] - c0[1]
        return BIG if gap < -5000 else gap / 3600000.0

    def tail(c):
        return BIG if c[1] > now + 60000 else 0.001 * (now - c[1]) / 3600000.0
    C = [r['c'] for r in rows]
    f = [[unary(c) for c in C[0]]]
    bp = [[None] * len(C[0])]
    for i in range(1, n):
        fi, bi = [], []
        for c in C[i]:
            best, arg = min(((f[i - 1][k] + trans(p, c), k) for k, p in enumerate(C[i - 1])), key=lambda x: x[0])
            fi.append(best + unary(c))
            bi.append(arg)
        f.append(fi)
        bp.append(bi)
    b = [None] * n
    b[n - 1] = [tail(c) for c in C[n - 1]]
    for i in range(n - 2, -1, -1):
        b[i] = [min(trans(c, q) + unary(q) + b[i + 1][k] for k, q in enumerate(C[i + 1])) for c in C[i]]
    k = min(range(len(C[n - 1])), key=lambda j: f[n - 1][j] + b[n - 1][j])
    path = [0] * n
    for i in range(n - 1, -1, -1):
        path[i] = k
        if i:
            k = bp[i][k]
    out = []
    for i in range(n):
        tot = [f[i][j] + b[i][j] for j in range(len(C[i]))]
        amb = len(tot) > 1 and sorted(tot)[1] - tot[path[i]] < 300 or rows[i].get('weird', False)
        out.append((C[i][path[i]][0], C[i][path[i]][1], bool(amb)))
    return out


def sas_import(text, filename, now):
    """يستورد ملف سجل جلسات مشترك. يعيد ملخصاً {user, rows, added, dup, amb}."""
    user, rows = sas_parse_csv(text, filename)
    S = sess_load()
    with SESS_LOCK:
        known = [(c['s'], c['e']) for c in S['closed'] if c['u'] == user and c.get('src') != 'sas']
        if user in S['open']:
            known.append((S['open'][user]['s'], now))
        res = sas_resolve(rows, known, now)
        have = [(c['s'], c['e']) for c in S['closed'] if c['u'] == user]
        if user in S['open']:
            have.append((S['open'][user]['s'], now + 86400000))
        new, dup, amb = [], 0, 0
        for x, (s, e, a_) in zip(rows, res):
            if e > now + 60000 or e < s:
                continue
            if any(abs(ke - e) <= 120000 or (ks < e - 30000 and ke > s + 30000) for ks, ke in have):
                dup += 1
                continue
            c = {'u': user, 's': s, 'e': e, 'src': 'sas', 'ip': x['ip'], 'mac': x['mac']}
            if x['cause']:
                c['cause'] = x['cause']
            if a_:
                c['amb'] = True
                amb += 1
            have.append((s, e))
            new.append(c)
        _sess_add_closed(S, new)
    out = {'user': user, 'file': os.path.basename(filename), 'rows': len(rows), 'added': len(new), 'dup': dup, 'amb': amb, 'at': now}
    SAS_LAST.append(out)
    del SAS_LAST[:-30]
    return out


def sas_scan_folder(now):
    """يستورد تلقائياً أي ملف session_log_*.csv يوضع في data/inc/session_logs/ (مرة لكل نسخة من الملف)."""
    STORE.adopt_new()
    d = STORE.p(SAS_DIR)
    os.makedirs(d, exist_ok=True)
    mark = os.path.join(d, '.imported.json')
    try:
        done = json.loads(STORE._read(mark) or '{}')
    except ValueError:
        done = {}
    changed = False
    for fn in sorted(os.listdir(d)):
        p = os.path.join(d, fn)
        if not fn.lower().endswith('.csv') or not os.path.isfile(p):
            continue
        mt = int(os.stat(p).st_mtime)
        if done.get(fn) == mt:
            continue
        try:
            with open(p, encoding='utf-8-sig', errors='replace') as f:
                sas_import(f.read(), fn, now)
        except (ValueError, OSError) as e:
            SAS_LAST.append({'file': fn, 'error': str(e), 'at': now})
        done[fn] = mt
        changed = True
    if changed:
        STORE._write(mark, json.dumps(done, ensure_ascii=False))


def sess_refine(cfg, now):
    """يستبدل تقدير نهاية الجلسات المغلقة حديثاً بوقت سطر logged out الحقيقي إن وُجد في لوغ الراوتر."""
    S = sess_load()
    with SESS_LOCK:
        S['pending'] = [p for p in S['pending'] if p['c']['src'] != 'log' and now - p['at'] < 7200000]
        if not S['pending']:
            return
    logs = mt_logouts(cfg, now)                          # طلب شبكة: خارج القفل
    with SESS_LOCK:
        fixes, keep = [], []
        for p in S['pending']:
            c = p['c']
            hit = [t for t in logs.get(c['u'], []) if c['s'] - 1000 <= t <= p['hi']]
            if hit:
                c['e'], c['src'] = max(c['s'], hit[0]), 'log'
                fixes.append({'k': 'fix', 'u': c['u'], 's': c['s'], 'e': c['e'], 'src': 'log', 'et': _ist(c['e'])})
            elif now - p['at'] < 600000:                 # قد لا يظهر السطر فوراً: ننتظر 10 دقائق
                keep.append(p)
        S['pending'] = keep
        if fixes:
            _sess_append(*fixes)
            S['lines'] += len(fixes)


# ---- حركة المرور لكل واجهة (data/inc/traffic.json) والاستهلاك اليومي لكل مشترك (data/inc/usage.json)
TRAF, USE = None, None
TU_LOCK = threading.Lock()
SKIP_TYPES = ('pppoe-in', 'l2tp-in', 'pptp-in', 'sstp-in', 'ovpn-in')


def _jload(name, defaults):
    try:
        d = json.loads(STORE._read(STORE.p(name)) or '{}')
    except ValueError:
        d = {}
    for k, v in defaults.items():
        d.setdefault(k, v)
    return d


def _jsave(name, obj):
    STORE._write(STORE.p(name), json.dumps(obj, ensure_ascii=False, separators=(',', ':')))


def traffic_record(cfg, now):
    global TRAF
    rows = mt_call(cfg, ['/interface/print', '=.proplist=name,type,running,rx-byte,tx-byte'])
    with TU_LOCK:
        if TRAF is None:
            TRAF = _jload('traffic.json', {'series': {}, 'base': {}, 'saved': 0})
            TRAF['last'], TRAF['now'], TRAF['meta'] = {}, {}, {}
        T = TRAF
        for r in rows:
            nm, ty = r.get('name', ''), r.get('type', '')
            if not nm or ty in SKIP_TYPES or 'rx-byte' not in r:
                continue
            try:
                rx, tx = int(r['rx-byte']), int(r.get('tx-byte') or 0)
            except ValueError:
                continue
            T['meta'][nm] = {'type': ty, 'running': r.get('running') == 'true'}
            p = T['last'].get(nm)
            if p and now > p[0] and rx >= p[1] and tx >= p[2]:
                dt = (now - p[0]) / 1000.0
                T['now'][nm] = [int((rx - p[1]) * 8 / dt), int((tx - p[2]) * 8 / dt)]
            T['last'][nm] = [now, rx, tx]
            b = T['base'].get(nm)
            if not b:
                T['base'][nm] = [now, rx, tx]
            elif now - b[0] >= 58000:                       # نقطة كل دقيقة تقريباً (معدل الدقيقة)
                dt = (now - b[0]) / 1000.0
                if rx >= b[1] and tx >= b[2]:
                    sr = T['series'].setdefault(nm, [])
                    sr.append([now, int((rx - b[1]) * 8 / dt), int((tx - b[2]) * 8 / dt)])
                    del sr[:-2880]                          # 48 ساعة
                T['base'][nm] = [now, rx, tx]
        if now - T['saved'] > 300000:
            T['saved'] = now
            _jsave('traffic.json', {'series': T['series'], 'base': T['base'], 'saved': now})


def traffic_view(iface, hours):
    with TU_LOCK:
        T = TRAF
        if T is None:
            return {'ifaces': [], 'iface': '', 'series': []}
        ifs = sorted(({'name': n, 'type': m['type'], 'running': m['running'], 'rx': T['now'].get(n, [0, 0])[0], 'tx': T['now'].get(n, [0, 0])[1]}
                      for n, m in T['meta'].items()), key=lambda x: -(x['rx'] + x['tx']))
        if iface not in T['meta']:
            iface = ifs[0]['name'] if ifs else ''
        lim = int(time.time() * 1000) - hours * 3600000
        sr = [p for p in T['series'].get(iface, []) if p[0] >= lim]
        step = max(1, -(-len(sr) // 240))
        if step > 1:
            sr = [[c[0][0], sum(x[1] for x in c) // len(c), sum(x[2] for x in c) // len(c)]
                  for c in (sr[i:i + step] for i in range(0, len(sr), step))]
        return {'ifaces': ifs, 'iface': iface, 'series': sr}


def usage_record(cfg, now):
    global USE
    rows = mt_call(cfg, ['/queue/simple/print', '=.proplist=name,bytes'])
    known = set(STORE.ids_map().get('map', {}))
    with TU_LOCK:
        if USE is None:
            USE = _jload('usage.json', {'last': {}, 'days': {}, 'saved': 0})
        U = USE
        D = U['days'].setdefault(datetime.fromtimestamp(now / 1000, ISTANBUL).strftime('%Y-%m-%d'), {})
        for r in rows:
            raw = r.get('name', '')
            u = _un(raw)
            if not u or (u not in known and not raw.startswith('<pppoe')):
                continue
            try:
                bu, bd = (int(x or 0) for x in (r.get('bytes', '0/0').split('/') + ['0'])[:2])
            except ValueError:
                continue
            p = U['last'].get(u)
            if p:
                du, dd = (bu - p[0] if bu >= p[0] else bu), (bd - p[1] if bd >= p[1] else bd)   # انخفاض العداد = إعادة اتصال
                if du or dd:
                    e = D.setdefault(u, [0, 0])
                    e[0] += dd
                    e[1] += du
            U['last'][u] = [bu, bd]
        for k in sorted(U['days'])[:-90]:
            del U['days'][k]
        if now - U['saved'] > 300000:
            U['saved'] = now
            _jsave('usage.json', U)


def usage_view(days, user=None):
    with TU_LOCK:
        U = USE if USE is not None else _jload('usage.json', {'last': {}, 'days': {}, 'saved': 0})
        today = datetime.now(ISTANBUL).date()
        ds = [(today - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days)]
        tot, per_day = {}, []
        for d in ds:
            dn = up = 0
            for u, (a, b) in U['days'].get(d, {}).items():
                t = tot.setdefault(u, [0, 0])
                t[0] += a
                t[1] += b
                dn += a
                up += b
            per_day.append([d, dn, up])
        top = sorted(([u, v[0], v[1]] for u, v in tot.items()), key=lambda x: -(x[1] + x[2]))[:15]
        known = set(STORE.ids_map().get('map', {}))
        zero = sorted(u for u in known if u not in tot or sum(tot[u]) == 0)
        out = {'since': min(U['days']) if U['days'] else '', 'top': top, 'daily': per_day[::-1],
               'zero': zero[:60], 'zero_n': len(zero), 'users_n': len(known)}
        if user:
            out['user'] = [[d, *U['days'].get(d, {}).get(user, [0, 0])] for d in ds][::-1]
        return out


MT_CACHE = {'t': 0, 'v': None}


def mt_poller():
    n = 0
    while True:
        time.sleep(SESS_POLL)
        n += 1
        try:
            mt = STORE.get_config().get('mikrotik', {})
            if mt.get('host') and mt.get('user'):
                rd_presence()                                   # كل SESS_POLL ثوانٍ: يسجّل الدخول/الخروج في sessions.jsonl
                now = int(time.time() * 1000)
                if n % 4 == 0:                                  # حركة المرور والاستهلاك كل ~20 ثانية كما كانت
                    for fn in (traffic_record, usage_record):
                        try:
                            fn(mt, now)
                        except Exception:  # noqa
                            pass
                if n % 12 == 1:                                 # كل ~دقيقة: استيراد ملفات سجل جلسات SAS الموضوعة في data/inc/session_logs
                    try:
                        sas_scan_folder(now)
                    except Exception:  # noqa
                        pass
                if now >= BF['next']:                           # كل 30 دقيقة: ما يحتفظ به لوغ الراوتر من جلسات انتهت والبرنامج متوقف
                    BF['next'] = now + 60000
                    try:
                        sess_backfill(mt, now)
                        BF['next'] = now + 1800000
                    except Exception:  # noqa
                        pass
                if n % 6 == 0:                                  # كل ~30 ثانية: تصحيح نهايات الجلسات من لوغ الراوتر
                    try:
                        sess_refine(mt, now)
                    except Exception:  # noqa
                        pass
        except Exception:  # noqa
            pass


def rd_presence(target_users=None):
    d = STORE.ids_map()
    last_off = {}                                                # آخر خروج: من data/inc/sessions.jsonl فقط (لا يُقرأ «اخر ظهور» من CSV)
    mt = STORE.get_config().get('mikrotik', {})
    warn = None
    if mt.get('host') and mt.get('user'):                      # مباشر من الميكروتك (الأدق)
        try:
            now = int(time.time() * 1000)
            if MT_CACHE['v'] and now - MT_CACHE['t'] < 4000:
                v = dict(MT_CACHE['v'])
                v['lastOff'] = apply_router_off({}, v['ips'])
                return v
            rows = mt_active(mt)
            ips, since, macs = {}, {}, {}
            for r in rows:
                u = (r.get('name') or '').strip().lower()
                if not u:
                    continue
                ips[u] = r.get('address', '')
                macs[u] = (r.get('caller-id') or '').upper()
                up = parse_uptime(r.get('uptime'))
                if up:
                    since[u] = now - up * 1000
            hist_record(ips, macs, now)
            sess_record(rows, now)
            since.update(sess_since(ips))
            apply_router_off(last_off, ips)
            res = {'users': sorted(ips), 'ips': ips, 'since': since, 'lastOff': last_off, 'macs': macs, 'mode': 'mikrotik', 'at': now}
            MT_CACHE.update(t=now, v=res)
            return res
        except Exception as e:  # noqa
            warn = str(e)
    if not d.get('file'):
        raise ValueError(warn or 'لا يوجد ملف users_export*.csv ولا اتصال بالميكروتك — أدخل بيانات الميكروتك في ⚙️ أو اضغط 🔄 «تحديث من النظام».')
    if d.get('error') or d.get('ip_col') is None:
        raise ValueError(d.get('error') or 'لم أجد عمود «اخر عنوان ايبي» في ' + d['file'])
    ips = {u: ip for u, ip in d['ip'].items() if ip}
    apply_router_off(last_off, ips)
    return {'users': sorted(ips), 'ips': ips, 'since': {}, 'lastOff': last_off, 'mode': 'export',
            'file': d['file'], 'at': int(d['mtime'] * 1000), 'warn': warn}






















# ---------------------------------------------------------------- المعفيون من الدفع (data/inc/free.json)
def free_get():
    with STORE.lock:
        try:
            with open(STORE.p('free.json'), 'r', encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}


def free_set(body):
    u = str((body or {}).get('u', '')).strip().lower()
    if not u or len(u) > 64:
        raise ValueError('اسم مستخدم غير صالح')
    with STORE.lock:
        d = free_get()
        if body.get('on', True):
            old = d.get(u) or {}
            d[u] = {'note': str(body.get('note', old.get('note', '')))[:120], 'at': old.get('at') or datetime.now(ISTANBUL).strftime('%Y-%m-%d')}
        else:
            d.pop(u, None)
        tmp = STORE.p('free.json') + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, STORE.p('free.json'))
        return d


# ---------------------------------------------------------------- الشبكة (بديل CapacitorHttp)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def page_html():
    with open(INDEX, encoding='utf-8') as f:
        s = f.read()
    m = re.search(r'<head[^>]*>', s, re.I)
    return (s[:m.end()] + SHIM + s[m.end():] if m else SHIM + s).encode('utf-8')


def do_upstream(o):
    url = o.get('url', '')
    if not re.match(r'^https?://', url, re.I):
        raise ValueError('رابط غير صالح')
    body = o.get('data')
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
    if isinstance(body, str):
        body = body.encode('utf-8')
    headers = {k: str(v) for k, v in (o.get('headers') or {}).items()
               if k.lower() not in ('host', 'content-length', 'connection')}
    headers.setdefault('User-Agent', 'Mozilla/5.0')
    method = (o.get('method') or 'GET').upper()
    req = urllib.request.Request(url, data=body if method != 'GET' else None, headers=headers, method=method)
    try:
        r = OPENER.open(req, timeout=30)
    except urllib.error.HTTPError as e:
        r = e
    raw = r.read()
    cs = r.headers.get_content_charset() or 'utf-8'
    try:
        text = raw.decode(cs, errors='replace')
    except LookupError:
        text = raw.decode('utf-8', errors='replace')
    hdrs = {}
    for k in set(x.lower() for x in r.headers.keys()):
        hdrs[k] = ', '.join(r.headers.get_all(k) or [])
    return {'status': getattr(r, 'status', None) or getattr(r, 'code', 0), 'headers': hdrs, 'data': text, 'url': url}


def open_folder(path):
    try:
        if sys.platform.startswith('win'):
            os.startfile(path)  # noqa
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', path])
        else:
            subprocess.Popen(['xdg-open', path])
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def _local_only(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        origin = self.headers.get('Origin')
        if host not in ('127.0.0.1', 'localhost'):
            return False
        return not origin or bool(re.match(r'^https?://(127\.0\.0\.1|localhost)(:\d+)?$', origin))

    def _body(self):
        return self.rfile.read(int(self.headers.get('Content-Length') or 0))

    def _q(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return q.get('store', ['files'])[0], q.get('key', [''])[0]

    def do_GET(self):
        if not self._local_only():
            return self._send(403, b'{}')
        path = self.path.split('?')[0]
        if path in ('/', '/index.html'):
            try:
                return self._send(200, page_html(), 'text/html; charset=utf-8')
            except OSError:
                return self._send(500, 'index.html غير موجود بجانب app.py'.encode('utf-8'), 'text/plain; charset=utf-8')
        if path == '/__free':
            return self._json(free_get())
        if path == '/__db/ls':
            return self._json({'empty': not STORE.initialized, 'items': STORE.ls})
        if path == '/__db/file':
            v = STORE.file_get(*self._q())
            return self._json(v) if v is not None else self._send(404, b'null')
        if path == '/__db/ids':
            return self._json(STORE.ids_map())
        if path == '/__addr':
            return self._json(addr_get())
        if path == '/__db/backups':
            return self._json(STORE.list_backups())
        if path == '/__cfg':
            return self._json(STORE.get_config())
        if path in ('/__mt/traffic', '/__mt/usage'):
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if path == '/__mt/traffic':
                    return self._json(traffic_view((q.get('iface') or [''])[0], max(1, min(48, int((q.get('hours') or ['6'])[0])))))
                return self._json(usage_view(max(1, min(90, int((q.get('days') or ['7'])[0]))), (q.get('user') or [''])[0].strip().lower() or None))
            except Exception as e:  # noqa
                return self._json({'error': str(e)}, 400)
        if path == '/__sas/lastseen':
            return self._json(dict(LS_JOB, seen=len(sess_load()['seen'])))
        if path == '/__mt/sessions':
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                return self._json(sess_view((q.get('user') or [''])[0].strip().lower() or None, max(1, min(2000, int((q.get('limit') or ['200'])[0])))))
            except Exception as e:  # noqa
                return self._json({'error': str(e)}, 400)
        if path == '/__mt/flaps':           # أكثر المشتركين فصلاً ووصلاً خلال N يوم
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                return self._json(flap_stats((q.get('days') or ['7'])[0]))
            except Exception as e:  # noqa
                return self._json({'error': str(e)}, 400)
        if path in ('/__mt/hist', '/__mt/queues', '/__mt/log'):
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                mt = STORE.get_config().get('mikrotik', {})
                if path == '/__mt/hist':
                    return self._json(hist_view((q.get('user') or [''])[0].strip().lower() or None, bool(q.get('flap'))))
                if not (mt.get('host') and mt.get('user')):
                    raise ValueError('أدخل بيانات الميكروتك في ⚙️ الإعدادات')
                return self._json({'items': mt_queues(mt) if path == '/__mt/queues' else mt_log(mt)})
            except Exception as e:  # noqa
                return self._json({'error': str(e)}, 400)
        if path == '/__mt/test':
            try:
                mt = STORE.get_config().get('mikrotik', {})
                rows = mt_active(mt)
                txt = '✅ الميكروتك يعمل — المتصلون الآن: %d\n' % len(rows) + '\n'.join('  %s | %s | %s' % (r.get('name'), r.get('address', '—'), r.get('uptime', '—')) for r in rows[:5])
            except Exception as e:  # noqa
                txt = '❌ ' + str(e)
            return self._send(200, txt.encode('utf-8'), 'text/plain; charset=utf-8')
        if path == '/__sas/status':
            return self._json(JOB)
        if path == '/__db/export':
            data = STORE.export_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Disposition', 'attachment; filename="subscribers-data-%s.zip"' % datetime.now().strftime('%Y-%m-%d'))
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if path == '/favicon.ico':
            return self._send(204, b'')
        self._send(404, b'{}')

    def do_PUT(self):
        if not self._local_only() or self.path.split('?')[0] != '/__db/file':
            return self._send(403, b'{}')
        try:
            STORE.file_put(*self._q(), json.loads(self._body().decode('utf-8')))
            self._json({'ok': True})
        except Exception as e:  # noqa
            self._json({'error': str(e)}, 500)

    def do_POST(self):
        if not self._local_only():
            return self._send(403, b'{}')
        path = self.path.split('?')[0]
        try:
            if path == '/__http':
                return self._json(do_upstream(json.loads(self._body().decode('utf-8'))))
            if path == '/__db/ls':
                STORE.ls_apply(json.loads(self._body().decode('utf-8')))
                return self._json({'ok': True})
            if path == '/__addr':
                try:
                    return self._json(addr_set(json.loads(self._body().decode('utf-8'))))
                except ValueError as e:
                    return self._json({'error': str(e)}, 400)
            if path == '/__free':
                try:
                    return self._json(free_set(json.loads(self._body().decode('utf-8'))))
                except ValueError as e:
                    return self._json({'error': str(e)}, 400)
            if path == '/__cfg':
                return self._json(STORE.set_config(json.loads(self._body().decode('utf-8'))))
            if path == '/__sas/refresh':
                return self._json({'ok': True, 'started': start_job()})
            if path == '/__sas/lastseen/refresh':   # جلب «اخر ظهور» الآن (يثبّت playwright إن لزم)
                return self._json({'ok': True, 'started': start_lastseen(True)})
            if path == '/__sas/sessions':        # رفع ملف «سجل جلسات المشترك» من SAS مباشرة: ?name=session_log_n306_2026-12-15.csv
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                try:
                    return self._json(sas_import(self._body().decode('utf-8-sig', 'replace'), (q.get('name') or [''])[0], int(time.time() * 1000)))
                except ValueError as e:
                    return self._json({'error': str(e)}, 400)
            if path == '/__sas/import':          # استيراد يدوي لملف Excel/CSV نزّلته من اللوحة
                n = process_export(self._body())
                return self._json({'ok': True, 'count': n})
            if path == '/__radius/import':
                payload = json.loads(self._body().decode('utf-8'))
                head = [str(x).strip() for x in (payload.get('headers') or [])]
                rows = [[str(x).strip() for x in row] for row in (payload.get('rows') or [])]
                if not head or not rows:
                    raise ValueError('لم أجد جدول مشتركين صالحاً في صفحة YASAR-RADIUS')
                if len(head) > 100 or len(rows) > 50000:
                    raise ValueError('حجم جدول المشتركين أكبر من الحد المسموح')
                n = process_export(rows_to_csv_text(head, rows).encode('utf-8-sig'))
                return self._json({'ok': True, 'count': n})
            if path in ('/__rd/online', '/__mt/online'):
                raw = self._body()
                try:
                    users = [str(u).strip().lower() for u in (json.loads(raw.decode('utf-8')) or {}).get('users', []) if u] if raw else []
                except (ValueError, AttributeError):
                    users = []
                return self._json(rd_presence(users))
            if path == '/__db/backup':
                name = STORE.backup(force=True)
                return self._json({'ok': bool(name), 'name': name, 'backups': STORE.list_backups(), 'keep': BACKUP_KEEP})
            if path == '/__db/import':
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get('name'):
                    fn = os.path.basename(q['name'][0])
                    if not re.match(r'^backup-[0-9_-]+\.zip$', fn):
                        raise ValueError('اسم نسخة غير صالح')
                    with open(STORE.p('backups', fn), 'rb') as f:
                        raw = f.read()
                else:
                    raw = self._body()
                files = STORE.restore(raw)
                return self._json({'ok': True, 'files': files})
            if path == '/__db/open':
                open_folder(STORE.root)
                return self._json({'ok': True})
        except ValueError as e:
            return self._json({'error': str(e)}, 400)
        except Exception as e:  # noqa
            msg = getattr(e, 'reason', None) or e
            return self._json({'error': 'تعذّر الاتصال بالخادم: %s' % msg}, 502)
        self._send(403, b'{}')


def main():
    global STORE
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--data', default=os.path.join(HERE, 'data'))
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args()
    url = 'http://127.0.0.1:%d/' % a.port
    STORE = Store(a.data)
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    except OSError:
        print('البرنامج يعمل مسبقاً على', url, '— سأفتح المتصفح فقط.')
        if not a.no_browser:
            webbrowser.open(url)
        return
    print('✅ يعمل على', url)
    print('📁 مجلد البيانات:', STORE.root, '  (كل الملفات داخل data/inc)')
    print('أغلق هذه النافذة (أو Ctrl+C) لإيقاف البرنامج.')

    def daily():
        while True:
            time.sleep(6 * 3600)
            try:
                STORE.backup()
            except Exception:
                pass
    threading.Thread(target=daily, daemon=True).start()
    threading.Thread(target=mt_poller, daemon=True).start()
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()


def start_server(data_dir):
    """Start the local HTTP backend for the Android WebView on a free loopback port."""
    global STORE, PORT
    STORE = Store(data_dir)

    class AndroidHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    # Android may keep a previous local server socket alive briefly. Try a small
    # range of loopback ports rather than failing on the first occupied port.
    srv = None
    first_port = PORT
    last_error = None
    for candidate in range(first_port, first_port + 30):
        try:
            srv = AndroidHTTPServer(('127.0.0.1', candidate), Handler)
            PORT = candidate
            break
        except OSError as exc:
            last_error = exc
            if getattr(exc, 'errno', None) not in (98, 48, 10048):
                raise
    if srv is None:
        raise RuntimeError(
            'تعذر إيجاد منفذ محلي متاح ضمن %s-%s: %s'
            % (first_port, first_port + 29, last_error)
        )

    http_thread = threading.Thread(
        target=srv.serve_forever, daemon=True, name='project-lite-http'
    )
    http_thread.start()

    deadline = time.time() + 5
    last_error = None
    while time.time() < deadline:
        try:
            import socket
            with socket.create_connection(('127.0.0.1', PORT), timeout=0.5):
                break
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    else:
        srv.server_close()
        raise RuntimeError(
            'تعذر تشغيل خادم HTTP المحلي على المنفذ %s: %s' % (PORT, last_error)
        )

    def daily_android():
        while True:
            time.sleep(6 * 3600)
            try:
                STORE.backup()
            except Exception:
                pass

    threading.Thread(target=daily_android, daemon=True, name='project-lite-backup').start()
    threading.Thread(target=mt_poller, daemon=True, name='project-lite-mikrotik').start()
    return PORT
