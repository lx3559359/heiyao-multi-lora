import { make, sizeText, websiteAccount, websiteDownload, websiteRequest } from "./website_api.js";
import { catalogCard, catalogFavorites, catalogFilters } from "./website_cards.js";
import { openDownloadCenter } from "./website_download_center.js";

const downloadLimits = new Set(["DOWNLOAD_QUOTA_EXHAUSTED", "DOWNLOAD_MEMBERSHIP_REQUIRED"]);

export function openWebsiteCatalog(onComplete, showMembership) {
    const title = "官网 LoRA 导入";
    const dialog = make("dialog", "", { className: "personal-lora-dialog personal-lora-website personal-lora-gallery" });
    dialog.setAttribute("aria-label", title);
    const form = make("form", "", { method: "dialog" });
    const searchLine = make("div", "", { className: "personal-lora-website-line" });
    const query = make("input", "", { type: "search", placeholder: "搜索角色、风格，或粘贴官网 LoRA 链接" });
    query.setAttribute("aria-label", "搜索角色、风格或官网 LoRA 链接");
    const search = make("button", "搜索", { type: "button" });
    searchLine.append(query, search);
    const categories = catalogFilters(make, () => { list.scrollTop = 0; render(); });
    const selectAll = make("input", "", { type: "checkbox" });
    const selectLabel = make("label", "", { className: "personal-lora-selection" });
    selectLabel.append(selectAll, make("span", "全选当前结果"));
    const list = make("ul", "", { className: "personal-lora-catalog-grid", hidden: true });
    list.setAttribute("aria-label", "官网 LoRA 卡片");
    const details = make("section", "", { className: "personal-lora-catalog-preview", hidden: true });
    const detailTitle = make("strong");
    const detailNote = make("small");
    const mode = make("select");
    mode.setAttribute("aria-label", "预览触发词档位");
    mode.append(new Option("简短触发词", "short"), new Option("完整头部特征触发词", "head"));
    const prompt = make("textarea", "", { readOnly: true });
    prompt.setAttribute("aria-label", "官网触发提示词预览");
    details.append(detailTitle, detailNote, mode, prompt);
    const importMode = make("select");
    importMode.setAttribute("aria-label", "新槽位触发词档位");
    importMode.append(new Option("导入简短档", "short"), new Option("导入头部档", "head"));
    const auth = websiteAccount(showMembership);
    const status = make("output");
    status.setAttribute("aria-live", "polite");
    const favorites = catalogFavorites(make, categories, websiteRequest, () => {
        for (const [id, item] of selected) if (!favorites.matches(item)) selected.delete(id);
        list.scrollTop = 0;
        render();
    }, (error) => { status.textContent = error.message; });
    const progress = make("div", "", { className: "personal-lora-download-progress", hidden: true });
    const controls = make("nav");
    const download = make("button", "下载所选", { type: "button" });
    const add = make("button", "下载并导入所选", { type: "button" });
    const stop = make("button", "停止后续下载", { type: "button", hidden: true });
    const close = make("button", "关闭", { type: "button" });
    close.onclick = () => dialog.close();
    const center = make("button", "下载中心", { type: "button" });
    center.onclick = openDownloadCenter;
    controls.append(importMode, download, add, stop, center, auth.logout, close);
    form.append(make("strong", title), searchLine, categories.bar, favorites.bar, selectLabel, list, details,
        auth.account, auth.quota, status, progress, controls);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    dialog.addEventListener("close", () => { favorites.dispose(); dialog.remove(); }, { once: true });

    let results = [];
    let items = [];
    let activeDetail;
    let busy = false;
    let downloading = false;
    let stopRequested = false;
    const selected = new Map();
    const errors = new Map();
    const renewals = new Map();
    const completed = new Map();

    function syncControls() {
        const count = selected.size ? "（" + selected.size + "）" : "";
        download.textContent = "下载所选" + count;
        add.textContent = "下载并导入所选" + count;
        add.disabled = download.disabled = busy || !selected.size;
        search.disabled = query.disabled = importMode.disabled = auth.login.disabled = auth.logout.disabled = busy;
        categories.disable(busy);
        favorites.disable(busy);
        const visibleSelected = items.filter(({ id }) => selected.has(id)).length;
        selectLabel.hidden = !items.length;
        selectAll.disabled = busy || !items.length;
        selectAll.checked = items.length > 0 && visibleSelected === items.length;
        selectAll.indeterminate = visibleSelected > 0 && visibleSelected < items.length;
        close.disabled = downloading;
        stop.hidden = !downloading;
        stop.disabled = stopRequested;
        for (const input of list.querySelectorAll("input, button")) {
            input.disabled = busy;
            if (input.type === "checkbox" && !input.value.endsWith(":renew")) input.checked = selected.has(input.value);
        }
    }

    function render() {
        items = results.filter((item) => categories.matches(item) && favorites.matches(item));
        const scroll = list.scrollTop;
        list.hidden = !items.length;
        list.replaceChildren(...items.map((item) => {
            const card = catalogCard(make, item, {
                onSelect(checked) {
                    if (checked) selected.set(item.id, item);
                    else selected.delete(item.id);
                    syncControls();
                },
                onDetails: () => run(() => showDetail(item)),
                checked: selected.has(item.id),
                status: completed.get(item.id),
            });
            if (errors.has(item.id)) {
                const retry = make("button", "重试 / 续传", { type: "button" });
                retry.onclick = () => run(() => transfer(errors.get(item.id).addToSlots, item));
                card.append(make("small", errors.get(item.id).message, { className: "personal-lora-library-error" }), retry);
            }
            if (renewals.has(item.id)) {
                const label = make("label", "", { className: "personal-lora-library-error" });
                const input = make("input", "", { type: "checkbox", value: item.id + ":renew", checked: renewals.get(item.id) });
                input.onchange = () => renewals.set(item.id, input.checked);
                label.append(input, "已核对额度，重新申请票据");
                card.append(label);
            }
            return card;
        }));
        list.scrollTop = scroll;
        syncControls();
    }

    async function run(action) {
        if (busy) return;
        busy = true;
        syncControls();
        try {
            await action();
        } catch (error) {
            status.textContent = error.message;
            if (error.code === "LOGIN_REQUIRED") auth.requireLogin();
        } finally {
            busy = downloading = stopRequested = false;
            syncControls();
        }
    }

    mode.onchange = () => {
        const value = mode.value === "head" ? activeDetail?.head_prompt : activeDetail?.prompt;
        prompt.value = value || "官网暂无此档触发词";
    };
    async function showDetail(item) {
        status.textContent = "正在核对官网版本和本地权重…";
        details.hidden = true;
        activeDetail = await websiteRequest("role/" + encodeURIComponent(item.id));
        detailTitle.textContent = activeDetail.title;
        detailNote.textContent = [activeDetail.version, (activeDetail.bytes / 1024 ** 2).toFixed(1) + " MiB",
            activeDetail.local ? "本地已有同版" : activeDetail.available ? "官网可下载" : "官网暂无直连",
            activeDetail.partial_bytes ? "可续传 " + sizeText(activeDetail.partial_bytes) : ""].filter(Boolean).join(" · ");
        mode.hidden = !activeDetail.head_prompt;
        mode.value = "short";
        mode.onchange();
        details.hidden = false;
        status.textContent = "";
    }

    async function searchCatalog() {
        status.textContent = "正在搜索官网 LoRA…";
        details.hidden = true;
        const result = await websiteRequest("search?" + new URLSearchParams({ q: query.value.trim() }));
        results = result.items;
        categories.setOptions(results);
        for (const item of results) if (selected.has(item.id)) selected.set(item.id, item);
        list.scrollTop = 0;
        render();
        status.textContent = items.length ? "找到 " + items.length + " 条 LoRA" : "没有找到对应 LoRA";
    }
    search.onclick = () => run(searchCatalog);
    query.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            search.click();
        }
    });
    selectAll.onchange = () => {
        for (const item of items) {
            if (selectAll.checked) selected.set(item.id, item);
            else selected.delete(item.id);
        }
        syncControls();
    };
    auth.login.onclick = () => run(async () => {
        await auth.signIn();
        status.textContent = "已登录黑曜官网";
        await auth.refreshQuota();
    });
    auth.logout.onclick = () => run(async () => {
        await auth.signOut();
        status.textContent = "已退出官网登录";
        await auth.refreshQuota();
    });
    stop.onclick = () => {
        stopRequested = true;
        status.textContent = "当前下载结束后停止";
        syncControls();
    };
    dialog.addEventListener("cancel", (event) => {
        if (downloading) {
            event.preventDefault();
            stop.click();
        }
    });
    form.addEventListener("submit", (event) => event.preventDefault());

    async function transfer(addToSlots, onlyItem) {
        if (onlyItem) selected.set(onlyItem.id, onlyItem);
        downloading = true;
        syncControls();
        const imported = new Map();
        const queue = onlyItem ? [onlyItem] : Array.from(selected.values());
        let completedCount = 0;
        let failed = 0;
        let paused = 0;
        let reason = "";
        for (const item of queue) {
            if (stopRequested) break;
            status.textContent = "已完成 " + completedCount + " 项 · 正在处理 " + item.title;
            const renewTicket = renewals.get(item.id) === true;
            if (renewTicket) renewals.set(item.id, false);
            try {
                const result = await websiteDownload("import", {
                    id: item.id, session: auth.session, download: true, renewTicket,
                }, progress, item.title);
                imported.set(result.name, { ...result, prompt_mode: importMode.value });
                completed.set(item.id, addToSlots ? "已导入" : "本地已有");
                selected.delete(item.id);
                errors.delete(item.id);
                renewals.delete(item.id);
                completedCount++;
            } catch (error) {
                if (error.code === "DOWNLOAD_PAUSED") {
                    paused++;
                    selected.delete(item.id);
                    completed.set(item.id, "已暂停");
                    continue;
                }
                failed++;
                errors.set(item.id, { message: error.message, addToSlots });
                if (error.code === "NEW_TICKET_REQUIRED") renewals.set(item.id, false);
                if (error.code === "LOGIN_REQUIRED") {
                    auth.requireLogin();
                    reason = "登录后可继续下载所选权重";
                }
                if (downloadLimits.has(error.code)) {
                    reason = error.message;
                    break;
                }
            }
        }
        if (imported.size) onComplete(Array.from(imported.values()), addToSlots);
        render();
        status.textContent = "完成 " + completedCount + " 项 · 失败 " + failed + " 项"
            + (paused ? " · " + paused + " 项已暂停，可在下载中心继续" : "")
            + (stopRequested ? " · 已停止后续下载" : "") + (reason ? " · " + reason : "");
        void auth.refreshQuota();
    }
    download.onclick = () => run(() => transfer(false));
    add.onclick = () => run(() => transfer(true));
    void auth.refreshQuota();
    void favorites.load();
    void run(searchCatalog);
}
