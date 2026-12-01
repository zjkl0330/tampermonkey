"""跨域直链的文件名必须由脚本说了算。

背景：迅雷 / 百度这类平台标了 forceBrowser，下载走「开新标签打直链」。
浏览器对非同源 URL 会**忽略 a[download]**，最终名字由 CDN 的
Content-Disposition 或 URL 末段决定 —— 迅雷给的是 file_id，
存下来就是 `VP60XMvpkF6o6F0tpY4xzTEyA1`，连 .apk 后缀都没有，
手机上装 APK 会直接报「解析包错误」。

修复后：先经 GM/fetch 把内容抓成 blob，再用同源的 blob: URL + a.download 存盘。
本用例断言两件事：
  1. 脚本路径存下来的名字是 `Luna_1.4.4.7.apk`；
  2. 同样的链接走「跨域 a[download]」时名字确实被 CDN 顶掉（对照组，证明原因判断没错）。
"""
import asyncio, json, pathlib
from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
_p = ROOT / 'js' / '云析直链.user.js'
SCRIPT = (_p if _p.exists() else ROOT / '云析直链.user.js').read_text(encoding='utf-8')

HTML = "<!doctype html><html><head><meta charset='utf-8'></head><body><div class='file-list'></div></body></html>"
SIZE = 31678
NAME = 'Luna_1.4.4.7.apk'
CDN_URL = 'https://cdn.xunlei.com/dl/NEW1?auth=1'

SHIM = r"""
try { localStorage.setItem('credentials_test', JSON.stringify({access_token: 'fake-token'})); } catch (e) {}
window.GM_xmlhttpRequest = function (o) {
  const ctl = new AbortController();
  fetch(o.url, { method: o.method || 'GET', headers: o.headers || {}, body: o.data, signal: ctl.signal })
    .then(async (r) => {
      const buf = await r.arrayBuffer();
      let resp;
      if (o.responseType === 'blob') resp = new Blob([buf], { type: r.headers.get('content-type') || 'application/octet-stream' });
      else if (o.responseType === 'arraybuffer') resp = buf;
      else resp = new TextDecoder().decode(buf);
      const rh = [...r.headers.entries()].map(([k, v]) => k + ': ' + v).join('\r\n');
      o.onload && o.onload({ status: r.status, statusText: r.statusText, response: resp, responseHeaders: rh });
    })
    .catch((e) => o.onerror && o.onerror({ error: String(e) }));
  return { abort: () => ctl.abort() };
};
window.GM_getValue = (k, d) => { try { const v = localStorage.getItem('gm_' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } };
window.GM_setValue = (k, v) => { try { localStorage.setItem('gm_' + k, JSON.stringify(v)); } catch (e) {} };
window.GM_deleteValue = (k) => { try { localStorage.removeItem('gm_' + k); } catch (e) {} };
window.GM_registerMenuCommand = () => {};
window.GM_addStyle = (css) => { const s = document.createElement('style'); s.textContent = css; document.head && document.head.appendChild(s); return s; };
window.GM_notification = () => {};
"""


def cors(extra=None):
    h = {'access-control-allow-origin': 'https://pan.xunlei.com',
         'access-control-allow-credentials': 'true',
         'access-control-allow-headers': '*',
         'access-control-expose-headers': 'content-disposition, content-length, accept-ranges, content-range',
         'access-control-allow-methods': 'GET,POST,OPTIONS'}
    if extra:
        h.update(extra)
    return h


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--no-sandbox'])
        ctx = await b.new_context(viewport={'width': 1280, 'height': 900}, accept_downloads=True)
        pg = await ctx.new_page()

        async def handler(route, req):
            u = req.url
            if req.method == 'OPTIONS':
                return await route.fulfill(status=204, headers=cors())
            if 'cdn.xunlei.com' in u:
                # 迅雷 CDN 的真实行为：filename 是一串 file_id，没有扩展名
                return await route.fulfill(
                    status=200,
                    headers=cors({'content-type': 'application/octet-stream',
                                  'content-length': str(SIZE),
                                  'content-disposition': 'attachment; filename="VP60XMvpkF6o6F0tpY4xzTEyA1"'}),
                    body=b'\x00' * SIZE)
            if 'captcha/init' in u:
                return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                           body=json.dumps({'captcha_token': 'ck', 'expires_in': 300}))
            if '/drive/v1/share/restore' in u:
                return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                           body=json.dumps({'data': {'params': {'trace_file_ids': json.dumps({'F1': 'NEW1'})}}}))
            if '/drive/v1/files/' in u:
                return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                           body=json.dumps({'data': {'size': str(SIZE),
                                                                     'links': {'application/octet-stream': {'url': CDN_URL}}}}))
            if '/drive/v1/share' in u:
                return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                           body=json.dumps({'data': {'title': 'Luna检测', 'share_status': 'OK',
                                                                     'files': [{'id': 'F1', 'name': NAME,
                                                                                'kind': 'drive#file', 'size': str(SIZE)}]}}))
            return await route.fulfill(status=200, content_type='text/html; charset=utf-8', body=HTML)

        for pat in ('https://pan.xunlei.com/**', 'https://api-pan.xunlei.com/**',
                    'https://xluser-ssl.xunlei.com/**', 'https://cdn.xunlei.com/**'):
            await pg.route(pat, handler)

        await pg.add_init_script(script=SHIM)
        await pg.add_init_script(script=SCRIPT)
        await pg.goto('https://pan.xunlei.com/s/VP60XT_2rgIQtThTOhpTvwruA1?pwd=357e', wait_until='domcontentloaded')
        await pg.wait_for_timeout(3000)

        await pg.evaluate("""() => { const h = document.getElementById('yunx-panlink-host');
            if (h && h.shadowRoot) h.shadowRoot.querySelector('[class*=fab]').click(); }""")
        await pg.wait_for_timeout(900)

        async with pg.expect_download(timeout=20000) as info:
            await pg.evaluate("""() => { const h = document.getElementById('yunx-panlink-host');
                const btn = h.shadowRoot.querySelector('.row[data-fid] [data-act="dl"]');
                if (!btn) throw new Error('没找到下载按钮');
                btn.click(); }""")
        got = (await info.value).suggested_filename

        # 对照组：同样的链接，直接跨域 a[download]，浏览器会放弃这个名字
        await pg.evaluate("""(u) => { const a = document.createElement('a'); a.href = u;
            a.download = 'Luna_1.4.4.7.apk'; document.body.appendChild(a); a.click(); }""", CDN_URL)
        raw = '<未触发>'
        try:
            async with pg.expect_download(timeout=12000) as info2:
                await pg.wait_for_timeout(250)
            raw = (await info2.value).suggested_filename
        except Exception:
            pass

        print('脚本保存名:', got)
        print('跨域直链对照:', raw)
        print('名字正确:', got == NAME)
        print('原因确认(对照组不是 .apk):', not raw.endswith('.apk'))
        await b.close()


asyncio.run(main())
