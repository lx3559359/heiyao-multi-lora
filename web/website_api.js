import { api } from "../../scripts/api.js";

let websiteSession;
export const websiteEvents = new EventTarget();
const tiers = { MONTHLY: "月度会员", QUARTERLY: "季度会员", ANNUAL: "年度会员", LIFETIME: "终身赞助" };

export function make(tag, text = "", options = {}) {
    const element = document.createElement(tag);
    element.textContent = text;
    Object.assign(element, options);
    return element;
}

export async function websiteRequest(path, body, signal) {
    let response;
    try {
        response = await api.fetchApi("/personal-lora/site/" + path, body === undefined ? { signal } : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
            signal,
        });
    } catch (error) {
        if (signal?.aborted) throw error;
        throw Object.assign(new Error("与本机 ComfyUI 的连接中断，可重试，已下载的片段会保留"), {
            code: "LOCAL_CONNECTION",
        });
    }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw Object.assign(new Error(result.message ?? "无法访问官网导入服务"), { code: result.code });
    }
    return result;
}

const downloadPhases = {
    prepare: "正在准备下载",
    file: "正在下载权重",
    verify: "正在校验权重",
    retry: "连接波动，正在自动重试",
    resume: "正在从上次进度续传",
    restart: "服务端返回完整文件，正在重新接收",
    authorizing: "正在确认官网授权",
    pausing: "正在保存进度",
};

export function sizeText(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + " KiB";
    return (bytes / 1024 ** 2).toFixed(1) + " MiB";
}

export async function websiteDownload(path, body, container, title) {
    if (!body.download || !globalThis.crypto?.randomUUID) return websiteRequest(path, body);
    const jobId = globalThis.crypto.randomUUID();
    const row = make("div", "", { className: "personal-lora-download-row" });
    const description = make("small", title + " · " + downloadPhases.prepare);
    const bar = make("progress", "", { max: 100 });
    bar.setAttribute("aria-label", title + " 下载进度");
    row.append(description, bar);
    container.append(row);
    container.hidden = false;

    const delay = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
    async function reconnect(operation, retries) {
        for (let attempt = 0; ; attempt++) {
            try {
                return await operation();
            } catch (error) {
                if (error.code !== "LOCAL_CONNECTION" || attempt === retries) throw error;
                description.textContent = title + " · 正在恢复本机连接";
                await delay(Math.min(2000, 500 * (attempt + 1)));
            }
        }
    }

    try {
        let job = await reconnect(() => websiteRequest("downloads", { jobId, operation: path, args: body, title }), 3);
        while (!["done", "error", "paused"].includes(job.phase)) {
            let message = title + " · " + (downloadPhases[job.phase] ?? downloadPhases.prepare);
            if (job.total > 0) {
                const percent = Math.min(100, Math.floor(job.received / job.total * 100));
                bar.value = percent;
                message += " · " + sizeText(job.received) + " / " + sizeText(job.total) + " · " + percent + "%";
            } else {
                bar.removeAttribute("value");
            }
            description.textContent = message;
            await delay(850);
            job = await reconnect(() => websiteRequest("downloads/" + jobId), 10);
        }
        if (job.phase === "error") throw Object.assign(new Error(job.message), { code: job.code });
        if (job.phase === "paused") {
            throw Object.assign(new Error("已暂停。可在下载中心继续这项下载。"), { code: "DOWNLOAD_PAUSED" });
        }
        return job.receipt;
    } finally {
        row.remove();
        container.hidden = !container.childElementCount;
    }
}

export function websiteAccount(showMembership = true) {
    const quota = make("p", "", { className: "personal-lora-quota", hidden: true });
    quota.setAttribute("aria-live", "polite");
    const account = make("div", "", { className: "personal-lora-website-line", hidden: true });
    const username = make("input", "", { placeholder: "黑曜官网账号", autocomplete: "username" });
    const password = make("input", "", { type: "password", placeholder: "官网密码", autocomplete: "current-password" });
    username.setAttribute("aria-label", "黑曜官网账号");
    password.setAttribute("aria-label", "官网密码");
    const login = make("button", "登录官网", { type: "button" });
    account.append(username, password, login);

    const logout = make("button", "退出官网登录", { type: "button", hidden: !websiteSession });

    function requireLogin() {
        websiteSession = undefined;
        logout.hidden = true;
        account.hidden = false;
        username.focus();
    }

    async function signIn() {
        try {
            const result = await websiteRequest("login", { username: username.value.trim(), password: password.value });
            websiteSession = result.session;
            account.hidden = true;
            logout.hidden = false;
        } finally {
            password.value = "";
        }
    }

    async function signOut() {
        await websiteRequest("logout", { session: websiteSession });
        websiteSession = undefined;
        logout.hidden = true;
    }

    async function refreshQuota() {
        const session = showMembership ? websiteSession : undefined;
        logout.hidden = !websiteSession;
        quota.hidden = !session;
        if (!session) return;
        try {
            const state = await websiteRequest("membership", { session }, AbortSignal.timeout(9000));
            if (websiteSession !== session) return;
            const tier = state.active ? (tiers[state.tier] ?? "官网会员") : "未开通下载会员";
            const remaining = state.unlimited ? "不限量" : "剩余 " + state.remaining;
            quota.textContent = tier + " · " + state.month + " LoRA · 已用 " + state.used + " · " + remaining;
        } catch (error) {
            if (websiteSession === session) quota.textContent = error.message;
        }
    }

    return { account, quota, login, logout, requireLogin, signIn, signOut, refreshQuota,
        get session() { return websiteSession; } };
}
