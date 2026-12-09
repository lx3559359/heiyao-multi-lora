import { make, sizeText, websiteAccount, websiteEvents, websiteRequest } from "./website_api.js";

const phases = {
    prepare: "准备中", authorizing: "确认官网授权", file: "下载中", resume: "续传中",
    restart: "重新接收完整文件", retry: "自动重试", verify: "校验中",
    pausing: "正在暂停", paused: "已暂停", error: "失败", done: "已完成",
};
const pending = new Set(["prepare", "authorizing", "file", "resume", "restart", "retry", "verify", "pausing"]);

export function openDownloadCenter(options = {}) {
    const dialog = make("dialog", "", {
        className: "personal-lora-dialog personal-lora-website personal-lora-gallery personal-lora-download-center",
    });
    dialog.setAttribute("aria-label", "黑曜下载中心");
    const content = make("form");
    content.addEventListener("submit", (event) => event.preventDefault());
    const heading = make("strong", "黑曜下载中心");
    const auth = websiteAccount();
    const showLogin = make("button", "登录查看额度", { type: "button", hidden: Boolean(auth.session) });
    const refreshQuota = make("button", "刷新额度", { type: "button", hidden: !auth.session });
    const filter = make("select");
    filter.setAttribute("aria-label", "下载状态筛选");
    filter.append(new Option("全部任务", ""), new Option("进行中", "pending"),
        new Option("已暂停", "paused"), new Option("失败", "error"), new Option("已完成", "done"));
    const tools = make("nav");
    tools.append(filter, showLogin, refreshQuota, auth.logout);
    const list = make("ul", "", { className: "personal-lora-queue-list" });
    list.setAttribute("aria-label", "LoRA 下载任务");
    const empty = make("p", "暂无下载任务", { className: "personal-lora-empty" });
    const status = make("output");
    status.setAttribute("aria-live", "polite");
    const controls = make("nav");
    if (typeof options.onBrowse === "function") {
        const browse = make("button", "官网同步与收藏", { type: "button" });
        browse.onclick = () => { dialog.close(); options.onBrowse(); };
        controls.append(browse);
    }
    const close = make("button", "关闭下载中心", { type: "button" });
    close.onclick = () => dialog.close();
    controls.append(close);
    content.append(heading, tools, auth.account, auth.quota, list, empty, status, controls);
    dialog.append(content);
    document.body.append(dialog);
    dialog.showModal();

    let timer;
    let refreshing = false;
    let items = [];
    let forceQuota = false;
    const rows = new Map();
    const operations = new Set();
    const seen = new Map();

    function renderRow(job) {
        const entry = rows.get(job.id);
        entry.job = job;
        entry.phase.textContent = phases[job.phase] ?? job.phase;
        entry.phase.dataset.phase = job.phase;
        entry.title.textContent = job.title;
        entry.message.textContent = job.message || (job.phase === "done" ? job.name || "" : "");
        entry.message.classList.toggle("personal-lora-library-error", job.phase === "error");
        const total = job.total > 0;
        entry.amount.textContent = total ? sizeText(job.received) + " / " + sizeText(job.total)
            + " · " + Math.min(100, Math.floor(job.received / job.total * 100)) + "%"
            : job.received > 0 ? sizeText(job.received) : "";
        entry.progress.hidden = job.phase === "done" && !total;
        entry.progress.setAttribute("aria-label", job.title + " 下载进度");
        if (total) {
            entry.progress.max = job.total;
            entry.progress.value = Math.min(job.received, job.total);
        } else {
            entry.progress.removeAttribute("value");
        }
        entry.pause.hidden = !pending.has(job.phase) || job.phase === "pausing";
        entry.pause.disabled = operations.has(job.id) || job.phase === "verify";
        entry.retry.hidden = job.phase !== "paused" && job.phase !== "error";
        entry.retry.textContent = job.phase === "paused" ? "继续下载" : "重试 / 续传";
        entry.renewLine.hidden = job.phase !== "error" || job.code !== "NEW_TICKET_REQUIRED";
        if (entry.renewLine.hidden) entry.renew.checked = false;
        entry.retry.disabled = operations.has(job.id) || (!entry.renewLine.hidden && !entry.renew.checked);
    }

    function newRow(id) {
        const line = make("li", "", { className: "personal-lora-queue-row" });
        const title = make("strong");
        const phase = make("span", "", { className: "personal-lora-queue-phase" });
        const amount = make("small");
        const progress = make("progress");
        const message = make("div", "", { className: "personal-lora-queue-message" });
        const actions = make("div", "", { className: "personal-lora-queue-actions" });
        const pause = make("button", "暂停", { type: "button" });
        const retry = make("button", "重试 / 续传", { type: "button" });
        const renew = make("input", "", { type: "checkbox" });
        const renewLine = make("label", "", { className: "personal-lora-selection", hidden: true });
        renewLine.append(renew, "已核对额度，允许重新申请官网授权");
        const entry = { line, title, phase, amount, progress, message, pause, retry, renew, renewLine };
        rows.set(id, entry);
        pause.onclick = () => act(id, "pause", {});
        retry.onclick = () => {
            if (entry.job.source !== "civitai" && !auth.session) {
                auth.requireLogin();
                status.textContent = "请先登录官网，任务会保留在下载中心";
                return;
            }
            void act(id, "retry", { session: auth.session, renewTicket: renew.checked });
        };
        renew.onchange = () => renderRow(entry.job);
        actions.append(renewLine, pause, retry);
        line.append(title, phase, progress, amount, message, actions);
        return line;
    }

    function render() {
        let visible = 0;
        for (const job of items) {
            const matches = !filter.value || (filter.value === "pending" ? pending.has(job.phase) : filter.value === job.phase);
            if (matches) visible++;
            if (!rows.has(job.id)) list.append(newRow(job.id));
            rows.get(job.id).line.hidden = !matches;
            renderRow(job);
        }
        const ids = new Set(items.map((job) => job.id));
        for (const [id, row] of rows) {
            if (!ids.has(id)) {
                row.line.remove();
                rows.delete(id);
            }
        }
        for (const id of seen.keys()) if (!ids.has(id)) seen.delete(id);
        empty.hidden = visible > 0;
        empty.textContent = items.length ? "此状态下暂无任务" : "暂无下载任务";
        showLogin.hidden = Boolean(auth.session) || !auth.account.hidden;
        refreshQuota.hidden = !auth.session;
    }

    async function load() {
        if (refreshing || !dialog.open) return;
        refreshing = true;
        clearTimeout(timer);
        let next = 3500;
        try {
            const result = await websiteRequest("downloads", undefined, AbortSignal.timeout(8000));
            if (!dialog.open) return;
            items = result.jobs ?? [];
            for (const job of items) {
                const before = seen.get(job.id);
                if (before && pending.has(before) && !pending.has(job.phase)) {
                    forceQuota = true;
                    if (job.phase === "done") websiteEvents.dispatchEvent(new Event("catalog"));
                }
                seen.set(job.id, job.phase);
            }
            render();
            if (forceQuota) {
                forceQuota = false;
                void auth.refreshQuota();
            }
            next = result.active ? 1000 : 3500;
        } catch {
            if (dialog.open) status.textContent = "暂时无法读取本机下载队列，正在重新连接";
        } finally {
            refreshing = false;
            if (dialog.open) timer = setTimeout(load, next);
        }
    }

    async function act(id, action, body) {
        if (operations.has(id)) return;
        operations.add(id);
        render();
        try {
            const result = await websiteRequest("downloads/" + id + "/" + action, body);
            const index = items.findIndex((job) => job.id === id);
            if (index >= 0) items[index] = result;
            status.textContent = action === "pause" ? "已发送暂停请求" : "已加入下载队列";
            forceQuota = action === "retry";
        } catch (error) {
            status.textContent = error.message;
        } finally {
            operations.delete(id);
            render();
            void load();
        }
    }

    filter.onchange = render;
    showLogin.onclick = () => { auth.requireLogin(); render(); };
    refreshQuota.onclick = () => void auth.refreshQuota();
    auth.login.onclick = async () => {
        auth.login.disabled = true;
        try {
            await auth.signIn();
            status.textContent = "";
            await auth.refreshQuota();
        } catch (error) {
            status.textContent = error.message;
        } finally {
            auth.login.disabled = false;
            render();
        }
    };
    auth.logout.onclick = async () => {
        try {
            await auth.signOut();
            await auth.refreshQuota();
        } catch (error) {
            status.textContent = error.message;
        }
        render();
    };
    dialog.addEventListener("close", () => { clearTimeout(timer); dialog.remove(); }, { once: true });
    void load();
    void auth.refreshQuota();
}
