#!/usr/bin/env python3
"""立象原型 (ProtoLoft) - 内嵌 PDF 抽屉与 iframe sandbox 边界回归测试
验证范围:
1. 工作台 index.php 主预览容器 #myFrame 默认不含 sandbox 属性
2. 分享页 share.php 托管原型 #shareFrame 不含 sandbox 属性；外部链接项目 #shareFrame 保留 sandbox 属性
3. 含空格与中文文件名的 PDF 原件经 asset.php 返回 200、正确 MIME 与同源嵌帧头，工作台及分享访客均完整可读
4. 前端 assets/js/app.js 中 syncPreviewFrameSandbox 逻辑与时序（在修改 src 之前同步 sandbox）
"""
import argparse
import io
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import zipfile

from guest_permissions_regression import sandbox_server, TestClient, PASS_WORD

ROOT = Path(__file__).resolve().parents[2]
PDF_FILENAME = 'GB50174-2017 数据中心设计规范.pdf'
PDF_BYTES = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n'


def make_proto_with_pdf_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('index.html', '<!DOCTYPE html><html><head><meta charset="utf-8"><title>标准文档</title></head><body><h1>标准文档</h1></body></html>')
        zf.writestr(PDF_FILENAME, PDF_BYTES)
    return buf.getvalue()


def assert_js_sandbox_logic():
    js_path = ROOT / 'assets' / 'js' / 'app.js'
    node_script = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const src = fs.readFileSync(process.argv[1], 'utf8');
const fnMatch = src.match(/var EXTERNAL_LINK_IFRAME_SANDBOX = [\\s\\S]*?window\\.syncPreviewFrameSandbox = syncPreviewFrameSandbox;/);
assert(fnMatch, '未找到 syncPreviewFrameSandbox 定义');

const context = { window: {} };
vm.createContext(context);
vm.runInContext(fnMatch[0], context);
assert.strictEqual(typeof context.window.syncPreviewFrameSandbox, 'function');

function createMockFrame() {
    const attrs = { sandbox: 'initial' };
    return {
        setAttribute(k, v) { attrs[k] = String(v); },
        removeAttribute(k) { delete attrs[k]; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k); },
        getAttribute(k) { return attrs[k]; },
    };
}

const frame = createMockFrame();
context.window.syncPreviewFrameSandbox(frame, false);
assert.strictEqual(frame.hasAttribute('sandbox'), false, '托管原型必须移除 sandbox 属性');

context.window.syncPreviewFrameSandbox(frame, true);
assert.strictEqual(frame.hasAttribute('sandbox'), true, '外部链接必须保留 sandbox 属性');
assert(frame.getAttribute('sandbox').includes('allow-scripts'), '外部链接 sandbox 应保留既有权限标志');

context.window.syncPreviewFrameSandbox(frame, false);
assert.strictEqual(frame.hasAttribute('sandbox'), false, '从外部链接切回托管原型必须移除 sandbox 属性');

// 验证关键调用点均在设置 src 之前同步 sandbox 属性
assert(/syncPreviewFrameSandbox\(document\.getElementById\('myFrame'\),\s*false\);[\s\S]{0,60}\$\('#myFrame'\)\.hide\(\)\.attr\('src',\s*'about:blank'\);/.test(src), 'selectItem 外链 _blank 分支应先同步移除 sandbox 再清空 src');
assert(/syncPreviewFrameSandbox\(document\.getElementById\('myFrame'\),\s*type === 'link'\);[\s\S]{0,80}\$\('#myFrame'\)\.show\(\);\s*\$\('#myFrame'\)\.attr\('src',\s*href\);/.test(src), 'selectItem 加载分支应先同步 sandbox 再设置 src');
assert(/else\s*\{[\s\S]{0,180}syncPreviewFrameSandbox\(document\.getElementById\('myFrame'\),\s*false\);[\s\S]{0,60}\$\('#myFrame'\)\.hide\(\)\.attr\('src',\s*'about:blank'\);/.test(src), 'selectItem 空版本分支应先同步移除 sandbox 再清空 src');
assert(/function onTopVersionChange[\s\S]*syncPreviewFrameSandbox\(document\.getElementById\('myFrame'\),\s*false\);[\s\S]{0,60}\$\('#myFrame'\)\.attr\('src',\s*href\);/.test(src), 'onTopVersionChange 分支应先同步移除 sandbox 再设置 src');
assert(/function openAnnotationLink[\s\S]*syncPreviewFrameSandbox\(previewFrame,\s*false\);[\s\S]{0,60}if\s*\(previewFrame\)\s*previewFrame\.src\s*=\s*target\.page_url;/.test(src), 'openAnnotationLink 分支应先同步移除 sandbox 再设置 src');
"""
    res = subprocess.run(['node', '-e', node_script, str(js_path)], capture_output=True, text=True)
    assert res.returncode == 0, f"Node 前端逻辑校验失败:\n{res.stderr}\n{res.stdout}"
    print("  ✓ assets/js/app.js 中 syncPreviewFrameSandbox 逻辑与调用时序验证通过")


def run_tests(php_bin):
    print("▶ 1. 校验前端 JS syncPreviewFrameSandbox 逻辑与调用时序...")
    assert_js_sandbox_logic()

    with sandbox_server(php_bin) as (base, _temp):
        print("▶ 2. 登录管理员并创建托管原型（含中文 PDF）与外部链接项目...")
        admin = TestClient(base).login('admin@test.com', PASS_WORD)

        cat_res = admin.api('category_save', {'name': '国标测试目录'})
        assert cat_res.get('success'), cat_res
        cat_id = int(cat_res['data']['id'] if isinstance(cat_res['data'], dict) else cat_res['data'])

        proto_res = admin.api('item_save', {'category_id': cat_id, 'name': '国标标准库', 'type': 'project'})
        assert proto_res.get('success'), proto_res
        proto_id = int(proto_res['data']['id'] if isinstance(proto_res['data'], dict) else proto_res['data'])

        up_id = 'up_pdf_sandbox_1'
        up_res = admin.api(
            'upload_chunk',
            {'upload_id': up_id, 'file_type': 'zip', 'chunk_index': 0, 'chunk_total': 1},
            files={'chunk_data': ('std.zip', make_proto_with_pdf_zip())},
        )
        assert up_res.get('success'), up_res

        pub_res = admin.api('version_publish', {
            'item_id': proto_id,
            'version_name': 'V1.0',
            'zip_upload_id': up_id,
            'changelog': '含 PDF 原件',
            'notify_item': '0',
            'notify_global': '0',
        })
        assert pub_res.get('success'), pub_res
        ver_id = int(pub_res['data']['id'])

        link_res = admin.api('item_save', {
            'category_id': cat_id,
            'name': '外部文档链接',
            'type': 'link',
            'link_url': 'https://example.com/',
            'link_target': 'myFrame',
        })
        assert link_res.get('success'), link_res
        link_id = int(link_res['data']['id'] if isinstance(link_res['data'], dict) else link_res['data'])

        print("▶ 3. 验证工作台 index.php #myFrame 不含 sandbox 属性...")
        st_idx, idx_bytes, _ = admin.request('/index.php')
        assert st_idx == 200, f"工作台状态码异常: {st_idx}"
        idx_html = idx_bytes.decode('utf-8')
        m_myframe = re.search(r'<iframe[^>]*id="myFrame"[^>]*>', idx_html)
        assert m_myframe, "未找到工作台 #myFrame 标签"
        assert 'sandbox=' not in m_myframe.group(0), f"工作台 #myFrame 不应初始携带 sandbox 属性: {m_myframe.group(0)}"
        print("  ✓ index.php #myFrame 无 sandbox 属性")

        print("▶ 4. 验证分享页 share.php 按项目类型区分 sandbox 属性...")
        proto_share = admin.api('item_get_share', {'id': proto_id})
        assert proto_share.get('success'), proto_share
        proto_code = proto_share['data']['share_code']

        link_share = admin.api('item_get_share', {'id': link_id})
        assert link_share.get('success'), link_share
        link_code = link_share['data']['share_code']

        guest = TestClient(base)
        st_p, share_proto_bytes, _ = guest.request(f'/share.php?s={proto_code}')
        assert st_p == 200, f"访问原型分享页失败: {st_p}"
        share_proto_html = share_proto_bytes.decode('utf-8')
        m_share_proto = re.search(r'<iframe[^>]*id="shareFrame"[^>]*>', share_proto_html)
        assert m_share_proto, "原型分享页未找到 #shareFrame"
        assert 'sandbox=' not in m_share_proto.group(0), f"托管原型分享页 #shareFrame 不应带 sandbox: {m_share_proto.group(0)}"
        print("  ✓ 托管原型分享页 #shareFrame 无 sandbox 属性")

        guest_link = TestClient(base)
        st_l, share_link_bytes, _ = guest_link.request(f'/share.php?s={link_code}')
        assert st_l == 200, f"访问外链分享页失败: {st_l}"
        share_link_html = share_link_bytes.decode('utf-8')
        m_share_link = re.search(r'<iframe[^>]*id="shareFrame"[^>]*>', share_link_html)
        assert m_share_link, "外链分享页未找到 #shareFrame"
        assert 'sandbox=' in m_share_link.group(0), f"外部链接分享页 #shareFrame 应保留 sandbox: {m_share_link.group(0)}"
        print("  ✓ 外部链接分享页 #shareFrame 保留 sandbox 属性")

        print("▶ 5. 验证中文文件名 PDF 经 asset.php 完整可读且允许同源嵌帧...")
        encoded_pdf = urllib.parse.quote(PDF_FILENAME)
        pdf_url = f'/asset.php/v{ver_id}/{encoded_pdf}'

        for role_label, client in [('已登录工作台成员', admin), ('未登录分享访客', guest)]:
            st_pdf, pdf_body, pdf_headers = client.request(pdf_url)
            assert st_pdf == 200, f"{role_label} 获取 PDF 失败，状态码: {st_pdf}"
            assert pdf_body == PDF_BYTES, f"{role_label} 获取的 PDF 字节内容不一致"
            ctype = pdf_headers.get('Content-Type', '')
            xfo = pdf_headers.get('X-Frame-Options', '')
            csp = pdf_headers.get('Content-Security-Policy', '')
            assert ctype.lower().startswith('application/pdf'), f"PDF Content-Type 异常: {ctype}"
            assert xfo.upper() == 'SAMEORIGIN', f"X-Frame-Options 异常: {xfo}"
            assert "frame-ancestors 'self'" in csp, f"CSP 异常: {csp}"
            print(f"  ✓ {role_label} 读取中文文件名 PDF 通过 (200, application/pdf, SAMEORIGIN)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--php', required=True)
    args = parser.parse_args()
    run_tests(args.php)
    print("\n✅ 全部 PDF 抽屉与 iframe sandbox 边界回归测试通过！")


if __name__ == '__main__':
    main()
