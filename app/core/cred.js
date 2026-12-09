/*!
 * 工单台共享凭据核（纯本地合成样例）
 * - 不访问网络，不读写 cookie / storage，不加载任何外部资源
 * - HMAC-SHA256 对称签发/核对；令牌仅保留最小声明集 v/iss/sub/jti/iat/exp
 * - 同一份核只加载一次，两个面板共享内存保管箱与身份语义
 */
(function (global) {
  'use strict';

  var C = global.crypto;
  var enc = new TextEncoder();
  var dec = new TextDecoder();

  // 32 字节纯合成固定密钥（仅用于本地样例，非真实凭据，禁止用于生产）
  var KEY = new Uint8Array([
    0x53, 0x59, 0x4e, 0x54, 0x48, 0x2d, 0x4b, 0x45,
    0x59, 0x2d, 0x30, 0x30, 0x30, 0x31, 0x2d, 0x64,
    0x6f, 0x2d, 0x6e, 0x6f, 0x74, 0x2d, 0x75, 0x73,
    0x65, 0x2d, 0x69, 0x6e, 0x2d, 0x70, 0x72, 0x6f
  ]);
  var ALG = { name: 'HMAC', hash: 'SHA-256' };
  var ISSUERS = ['ticket-a', 'ticket-b'];
  var CLAIM_KEYS = ['v', 'iss', 'sub', 'jti', 'iat', 'exp'];
  var MAX_SUB = 64;
  var TTL_MS = 3600000;
  var CONTROL_RE = new RegExp('[\\u0000-\\u001f\\u007f-\\u009f]');
  var keyPromise = C.subtle.importKey('raw', KEY, ALG, false, ['sign', 'verify']);

  function b64u(bytes) {
    var bin = '';
    for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return global.btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function unb64u(s) {
    if (typeof s !== 'string' || !/^[A-Za-z0-9_-]+$/.test(s)) throw new Error('bad-encoding');
    var pad = s.length % 4 ? 4 - (s.length % 4) : 0;
    var bin = global.atob(s.replace(/-/g, '+').replace(/_/g, '/') + new Array(pad + 1).join('='));
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  // 防御性数据最小化：身份标识只接受去空白、限长、无控制字符的字符串
  function sanitizeIdentity(raw) {
    if (typeof raw !== 'string') throw new TypeError('identity-must-be-string');
    var s = raw.trim();
    if (!s) throw new RangeError('identity-empty');
    if (s.length > MAX_SUB) throw new RangeError('identity-too-long');
    if (CONTROL_RE.test(s)) throw new RangeError('identity-control-char');
    return s;
  }

  async function issue(iss, sub, now) {
    if (ISSUERS.indexOf(iss) < 0) throw new RangeError('bad-issuer');
    var subject = sanitizeIdentity(sub);
    var t = typeof now === 'number' ? now : Date.now();
    var nonce = new Uint8Array(8);
    C.getRandomValues(nonce);
    var claims = { v: 1, iss: iss, sub: subject, jti: b64u(nonce), iat: t, exp: t + TTL_MS };
    var payload = b64u(enc.encode(JSON.stringify(claims)));
    var key = await keyPromise;
    var sig = new Uint8Array(await C.subtle.sign('HMAC', key, enc.encode(payload)));
    return payload + '.' + b64u(sig);
  }

  async function verify(token, opts) {
    var fail = function (reason) { return { ok: false, reason: reason }; };
    if (typeof token !== 'string') return fail('not-a-string');
    var dot = token.indexOf('.');
    if (dot < 1 || token.lastIndexOf('.') !== dot) return fail('bad-shape');
    var payload = token.slice(0, dot);
    var sigText = token.slice(dot + 1);
    var claims;
    try {
      claims = JSON.parse(dec.decode(unb64u(payload)));
    } catch (e) { return fail('bad-payload'); }
    if (claims === null || typeof claims !== 'object' || Array.isArray(claims)) return fail('claims-not-object');
    if (Object.getPrototypeOf(claims) !== Object.prototype) return fail('claims-proto');
    var keys = Object.keys(claims);
    for (var i = 0; i < keys.length; i++) {
      if (CLAIM_KEYS.indexOf(keys[i]) < 0) return fail('unknown-claim');
    }
    for (var j = 0; j < CLAIM_KEYS.length; j++) {
      if (!Object.prototype.hasOwnProperty.call(claims, CLAIM_KEYS[j])) return fail('missing-claim');
    }
    if (claims.v !== 1) return fail('bad-version');
    if (typeof claims.iss !== 'string' || ISSUERS.indexOf(claims.iss) < 0) return fail('bad-issuer');
    if (typeof claims.jti !== 'string' || !claims.jti) return fail('bad-jti');
    if (typeof claims.iat !== 'number' || !isFinite(claims.iat)) return fail('bad-iat');
    if (typeof claims.exp !== 'number' || !isFinite(claims.exp)) return fail('bad-exp');
    var now = opts && typeof opts.now === 'number' ? opts.now : Date.now();
    if (now >= claims.exp) return fail('expired');
    var subject;
    try { subject = sanitizeIdentity(claims.sub); } catch (e) { return fail('bad-subject'); }
    if (subject !== claims.sub) return fail('bad-subject');
    var sigBytes;
    try { sigBytes = unb64u(sigText); } catch (e) { return fail('bad-signature-encoding'); }
    var key = await keyPromise;
    var good;
    try {
      good = await C.subtle.verify('HMAC', key, sigBytes, enc.encode(payload));
    } catch (e) { return fail('verify-error'); }
    if (!good) return fail('bad-signature');
    return {
      ok: true,
      identity: { issuer: claims.iss, subject: subject, issuedAt: claims.iat, expiresAt: claims.exp, jti: claims.jti }
    };
  }

  // 只对外暴露白名单字段，剥离任何多余属性
  var VIEW_KEYS = ['issuer', 'subject', 'issuedAt', 'expiresAt'];
  function redact(view) {
    var out = {};
    if (!view || typeof view !== 'object') return out;
    for (var i = 0; i < VIEW_KEYS.length; i++) {
      var k = VIEW_KEYS[i];
      if (Object.prototype.hasOwnProperty.call(view, k)) out[k] = view[k];
    }
    return out;
  }

  // 纯内存保管箱：不触碰 cookie / localStorage / indexedDB
  function createVault() {
    var items = [];
    return {
      add: function (entry) { items.push(entry); },
      list: function () { return items.slice(); }
    };
  }
  var vault = createVault();

  function el(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === 'text') node.textContent = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    return node;
  }

  // 面板工厂：两个入口共用同一套视图与凭据逻辑，专属脚本只保留注册代码
  function createPanel(cfg) {
    var id = cfg.id, box = cfg.root;
    box.appendChild(el('h2', { text: cfg.title || id }));

    var s1 = el('section');
    s1.appendChild(el('p', { text: '① 签发对象（合成标识，仅保存在本页内存，不落任何存储）' }));
    var identity = el('input');
    identity.placeholder = '例如 SYN-1001（长度 1–64，无控制字符）';
    var issueBtn = el('button', { type: 'button', text: '签发凭据' });
    var issueStatus = el('p');
    issueStatus.className = 'muted';
    var tokenOut = el('code');
    var row1 = el('div');
    row1.className = 'row';
    row1.appendChild(identity);
    row1.appendChild(issueBtn);
    s1.appendChild(row1);
    s1.appendChild(issueStatus);
    s1.appendChild(tokenOut);
    box.appendChild(s1);

    var s2 = el('section');
    s2.appendChild(el('p', { text: '② 按原身份核对凭据（可粘贴另一面板签发的令牌）' }));
    var token = el('textarea');
    token.placeholder = '粘贴 payload.signature 形式的令牌';
    var verifyBtn = el('button', { type: 'button', text: '核对凭据' });
    var result = el('p');
    result.className = 'muted';
    var row2 = el('div');
    row2.className = 'row';
    row2.appendChild(verifyBtn);
    s2.appendChild(token);
    s2.appendChild(row2);
    s2.appendChild(result);
    box.appendChild(s2);

    var s3 = el('section');
    s3.appendChild(el('p', { text: '③ 会话内已签发对象（内存列表，最小展示）' }));
    var vaultList = el('ul');
    s3.appendChild(vaultList);
    box.appendChild(s3);

    function refreshVault() {
      vaultList.textContent = '';
      vault.list().forEach(function (item) {
        var li = el('li');
        li.textContent = item.issuer + ' · ' + item.token.slice(0, 24) + '…';
        vaultList.appendChild(li);
      });
    }
    refreshVault();

    // 所有用户数据只走 textContent，不拼接 HTML
    issueBtn.addEventListener('click', function () {
      issue(id, identity.value).then(function (tok) {
        tokenOut.textContent = tok;
        vault.add({ issuer: id, token: tok });
        refreshVault();
        issueStatus.dataset.tone = 'ok';
        issueStatus.textContent = '已签发：声明仅含 v/iss/sub/jti/iat/exp，未写入任何存储。';
      }).catch(function (e) {
        issueStatus.dataset.tone = 'warn';
        issueStatus.textContent = '签发被拒：' + e.message;
      });
    });

    verifyBtn.addEventListener('click', function () {
      verify(token.value).then(function (r) {
        if (r.ok) {
          var v = redact(r.identity);
          result.dataset.tone = 'ok';
          result.textContent = '核对通过：subject=' + v.subject +
            '，issuer=' + v.issuer + '，iat=' + new Date(v.issuedAt).toISOString();
        } else {
          result.dataset.tone = 'warn';
          result.textContent = '核对被拒：' + r.reason;
        }
      });
    });

    return {
      id: id,
      els: {
        identity: identity, token: token, issue: issueBtn, verify: verifyBtn,
        issueStatus: issueStatus, result: result, tokenOut: tokenOut, vaultList: vaultList
      }
    };
  }

  global.TicketCred = {
    issue: issue,
    verify: verify,
    sanitizeIdentity: sanitizeIdentity,
    redact: redact,
    createVault: createVault,
    createPanel: createPanel,
    CLAIM_KEYS: CLAIM_KEYS,
    ISSUERS: ISSUERS,
    MAX_SUB: MAX_SUB,
    TTL_MS: TTL_MS
  };
})(typeof window !== 'undefined' ? window : globalThis);
