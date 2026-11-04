/**
 * resolver.js
 * 
 * 微信视频号 / 微信视频全自动解析模块
 * 逆向模拟 GreenVideo 前端加密握手协议 (RSA-OAEP/PKCS1 + AES-128-CBC)
 */

const https = require('https');
const crypto = require('crypto');

const BASE_URL = 'https://greenvideo.cc';
const AES_SECRET_IV = 'a2Vkb3VAODk4OSE2MzIzMw=='; // Base64 of 'kedou@8989!63233'

function request(url, options = {}, postData = null) {
  return new Promise((resolve, reject) => {
    const req = https.request(url, options, res => {
      let data = '';
      res.on('data', chunk => data += chunk);
      res.on('end', () => {
        try {
          resolve({ status: res.statusCode, headers: res.headers, data: JSON.parse(data) });
        } catch {
          resolve({ status: res.statusCode, headers: res.headers, raw: data });
        }
      });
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
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      'Referer': `${BASE_URL}/gzh`,
      'KdSystem': 'GreenVideo'
    }
  });

  if (!res.data || res.data.code !== 200) {
    throw new Error(`Failed to fetch keys: ${JSON.stringify(res.data || res.raw)}`);
  }
  return res.data.data;
}

function rsaDecryptKey2(k1, k2) {
  const publicKeyPem = `-----BEGIN PUBLIC KEY-----\n${k1.match(/.{1,64}/g).join('\n')}\n-----END PUBLIC KEY-----`;
  return crypto.publicDecrypt(
    {
      key: publicKeyPem,
      padding: crypto.constants.RSA_PKCS1_PADDING
    },
    Buffer.from(k2, 'base64')
  ).toString('utf8');
}

function aesEncrypt(plaintext, keyStr, ivB64) {
  const iv = Buffer.from(ivB64, 'base64');
  const keyBuf = Buffer.from(keyStr, 'utf8');
  const cipher = crypto.createCipheriv('aes-128-cbc', keyBuf, iv);
  let encrypted = cipher.update(plaintext, 'utf8', 'base64');
  encrypted += cipher.final('base64');
  return encrypted;
}

function rsaEncrypt(plaintextB64, k1) {
  const publicKeyPem = `-----BEGIN PUBLIC KEY-----\n${k1.match(/.{1,64}/g).join('\n')}\n-----END PUBLIC KEY-----`;
  const encryptedBuf = crypto.publicEncrypt(
    {
      key: publicKeyPem,
      padding: crypto.constants.RSA_PKCS1_PADDING
    },
    Buffer.from(plaintextB64, 'utf8')
  );
  return encryptedBuf.toString('base64');
}

async function resolveVideo(wechatUrl) {
  const { k1, k2 } = await fetchKeys();
  const aesKey = rsaDecryptKey2(k1, k2);

  const payload = JSON.stringify({ url: wechatUrl });
  const aesCiphertext = aesEncrypt(payload, aesKey, AES_SECRET_IV);
  const finalEncryptedBody = rsaEncrypt(aesCiphertext, k1);

  const res = await request(`${BASE_URL}/api/video/cnSimpleExtract`, {
    method: 'POST',
    headers: {
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      'Referer': `${BASE_URL}/gzh`,
      'KdSystem': 'GreenVideo',
      'Accept': 'application/json, text/plain, */*',
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(finalEncryptedBody)
    }
  }, finalEncryptedBody);

  if (!res.data || !res.data.success || !res.data.data) {
    throw new Error(`Extraction failed: ${JSON.stringify(res.data || res.raw)}`);
  }

  const info = res.data.data;
  const videoItem = (info.videoItemVoList || []).find(v => v.fileType === 'video' && v.baseUrl && v.baseUrl.startsWith('http'));

  if (!videoItem) {
    throw new Error('No downloadable video URL found in extraction response');
  }

  return {
    vid: info.vid,
    title: (info.displayTitle || 'wechat_video').replace(/[\\/:*?"<>|]/g, '_').trim(),
    videoUrl: videoItem.baseUrl,
    coverUrl: ((info.videoItemVoList || []).find(v => v.fileType === 'image') || {}).baseUrl || null
  };
}

// CLI usage: node resolver.js "<url>"
if (require.main === module) {
  const targetUrl = process.argv[2];
  if (!targetUrl) {
    console.error(JSON.stringify({ error: "Missing video URL argument" }));
    process.exit(1);
  }

  resolveVideo(targetUrl)
    .then(result => {
      console.log(JSON.stringify(result, null, 2));
    })
    .catch(err => {
      console.error(JSON.stringify({ error: err.message }));
      process.exit(1);
    });
}

module.exports = { resolveVideo };
