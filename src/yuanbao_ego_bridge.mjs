/**
 * yuanbao_ego_bridge.mjs
 *
 * 通过 ego-browser 已登录的腾讯元宝页面原生复用 HttpOnly Cookie 调用
 * /api/weixin/get_parse_result，换取微信视频号临时访问凭据（token + eid）。
 *
 * 约定：
 * - 不读取、不打印、不落盘任何 Cookie 敏感字段；
 * - 输入文件路径由脚本同目录临时 JSON 传入（通过调用方生成薄封装 .mjs 或固定路径），
 *   也可直接 export resolveUrlsViaEgo(urls) 供入口脚本调用。
 */

import fs from "node:fs/promises";

export async function resolveUrlsViaEgo(urls) {
  const SPACE_NAME = "wx-transcribe-yuanbao";
  const spaces = await listTaskSpaces();
  const existing = spaces.find((s) => s.name === SPACE_NAME);
  const task = !existing
    ? await createTaskSpace(SPACE_NAME)
    : existing.ownership === "user"
      ? await claimTaskSpace(SPACE_NAME)
      : existing.ownership === "agentDelegatedToUser"
        ? await takeOverTaskSpace(SPACE_NAME)
        : await useTaskSpace(SPACE_NAME);

  try {
    const page = task.page("p1");
    await page.goto("https://yuanbao.tencent.com/");

    const hyUser = await page.evaluate(() => {
      for (const part of document.cookie.split(";")) {
        const idx = part.indexOf("=");
        if (idx > 0 && part.slice(0, idx).trim() === "hy_user") {
          return part.slice(idx + 1).trim();
        }
      }
      return "";
    });

    if (!hyUser) {
      return {
        ok: false,
        errorCode: "NOT_LOGGED_IN",
        error: "ego-browser 中腾讯元宝未登录，请在 ego-browser 打开 yuanbao.tencent.com 扫码登录",
        results: [],
      };
    }

    const headers = {
      Accept: "application/json, text/plain, */*",
      "Content-Type": "application/json",
      "X-Requested-With": "XMLHttpRequest",
      "X-Source": "web",
      "X-Platform": "win",
      "X-Language": "zh-CN",
      "X-Id": hyUser,
      "T-Userid": hyUser,
    };

    const results = [];
    for (const shareUrl of urls) {
      const resp = await page.fetch("/api/weixin/get_parse_result", {
        method: "POST",
        headers,
        body: JSON.stringify({
          type: "video_channel_url",
          url: shareUrl,
          scene: 1,
        }),
        timeout: 20_000,
      });

      let parsed = null;
      try {
        parsed = JSON.parse(resp.body);
      } catch {
        parsed = null;
      }

      results.push({
        url: shareUrl,
        status: resp.status,
        code: parsed?.error?.code ?? parsed?.code ?? null,
        msg: parsed?.error?.message ?? parsed?.msg ?? "",
        playable_url: parsed?.data?.playable_url ?? "",
        wx_export_id: parsed?.data?.wx_export_id ?? "",
      });
    }

    return { ok: true, results };
  } finally {
    await task.finish({ keep: [] }).catch(() => {});
  }
}

export async function runFromJobFile(jobPath, outPath) {
  const job = JSON.parse(await fs.readFile(jobPath, "utf8"));
  const output = await resolveUrlsViaEgo(job.urls || []);
  await fs.writeFile(outPath, JSON.stringify(output, null, 2), "utf8");
}
