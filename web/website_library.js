import { make, sizeText, websiteAccount, websiteDownload, websiteRequest } from "./website_api.js";
import { catalogCard, catalogFavorites, catalogFilters } from "./website_cards.js";
import { openDownloadCenter } from "./website_download_center.js";

export function openWebsiteLibrary(onDownload, options = {}) {
    const title = "官网 LoRA 库比对";
    const dialog = make("dialog", "", { className: "personal-lora-dialog personal-lora-website personal-lora-gallery" });
    dialog.setAttribute("aria-label", title);
    const form = make("form", "", { method: "dialog" });
    const totals = make("p", "", { className: "personal-lora-library-totals", hidden: true });
    totals.setAttribute("aria-live", "polite");
    const filter = make("input", "", { type: "search", placeholder: "筛选角色或风格" });
    filter.setAttribute("aria-label", "筛选官网 LoRA");
    const scope = make("select");
    scope.setAttribute("aria-label", "按比对结果筛选");
    scope.append(new Option("本地缺少", "missing"), new Option("本地已有同版", "matched"),
        new Option("权重待核对", "unverified"), new Option("全部官网 LoRA", "all"),
        new Option("最新且缺少", "latest"));
    const scanButton = make("button", "重新比对", { type: "button" });
    const syncButton = make("button", "同步官网最新 LoRA", { type: "button", className: "personal-lora-primary" });
    const searchLine = make("div", "", { className: "personal-lora-website-line" });
    searchLine.append(filter, scope, scanButton, syncButton);
    const categories = catalogFilters(make, () => { list.scrollTop = 0; render(); });
    const selectAll = make("input", "", { type: "checkbox" });
    const selectLabel = make("label", "", { className: "personal-lora-selection", hidden: true });
    selectLabel.append(selectAll, make("span", "全选当前可下载卡片"));
    const list = make("ul", "", { className: "personal-lora-catalog-grid", hidden: true });
    list.setAttribute("aria-label", "官网 LoRA 比对卡片");

    const auth = websiteAccount();
    const { account, quota, login, logout } = auth;
    const status = make("output");
    status.setAttribute("aria-live", "polite");
    const favorites = catalogFavorites(make, categories, websiteRequest, () => {
        list.scrollTop = 0;
        if (result) for (const item of result.missing) if (!favorites.matches(item)) selected.delete(item.id);
        render();
    }, (error) => { status.textContent = error.message; }, options.onlyFavorites === true);
    const controls = make("nav");
    const download = make("button", "下载所选", { type: "button", disabled: true });
    const stop = make("button", "停止后续下载", { type: "button", hidden: true });
    const center = make("button", "下载中心", { type: "button" });
    center.onclick = openDownloadCenter;
    const close = make("button", "关闭", { type: "button" });
    close.onclick = () => dialog.close();
    controls.append(download, stop, center, logout, close);
    const progress = make("div", "", { className: "personal-lora-download-progress", hidden: true });
    form.append(make("strong", title), totals, searchLine, categories.bar, favorites.bar,
        selectLabel, list, account, quota, status, progress, controls);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    dialog.addEventListener("close", () => { favorites.dispose(); dialog.remove(); }, { once: true });

    let result;
    let visible = [];
    let busy = false;
    let downloading = false;
    let stopRequested = false;
    const selected = new Set();
    const errors = new Map();
    const renewals = new Map();
    const statusCodes = new Set(["LOGIN_REQUIRED", "DOWNLOAD_QUOTA_EXHAUSTED", "DOWNLOAD_MEMBERSHIP_REQUIRED"]);

    function syncControls() {
        download.textContent = selected.size ? "下载所选（" + selected.size + "）" : "下载所选";
        download.disabled = busy || !selected.size;
        scanButton.disabled = syncButton.disabled = filter.disabled = scope.disabled = busy;
        categories.disable(busy);
        favorites.disable(busy);
        close.disabled = downloading;
        login.disabled = logout.disabled = busy;
        selectAll.disabled = busy || !visible.length;
        const visibleSelected = visible.filter(({ id }) => selected.has(id)).length;
        selectAll.checked = visible.length > 0 && visibleSelected === visible.length;
        selectAll.indeterminate = visibleSelected > 0 && visibleSelected < visible.length;
        for (const input of list.querySelectorAll("input, button")) {
            input.disabled = busy;
            if (input.type === "checkbox" && !input.value.endsWith(":renew")) input.checked = selected.has(input.value);
        }
        stop.hidden = !downloading;
        stop.disabled = stopRequested;
    }

    function render() {
        if (!result) return;
        const { local_count, website_count, matched_count, missing, matched = [], unverified } = result;
        totals.hidden = false;
        const favoriteCounts = favorites.only ? [matched, missing, unverified].map((items) => items.filter(favorites.matches).length) : null;
        const [shownMatched, shownMissing, shownUnverified] = favoriteCounts ?? [matched_count, missing.length, unverified.length];
        totals.textContent = "本地 " + local_count + (favorites.only ? " · 官网收藏 " : " · 官网 ")
            + (favoriteCounts ? shownMatched + shownMissing + shownUnverified : website_count) +
            " · 已有官网同版 " + shownMatched + " · 缺少 " + shownMissing +
            (shownUnverified ? " · 待核对 " + shownUnverified : "");
        const term = filter.value.trim().toLocaleLowerCase();
        const groups = { missing, matched, unverified };
        const latest = scope.value === "latest";
        const scopes = scope.value === "all" ? Object.keys(groups) : [latest ? "missing" : scope.value];
        const cards = scopes.flatMap((state) => groups[state].filter((item) =>
            item.title.toLocaleLowerCase().includes(term) && categories.matches(item) && favorites.matches(item) && (!latest || item.latest))
            .map((item) => ({ item, state })));
        if (latest) cards.sort((a, b) => String(b.item.publishedAt ?? "").localeCompare(String(a.item.publishedAt ?? "")));
        visible = cards.filter(({ state }) => state === "missing").map(({ item }) => item);
        list.hidden = false;
        selectLabel.hidden = !visible.length;
        const scroll = list.scrollTop;
        const labels = { missing: "本地缺少", matched: "已有同版", unverified: "权重待核对" };
        const rows = cards.map(({ item, state }) => {
            const { id } = item;
            const row = catalogCard(make, item, {
                status: item.partial_bytes > 0 && state === "missing" ? "可续传" : labels[state],
                checked: selected.has(id),
                onSelect: state === "missing" ? (checked) => {
                    if (checked) selected.add(id);
                    else selected.delete(id);
                    syncControls();
                } : undefined,
            });
            if (item.partial_bytes > 0 && state === "missing") row.append(make("small", "已保留 " + sizeText(item.partial_bytes)));
            if (errors.has(id)) {
                const retry = make("button", "重试 / 续传", { type: "button" });
                retry.onclick = () => run(() => downloadSelected(id));
                row.append(make("small", errors.get(id), { className: "personal-lora-library-error" }), retry);
            }
            if (renewals.has(id)) {
                const renewLabel = make("label", "", { className: "personal-lora-library-error" });
                const renew = make("input", "", { type: "checkbox", value: id + ":renew", checked: renewals.get(id) });
                renew.onchange = () => renewals.set(id, renew.checked);
                renewLabel.append(renew, make("span", "已核对额度，允许重新申请此项官网票据"));
                row.append(renewLabel);
            }
            return row;
        });
        list.replaceChildren(...(rows.length ? rows : [make("li", favorites.only ? "收藏范围内没有匹配项" : "当前筛选没有匹配项")]));
        list.scrollTop = scroll;
        syncControls();
    }

    async function run(operation) {
        if (busy) return;
        busy = true;
        syncControls();
        try {
            await operation();
        } catch (error) {
            status.textContent = error.message;
            if (error.code === "LOGIN_REQUIRED") auth.requireLogin();
        } finally {
            busy = downloading = stopRequested = false;
            syncControls();
        }
    }

    async function scan(latest = false) {
        status.textContent = "正在比对官网目录和本地权重，首次扫描需读取文件校验值…";
        const fresh = await websiteRequest("library");
        const missingIds = new Set(fresh.missing.map(({ id }) => id));
        for (const id of selected) if (!missingIds.has(id)) selected.delete(id);
        for (const id of errors.keys()) if (!renewals.has(id) || !missingIds.has(id)) errors.delete(id);
        for (const id of renewals.keys()) if (!missingIds.has(id)) renewals.delete(id);
        result = fresh;
        categories.setOptions([...fresh.missing, ...(fresh.matched ?? []), ...fresh.unverified]);
        if (latest) {
            scope.value = "latest";
            const newest = new Set(fresh.missing.filter((item) => item.latest && favorites.matches(item)).map((item) => item.id));
            for (const id of selected) if (!newest.has(id)) selected.delete(id);
        }
        render();
        const count = fresh.missing.filter((item) => item.latest && favorites.matches(item)).length;
        status.textContent = latest ? "官网目录已同步 · " + (favorites.only ? "收藏作品 " : "") + count + " 个最新版本待下载"
            : fresh.missing.length ? "勾选缺少的卡片后下载，已下载片段会保留。"
            : "已核对的官网 LoRA 均在本地。";
    }

    filter.oninput = render;
    scope.onchange = () => { list.scrollTop = 0; render(); };
    filter.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
    });
    selectAll.onchange = () => {
        for (const { id } of visible) {
            if (selectAll.checked) selected.add(id);
            else selected.delete(id);
        }
        syncControls();
    };
    scanButton.onclick = () => run(scan);
    syncButton.onclick = () => run(() => scan(true));
    login.onclick = () => run(async () => {
        await auth.signIn();
        status.textContent = "已登录官网，可下载勾选的 LoRA。";
        await auth.refreshQuota();
    });
    logout.onclick = () => run(async () => {
        await auth.signOut();
        status.textContent = "已退出官网登录。";
        await auth.refreshQuota();
    });
    stop.onclick = () => {
        stopRequested = true;
        status.textContent = "已开始的下载处理结束后停止。";
        syncControls();
    };
    dialog.addEventListener("cancel", (event) => {
        if (downloading) {
            event.preventDefault();
            stop.click();
        }
    });
    form.addEventListener("submit", (event) => event.preventDefault());
    async function downloadSelected(onlyId) {
        if (onlyId) selected.add(onlyId);
        if (!auth.session) {
            auth.requireLogin();
            status.textContent = "请先登录官网，勾选的 LoRA 已保留。";
            return;
        }
        downloading = true;
        syncControls();
        const queue = result.missing.filter(({ id }) => onlyId ? id === onlyId : selected.has(id));
        const session = auth.session;
        const attempted = new Set();
        const active = new Set();
        let completed = 0;
        let reason = "";
        let failed = 0;
        let paused = 0;

        async function downloadNext() {
            while (!stopRequested && !reason) {
                const item = queue.find(({ id, sha256 }) => selected.has(id) && !attempted.has(id) && !active.has(sha256));
                if (!item) return;
                attempted.add(item.id);
                active.add(item.sha256);
                status.textContent = "已完成 " + completed + " 项 · 正在处理所选 LoRA";
                errors.delete(item.id);
                try {
                    const renewTicket = renewals.get(item.id) === true;
                    if (renewTicket) renewals.set(item.id, false);
                    const receipt = await websiteDownload("library/download", {
                        id: item.id, sha256: item.sha256, session, download: true, renewTicket,
                    }, progress, item.title);
                    const available = result.missing.filter(({ sha256 }) => sha256 === item.sha256);
                    result.matched_count += available.length;
                    (result.matched ??= []).push(...available);
                    if (!receipt.reused) result.local_count++;
                    result.missing = result.missing.filter(({ sha256 }) => sha256 !== item.sha256);
                    for (const { id } of available) {
                        selected.delete(id);
                        errors.delete(id);
                        renewals.delete(id);
                    }
                    completed++;
                } catch (error) {
                    if (error.code === "DOWNLOAD_PAUSED") {
                        paused++;
                        selected.delete(item.id);
                        continue;
                    }
                    failed++;
                    errors.set(item.id, error.message);
                    if (error.code === "NEW_TICKET_REQUIRED") renewals.set(item.id, false);
                    if (statusCodes.has(error.code)) {
                        reason = error.message;
                        if (error.code === "LOGIN_REQUIRED") auth.requireLogin();
                    }
                } finally {
                    active.delete(item.sha256);
                    render();
                }
            }
        }

        await Promise.all([downloadNext(), downloadNext()]);
        if (completed) onDownload();
        render();
        const earlier = Math.max(0, errors.size - failed);
        status.textContent = "本次完成 " + completed + " 项 · 失败 " + failed + " 项" +
            (paused ? " · " + paused + " 项已暂停，可在下载中心继续" : "") +
            (earlier ? " · 此前失败待重试 " + earlier + " 项" : "") +
            (stopRequested ? " · 已停止后续下载" : "") + (reason ? " · " + reason : "");
        void auth.refreshQuota();
    }
    download.onclick = () => run(() => downloadSelected());
    void auth.refreshQuota();
    void run(async () => {
        await favorites.load();
        await scan(options.latest === true);
    });
}
