"""迅雷分享取链：不要无脑转存。

真实反馈：在分享页点下载，弹「迅雷转存未返回文件（可能空间不足）」。
两个毛病：
  1. 转存前不查云盘，同一批文件每次都转一份，第二次就被服务端拒（trace 为空）；
  2. 接口明明回了 error/error_description，脚本却糊成一句「可能空间不足」。

本用例验两条：
  A. 根目录已有同名同大小文件 → 不发 restore，直接取链（省空间、不撞重复转存）
  B. 根目录没有、restore 返回 space_quota_exceeded → 原样透出「云盘空间不足」
"""
import asyncio, json, pathlib
from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
_p = ROOT / 'js' / '云析直链.user.js'
SCRIPT = (_p if _p.exists() else ROOT / '云析直链.user.js').read_text(encoding='utf-8')

HTML = "<!doctype html><html><head><meta charset='utf-8'></head><body><div class='file-list'></div></body></html>"
SIZE = 32344463
NAME = 'Luna_1.4.4.7.apk'
CDN_URL = 'https://cdn.xunlei.com/dl/OLD1?auth=1'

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
      o.onload && o.onload({ status: r.status, response: resp, responseHeaders: '' });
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


async def run_case(p, root_files, restore_body, tag):
    b = await p.chromium.launch(args=['--no-sandbox'])
    ctx = await b.new_context(viewport={'width': 1280, 'height': 900}, accept_downloads=True)
    pg = await ctx.new_page()
    calls = []

    async def handler(route, req):
        u = req.url
        calls.append((req.method, u.split('?')[0]))
        if req.method == 'OPTIONS':
            return await route.fulfill(status=204, headers=cors())
        if 'cdn.xunlei.com' in u:
            return await route.fulfill(status=200, headers=cors({'content-type': 'application/octet-stream',
                                                                 'content-length': '1024'}), body=b'\x00' * 1024)
        if 'captcha/init' in u:
            return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                       body=json.dumps({'captcha_token': 'ck', 'expires_in': 300}))
        if '/drive/v1/share/restore' in u:
            return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                       body=json.dumps(restore_body))
        if '/drive/v1/files/' in u:  # 取链（带 id）
            return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                       body=json.dumps({'data': {'size': str(SIZE),
                                                                 'links': {'application/octet-stream': {'url': CDN_URL}}}}))
        if '/drive/v1/files' in u:   # 列目录（根目录）
            return await route.fulfill(status=200, headers=cors({'content-type': 'application/json'}),
                                       body=json.dumps({'data': {'files': root_files, 'next_page_token': ''}}))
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
    await pg.wait_for_timeout(2800)
    await pg.evaluate("""() => { const h = document.getElementById('yunx-panlink-host');
        if (h && h.shadowRoot) h.shadowRoot.querySelector('[class*=fab]').click(); }""")
    await pg.wait_for_timeout(800)

    got = []
    pg.on('download', lambda d: got.append(d.suggested_filename))
    await pg.evaluate("""() => { const h = document.getElementById('yunx-panlink-host');
        h.shadowRoot.querySelector('.row[data-fid] [data-act="dl"]').click(); }""")
    await pg.wait_for_timeout(1600)
    fname = got[0] if got else None
    err = await pg.evaluate("""() => { const h = document.getElementById('yunx-panlink-host');
        const t = h && h.shadowRoot && h.shadowRoot.getElementById('yx-toasts');
        return t ? t.textContent : ''; }""")

    restores = [c for c in calls if 'share/restore' in c[1]]
    list_calls = [c for c in calls if c[1].endswith('/drive/v1/files')]
    print(f'[{tag}] 保存名: {fname} | 转存次数: {len(restores)} | 根目录查询: {len(list_calls)}')
    if err:
        print(f'[{tag}] 面板提示: {err}')
    await b.close()
    return fname, err, len(restores)


async def main():
    async with async_playwright() as p:
        # A：根目录已有同名文件，应当直接复用，一次 restore 都不发
        root_a = [{'id': 'OLD1', 'name': NAME, 'kind': 'drive#file', 'size': str(SIZE)}]
        f, e, n = await run_case(p, root_a, {'data': {}}, 'A 根目录已有')
        print('A 复用成功:', f == NAME)
        print('A 未重复转存:', n == 0)

        # B：根目录空，restore 报空间不足，应当原样透出
        f2, e2, n2 = await run_case(p, [], {'error': 'space_quota_exceeded',
                                            'error_description': '云盘空间不足'}, 'B 空间不足')
        print('B 透出真实原因:', '云盘空间不足' in e2)
        print('B 没有误报成「未返回文件」:', '未返回文件' not in e2)


asyncio.run(main())
