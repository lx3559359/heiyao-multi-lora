import { make, websiteAccount, websiteDownload, websiteRequest } from "./website_api.js";
import { openDownloadCenter } from "./website_download_center.js";

export function openWebsiteVersion(onImport, showMembership, update) {
    const dialog = make("dialog", "", { className: "personal-lora-dialog personal-lora-website" });
    const title = "检查官网新版";
    dialog.setAttribute("aria-label", title);
    const form = make("form", "", { method: "dialog" });
    const heading = make("strong", title);
    const searchLine = make("div", "", { className: "personal-lora-website-line" });
    const search = make("button", "重新检查", { type: "button" });
    searchLine.append(search);
    const localVersion = make("div");
    const remoteVersion = make("div");

    const mode = make("select", "", { hidden: true });
    mode.setAttribute("aria-label", "官网触发词档位");
    mode.append(new Option("简短触发词", "short"), new Option("完整头部特征触发词", "head"));
    const prompt = make("textarea", "", { readOnly: true, hidden: true });
    prompt.setAttribute("aria-label", "官网触发提示词预览");
    const auth = websiteAccount(showMembership);
    const { account, quota, login, logout, refreshQuota } = auth;
    const status = make("output");
    status.setAttribute("aria-live", "polite");

    const controls = make("nav");
    const importButton = make("button", "下载并切换当前槽位",
        { type: "button", disabled: true });
    const downloadButton = make("button", "只下载", { type: "button", disabled: true });
    const close = make("button", "关闭");
    const center = make("button", "下载中心", { type: "button" });
    center.onclick = openDownloadCenter;
    controls.append(downloadButton, importButton, center, logout, close);
    const progress = make("div", "", { className: "personal-lora-download-progress", hidden: true });
    form.append(heading, searchLine, localVersion, remoteVersion, mode, prompt, account, quota, status, progress, controls);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    dialog.addEventListener("close", () => dialog.remove(), { once: true });

    let activeDetail;
    let busy = false;
    let renewTicket = false;
    void refreshQuota();
    async function run(action) {
        if (busy) return;
        busy = true;
        for (const control of [search, importButton, downloadButton, login, logout]) control.disabled = true;
        try {
            await action();
        } catch (error) {
            status.textContent = error.message;
            if (error.code === "LOGIN_REQUIRED") {
                auth.requireLogin();
            }
            if (error.code === "NEW_TICKET_REQUIRED") {
                renewTicket = true;
                importButton.textContent = "重新申请官网票据";
                downloadButton.textContent = "重新申请并只下载";
            }
            await refreshQuota();
        } finally {
            busy = false;
            for (const control of [search, login, logout]) control.disabled = false;
            importButton.disabled = !activeDetail?.available;
            downloadButton.disabled = !activeDetail?.available || activeDetail.local;
        }
    }

    mode.onchange = () => {
        prompt.value = (mode.value === "head" ? activeDetail?.head_prompt : activeDetail?.prompt) ?? "";
    };

    async function checkVersion() {
        activeDetail = undefined;
        renewTicket = false;
        prompt.hidden = true;
        mode.hidden = true;
        account.hidden = true;
        status.textContent = "正在核对当前权重和官网版本…";
        localVersion.textContent = "当前文件 · " + update.name;
        remoteVersion.textContent = "";
        const result = await websiteRequest("update?" + new URLSearchParams({ name: update.name }));
        localVersion.textContent = "本地版本 · " + (result.current.version ?? "未识别") + " · " + update.name;
        remoteVersion.textContent = "官网版本 · " + (result.latest?.version ?? "未匹配到同款") +
            (result.latest?.title ? " · " + result.latest.title : "");
        if (result.state !== "update") {
            status.textContent = ({
                current: "已是官网版本。",
                equivalent: "官网权重与本地文件一致。",
                missing: "ComfyUI 安装目录下缺少当前权重。",
                unknown: "当前权重暂无可核验的官网登记。",
                unlisted: "官网目录里暂无同款的已发布版本。",
                ambiguous: "官网有多个匹配版本，需先核对型号与权重登记。",
                unverified: "已发现新版，暂无可核验的权重登记。",
            })[result.state] ?? "暂无可用更新。";
            return;
        }
        activeDetail = result.latest;
        importButton.textContent = activeDetail.local ? "切换当前槽位" : "下载并切换当前槽位";
        downloadButton.textContent = "只下载";
        mode.value = "short";
        mode.hidden = !activeDetail.head_prompt || activeDetail.head_prompt === activeDetail.prompt;
        prompt.value = activeDetail.prompt ?? "";
        prompt.hidden = !activeDetail.prompt;
        const size = (activeDetail.bytes / 1024 ** 2).toFixed(1) + " MB";
        status.textContent = activeDetail.local ? "新版已在本机 · " + size
            : activeDetail.available ? "新版可下载 · " + size + " · 使用官网账号下载额度"
            : "新版暂无官网直连";
    }

    search.onclick = () => run(checkVersion);
    login.onclick = () => run(async () => {
        status.textContent = "正在登录黑曜官网…";
        await auth.signIn();
        status.textContent = "已登录官网，可以下载。";
        await refreshQuota();
    });
    logout.onclick = () => run(async () => {
        await auth.signOut();
        status.textContent = "已退出官网登录。";
        await refreshQuota();
    });
    async function downloadVersion(switchCurrent) {
        const replace = renewTicket;
        renewTicket = false;
        status.textContent = activeDetail.local ? "正在校验新版权重…" : "正在下载并校验新版权重…";
        const result = await websiteDownload("update", {
            name: update.name, id: activeDetail.id, session: auth.session,
            download: !activeDetail.local, renewTicket: replace, switch: switchCurrent,
        }, progress, activeDetail.title);
        if (!dialog.open) return;
        onImport(result, switchCurrent);
        if (switchCurrent) {
            dialog.close();
        } else {
            activeDetail.local = true;
            importButton.textContent = "切换当前槽位";
            status.textContent = "新版已下载 · " + result.name;
            await refreshQuota();
        }
    }
    downloadButton.onclick = () => run(() => downloadVersion(false));
    importButton.onclick = () => run(() => downloadVersion(true));
    search.click();
}
