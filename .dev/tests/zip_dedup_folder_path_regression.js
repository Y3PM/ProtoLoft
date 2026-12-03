'use strict';
/**
 * 拖拽文件夹与目录上传在秒传模式下的子目录路径保留回归测试。
 * 覆盖：
 * 1. 拖拽文件夹（webkitRelativePath === ''，仅设置 relativePath）经 ProtoZipDedup.prepareSmartUpload 处理；
 * 2. 校验命中 manifest 与未命中/小文件 delta.zip 均完整保留 resources/...、files/... 子目录路径，不拍平覆盖；
 * 3. 兼容 <input webkitdirectory>（webkitRelativePath）与 _relativePath，以及自动公共父目录剥离。
 */
const assert = require('assert');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.resolve(__dirname, '../..');
const dedupCode = fs.readFileSync(path.join(root, 'assets/js/zip-dedup.js'), 'utf8');

let passed = 0;
function check(label, cond) {
    assert(cond, label);
    passed++;
    console.log('PASS ' + label);
}

function makeFileObj(opts) {
    const buf = Buffer.from(opts.content, 'utf8');
    const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
    return {
        name: opts.name,
        size: buf.length,
        webkitRelativePath: opts.webkitRelativePath !== undefined ? opts.webkitRelativePath : '',
        relativePath: opts.relativePath,
        _relativePath: opts._relativePath,
        arrayBuffer() {
            return Promise.resolve(ab);
        }
    };
}

function sha256Hex(text) {
    return crypto.createHash('sha256').update(Buffer.from(text, 'utf8')).digest('hex');
}

function parseZipEntriesFromBuffer(buf) {
    const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    let eocd = -1;
    for (let i = buf.length - 22; i >= 0; i--) {
        if (view.getUint32(i, true) === 0x06054b50) {
            eocd = i;
            break;
        }
    }
    assert(eocd >= 0, 'delta.zip 应包含有效的 EOCD');
    const cdSize = view.getUint32(eocd + 12, true);
    const cdOffset = view.getUint32(eocd + 16, true);
    let pos = cdOffset;
    const end = cdOffset + cdSize;
    const entries = {};
    while (pos + 46 <= end) {
        assert.strictEqual(view.getUint32(pos, true), 0x02014b50, 'Central Directory header 签名有效');
        const compSize = view.getUint32(pos + 20, true);
        const nameLen = view.getUint16(pos + 28, true);
        const extraLen = view.getUint16(pos + 30, true);
        const commentLen = view.getUint16(pos + 32, true);
        const localOffset = view.getUint32(pos + 42, true);
        const name = buf.slice(pos + 46, pos + 46 + nameLen).toString('utf8');
        const lnLen = view.getUint16(localOffset + 26, true);
        const leLen = view.getUint16(localOffset + 28, true);
        const dataStart = localOffset + 30 + lnLen + leLen;
        entries[name] = buf.slice(dataStart, dataStart + compSize).toString('utf8');
        pos += 46 + nameLen + extraLen + commentLen;
    }
    return entries;
}

const context = {
    crypto: crypto.webcrypto,
    DecompressionStream: global.DecompressionStream,
    TextDecoder: global.TextDecoder,
    TextEncoder: global.TextEncoder,
    Blob: global.Blob,
    Response: global.Response,
    Uint8Array: global.Uint8Array,
    Uint32Array: global.Uint32Array,
    ArrayBuffer: global.ArrayBuffer,
    DataView: global.DataView
};
context.window = context;
vm.createContext(context);
vm.runInContext(dedupCode, context);

(async () => {
    check('ProtoZipDedup 在测试环境受支持', context.ProtoZipDedup.isSupported() === true);

    const startHtml = '<!doctype html><html><head><link href="resources/css/default.css"></head><body>' + 'a'.repeat(5000) + '</body></html>';
    const defaultCss = '/* default.css */ body { margin: 0; } ' + 'b'.repeat(5000);
    const resetCss = '/* reset.css < 4KB */ html, body { padding: 0; }';
    const jqueryJs = '/* jquery-3.2.1.min.js */ ' + 'c'.repeat(6000);
    const homeCss = '/* home styles */ .u1 { color: red; }';
    const loginCss = '/* login styles */ .u2 { color: blue; }';

    // 场景 1：拖拽文件夹（webkitRelativePath 为空串，路径存于 relativePath，与 admin.js readFileSystemEntry 一致）
    const dragFiles = [
        makeFileObj({ name: 'start.html', webkitRelativePath: '', relativePath: 'V4.5.5/start.html', content: startHtml }),
        makeFileObj({ name: 'default.css', webkitRelativePath: '', relativePath: 'V4.5.5/resources/css/default.css', content: defaultCss }),
        makeFileObj({ name: 'reset.css', webkitRelativePath: '', relativePath: 'V4.5.5/resources/css/reset.css', content: resetCss }),
        makeFileObj({ name: 'jquery-3.2.1.min.js', webkitRelativePath: '', relativePath: 'V4.5.5/resources/scripts/jquery-3.2.1.min.js', content: jqueryJs }),
        makeFileObj({ name: 'styles.css', webkitRelativePath: '', relativePath: 'V4.5.5/files/home/styles.css', content: homeCss }),
        makeFileObj({ name: 'styles.css', webkitRelativePath: '', relativePath: 'V4.5.5/files/login/styles.css', content: loginCss })
    ];

    const existingOnServer = new Set([sha256Hex(defaultCss), sha256Hex(jqueryJs)]);
    const resDrag = await context.ProtoZipDedup.prepareSmartUpload(
        { type: 'folder', name: 'V4.5.5', packagePrefix: 'V4.5.5/', files: dragFiles },
        null,
        (hashes) => Promise.resolve(new Set(hashes.filter((h) => existingOnServer.has(h))))
    );

    check('拖拽文件夹命中秒传', resDrag && resDrag.dedupUsed === true);
    const manifestPaths = (resDrag.manifest || []).map((m) => m.path).sort();
    check(
        '拖拽文件夹 manifest 保留子目录路径且不拍平',
        JSON.stringify(manifestPaths) === JSON.stringify([
            'resources/css/default.css',
            'resources/scripts/jquery-3.2.1.min.js'
        ])
    );

    const deltaBuf = Buffer.from(await resDrag.zipBlob.arrayBuffer());
    const deltaEntries = parseZipEntriesFromBuffer(deltaBuf);
    const deltaPaths = Object.keys(deltaEntries).sort();
    check(
        '拖拽文件夹 delta.zip 完整保留子目录与同名多页文件',
        JSON.stringify(deltaPaths) === JSON.stringify([
            'files/home/styles.css',
            'files/login/styles.css',
            'resources/css/reset.css',
            'start.html'
        ])
    );
    check(
        '拖拽文件夹同名文件内容互不覆盖',
        deltaEntries['files/home/styles.css'] === homeCss && deltaEntries['files/login/styles.css'] === loginCss
    );

    // 场景 2：点击选择文件夹（webkitRelativePath），且省略 packagePrefix 走 computeCommonPrefix
    const pickerFiles = [
        makeFileObj({ name: 'index.html', webkitRelativePath: 'ProtoDir/index.html', content: startHtml }),
        makeFileObj({ name: 'default.css', webkitRelativePath: 'ProtoDir/resources/css/default.css', content: defaultCss }),
        makeFileObj({ name: 'reset.css', webkitRelativePath: 'ProtoDir/resources/css/reset.css', content: resetCss })
    ];
    const resPicker = await context.ProtoZipDedup.prepareSmartUpload(
        { type: 'folder', name: 'ProtoDir', files: pickerFiles },
        null,
        (hashes) => Promise.resolve(new Set(hashes.filter((h) => existingOnServer.has(h))))
    );
    const pickerManifest = (resPicker.manifest || []).map((m) => m.path);
    const pickerDelta = Object.keys(parseZipEntriesFromBuffer(Buffer.from(await resPicker.zipBlob.arrayBuffer()))).sort();
    check(
        'input webkitdirectory 自动剥离公共父目录并保留子目录路径',
        JSON.stringify(pickerManifest) === JSON.stringify(['resources/css/default.css'])
        && JSON.stringify(pickerDelta) === JSON.stringify(['index.html', 'resources/css/reset.css'])
    );

    // 场景 3：兼容 _relativePath 字段
    const underscoreFiles = [
        makeFileObj({ name: 'default.css', _relativePath: 'Wrap/resources/css/default.css', content: defaultCss }),
        makeFileObj({ name: 'reset.css', _relativePath: 'Wrap/resources/css/reset.css', content: resetCss })
    ];
    const resUnderscore = await context.ProtoZipDedup.prepareSmartUpload(
        { type: 'folder', name: 'Wrap', packagePrefix: 'Wrap/', files: underscoreFiles },
        null,
        (hashes) => Promise.resolve(new Set(hashes.filter((h) => existingOnServer.has(h))))
    );
    check(
        '兼容 _relativePath 字段保留子目录路径',
        JSON.stringify((resUnderscore.manifest || []).map((m) => m.path)) === JSON.stringify(['resources/css/default.css'])
    );

    console.log(JSON.stringify({ passed, scope: 'zip-dedup folder drag-and-drop relativePath preservation' }));
})().catch((err) => {
    console.error(err);
    process.exitCode = 1;
});
