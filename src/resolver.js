/**
 * resolver.js
 *
 * 微信视频号 / 微信视频全自动解析模块
 * 逆向模拟 GreenVideo 前端加密握手协议 (RSA PKCS#1 v1.5 分段长加密 + AES-128-CBC)
 * 支持 530 密钥轮换自动刷新重试、请求超时控制与安全的二进制响应拼接
 */

const https = require('https');
const crypto = require('crypto');

const BASE_URL = 'https://greenvideo.cc';
const AES_SECRET_IV = 'a2Vkb3VAODk4OSE2MzIzMw=='; // Base64 of 'kedou@8989!63233'
const DEFAULT_UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const REQUEST_TIMEOUT_MS = 20000;
const MAX_RETRY_ATTEMPTS = 2;

function toPublicKeyPem(k1) {
  const clean = k1.replace(/\s+/g, '');
  const body = clean.match(/.{1,64}/g).join('\n');
  return `-----BEGIN PUBLIC KEY-----\n${body}\n-----END PUBLIC KEY-----`;
}

function request(url, options = {}, postData = null, timeoutMs = REQUEST_TIMEOUT_MS) {
  return new Promise((resolve, reject) => {
    const req = https.request(url, { ...options, timeout: timeoutMs }, (res) => {
      const chunks = [];
      res.on('data', (chunk) => chunks.push(chunk));
      res.on('end', () => {
        const raw = Buffer.concat(chunks).toString('utf8');
        try {
          resolve({ status: res.statusCode, headers: res.headers, data: JSON.parse(raw), raw });
        } catch {
          resolve({ status: res.statusCode, headers: res.headers, data: null, raw });
        }
      });
    });

    req.on('timeout', () => {
      req.destroy(new Error(`Request timed out after ${timeoutMs}ms: ${url}`));
    });
    req.on('error', reject);

    if (postData) req.write(postData);
    req.end();
  });
}

async function fetchKeys() {
  const res = await request(`${BASE_URL}/api/auth/keys`, {
    method: 'GET',
    headers: {
      'User-Agent': DEFAULT_UA,
      'Referer': `${BASE_URL}/gzh`,
      'Origin': BASE_URL,
      'Accept': 'application/json, text/plain, */*',
      'KdSystem': 'GreenVideo'
    }
  });

  if (res.status !== 200 || !res.data || res.data.code !== 200 || !res.data.data) {
    throw new Error(`Failed to fetch keys (HTTP ${res.status}): ${JSON.stringify(res.data || res.raw.slice(0, 300))}`);
  }
  return res.data.data;
}

function rsaDecryptKey2(k1, k2) {
  const publicKeyPem = toPublicKeyPem(k1);
  return crypto
    .publicDecrypt(
      {
        key: publicKeyPem,
        padding: crypto.constants.RSA_PKCS1_PADDING
      },
      Buffer.from(k2, 'base64')
    )
    .toString('utf8');
}

function aesEncrypt(plaintext, keyStr, ivB64) {
  const iv = Buffer.from(ivB64, 'base64');
  const keyBuf = Buffer.from(keyStr, 'utf8');
  const cipher = crypto.createCipheriv('aes-128-cbc', keyBuf, iv);
  let encrypted = cipher.update(plaintext, 'utf8', 'base64');
  encrypted += cipher.final('base64');
  return encrypted;
}

/**
 * 与 GreenVideo 前端 encryptLong 完全对齐的分段 RSA 公钥加密：
 * - 单块长度 <= (modulusBytes - 11) 时直接单块加密；
 * - 超过时按 117 字节分块（兼容前端 encryptlong 的 /.{1,117}/g 切分）加密后拼接密文字节再 Base64 编码。
 */
function rsaEncryptLong(plaintextAscii, k1) {
  const publicKeyPem = toPublicKeyPem(k1);
  const keyObj = crypto.createPublicKey(publicKeyPem);
  const keyDetails = keyObj.asymmetricKeyDetails || {};
  const modulusBytes = Math.ceil((keyDetails.modulusLength || 2048) / 8);
  const maxSingleBlock = modulusBytes - 11;

  const inputBuf = Buffer.from(plaintextAscii, 'utf8');
  if (inputBuf.length <= maxSingleBlock) {
    return crypto
      .publicEncrypt({ key: keyObj, padding: crypto.constants.RSA_PKCS1_PADDING }, inputBuf)
      .toString('base64');
  }

  const chunkSize = Math.min(117, maxSingleBlock);
  const encryptedChunks = [];
  for (let offset = 0; offset < inputBuf.length; offset += chunkSize) {
    const slice = inputBuf.subarray(offset, offset + chunkSize);
    encryptedChunks.push(
      crypto.publicEncrypt({ key: keyObj, padding: crypto.constants.RSA_PKCS1_PADDING }, slice)
    );
  }
  return Buffer.concat(encryptedChunks).toString('base64');
}

function sanitizeTitle(rawTitle, vid) {
  const cleaned = (rawTitle || '')
    .replace(/#[^\s#]+/g, '')
    .replace(/#/g, '')
    // 清理控制字符、变体选择符与常见修饰 Emoji，避免 Windows 命令行/路径踩坑
    .replace(/[\u0000-\u001F\u007F\uFE0E\uFE0F\u200D]/g, '')
    .replace(/\p{Extended_Pictographic}/gu, '')
    .replace(/[\\/:*?"<>|]/g, '_')
    .replace(/\s+/g, ' ')
    .replace(/[. ]+$/g, '')
    .trim();

  const effective = /^[_\s.]*$/.test(cleaned) ? '' : cleaned;
  const truncated = effective.length > 80 ? effective.slice(0, 80).trim() : effective;
  return truncated || `wechat_video_${vid || 'output'}`;
}

async function callExtractOnce(wechatUrl) {
  const { k1, k2 } = await fetchKeys();
  const aesKey = rsaDecryptKey2(k1, k2);

  const payload = JSON.stringify({ url: wechatUrl });
  const aesCiphertext = aesEncrypt(payload, aesKey, AES_SECRET_IV);
  const finalEncryptedBody = rsaEncryptLong(aesCiphertext, k1);

  return request(
    `${BASE_URL}/api/video/cnSimpleExtract`,
    {
      method: 'POST',
      headers: {
        'User-Agent': DEFAULT_UA,
        'Referer': `${BASE_URL}/gzh`,
        'Origin': BASE_URL,
        'KdSystem': 'GreenVideo',
        'Accept': 'application/json, text/plain, */*',
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(finalEncryptedBody)
      }
    },
    finalEncryptedBody
  );
}

async function resolveVideo(wechatUrl) {
  let lastError = null;
  for (let attempt = 0; attempt <= MAX_RETRY_ATTEMPTS; attempt++) {
    try {
      const res = await callExtractOnce(wechatUrl);
      const code = res.data && res.data.code;
      const info = res.data && res.data.success ? res.data.data : null;
      const videoItem = info
        ? (info.videoItemVoList || []).find(
            (v) => v.fileType === 'video' && v.baseUrl && v.baseUrl.startsWith('http')
          )
        : null;

      if (info && videoItem) {
        return {
          vid: info.vid || 'unknown',
          rawTitle: info.displayTitle || '',
          title: sanitizeTitle(info.displayTitle, info.vid),
          videoUrl: videoItem.baseUrl,
          coverUrl: ((info.videoItemVoList || []).find((v) => v.fileType === 'image') || {}).baseUrl || null,
          resolver: 'greenvideo'
        };
      }

      // 530 密钥轮换、429/5xx 瞬时限流或空 videoItemVoList 均做退避重试
      const isKeyRotate = code === 530;
      const isTransientEmpty = Boolean(info && !videoItem);
      const isThrottleOrServer = res.status === 429 || res.status >= 500;
      lastError = isTransientEmpty
        ? new Error('No downloadable video URL found in extraction response (possible rate limit)')
        : new Error(
            `Extraction failed (HTTP ${res.status}, attempt ${attempt + 1}): ${JSON.stringify(res.data || res.raw.slice(0, 300))}`
          );

      if ((isKeyRotate || isTransientEmpty || isThrottleOrServer) && attempt < MAX_RETRY_ATTEMPTS) {
        const delayMs = isKeyRotate ? 400 * (attempt + 1) : 2000 * (attempt + 1);
        await new Promise((r) => setTimeout(r, delayMs));
        continue;
      }
      throw lastError;
    } catch (err) {
      lastError = err;
      const isTimeout = /timed out|ECONNRESET|ETIMEDOUT/i.test(err.message || '');
      if (isTimeout && attempt < MAX_RETRY_ATTEMPTS) {
        await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
        continue;
      }
      throw err;
    }
  }

  throw lastError || new Error('GreenVideo extraction failed');
}

// CLI usage: node resolver.js "<url>"
if (require.main === module) {
  const targetUrl = process.argv[2];
  if (!targetUrl) {
    console.error(JSON.stringify({ error: 'Missing video URL argument' }));
    process.exit(1);
  }

  resolveVideo(targetUrl)
    .then((result) => {
      console.log(JSON.stringify(result, null, 2));
    })
    .catch((err) => {
      console.error(JSON.stringify({ error: err.message }));
      process.exit(1);
    });
}

module.exports = { resolveVideo, rsaEncryptLong, sanitizeTitle };
