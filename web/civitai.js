import { catalogCard } from "./website_cards.js";
import { make, sizeText, websiteDownload, websiteRequest } from "./website_api.js";
import { openDownloadCenter } from "./website_download_center.js";

const accessLabels = {
    public: "免登录可下载",
    key: "需要 API Key",
    restricted: "需要账号权限",
    unavailable: "暂无可下载文件",
    pending: "正在检查权限",
    unknown: "权限待确认",
};

export function openCivitai(slots, currentSlot, onImport) {
    const path = "civitai/";
    const dialog = make("dialog", "", {
        className: "personal-lora-dialog personal-lora-website personal-lora-gallery personal-lora-civitai",
    });
    dialog.setAttribute("aria-label", "Civitai LoRA 搜索");
    const form = make("form");
    const header = make("header", "", { className: "personal-lora-civitai-header" });
    const close = make("button", "关闭", { type: "button" });
    close.onclick = () => dialog.close();
    header.append(make("strong", "Civitai LoRA"), close);

    const browse = make("section", "", { className: "personal-lora-civitai-pane" });
    const query = make("input", "", { type: "search", placeholder: "搜索角色、画风或 LoRA 名称", maxLength: 160 });
    query.setAttribute("aria-label", "搜索 Civitai LoRA");
    const base = make("input", "", { placeholder: "底模，如 Anima 或 SDXL 1.0", maxLength: 80 });
    base.setAttribute("aria-label", "Civitai 底模");
    base.setAttribute("list", "personal-lora-civitai-bases");
    const bases = make("datalist", "", { id: "personal-lora-civitai-bases" });
    for (const item of ["Anima", "Krea 2", "ZImageTurbo", "Illustrious", "Pony", "SDXL 1.0", "SD 1.5", "Flux.1 D"]) {
        bases.append(new Option(item, item));
    }
    const search = make("button", "搜索");
    const searchLine = make("div", "", { className: "personal-lora-website-line" });
    searchLine.append(query, base, search, bases);
    const mature = make("input", "", { type: "checkbox" });
    const rating = make("label", "", { className: "personal-lora-selection" });
    rating.append(mature, "包含成人分级");
    const anonymous = make("input", "", { type: "checkbox" });
    const anonymousLabel = make("label", "", { className: "personal-lora-selection" });
    anonymousLabel.append(anonymous, "只看免登录可下载");
    const filtersBar = make("div", "", { className: "personal-lora-civitai-filters" });
    filtersBar.append(anonymousLabel, rating);
    const list = make("ul", "", { className: "personal-lora-catalog-grid", hidden: true });
    list.setAttribute("aria-label", "Civitai LoRA 封面卡片");
    const more = make("button", "加载更多", { type: "button", hidden: true });
    browse.append(searchLine, filtersBar, list, more);

    const detail = make("section", "", { className: "personal-lora-civitai-pane", hidden: true });
    const back = make("button", "返回搜索结果", { type: "button" });
    const detailTitle = make("strong");
    const original = make("a", "在 Civitai.red 查看 ↗", { target: "_blank", rel: "noopener noreferrer" });
    const detailHeader = make("nav");
    detailHeader.append(back, detailTitle, original);
    const versions = make("select");
    versions.setAttribute("aria-label", "Civitai LoRA 版本");
    const versionMeta = make("small");
    const gallery = make("div", "", { className: "personal-lora-civitai-examples" });
    gallery.setAttribute("aria-label", "所选版本的示例图");
    const trigger = make("input", "", {
        readOnly: true, placeholder: "此版本暂无触发词", className: "personal-lora-civitai-trigger",
    });
    trigger.setAttribute("aria-label", "Civitai 触发词");
    const slot = make("select");
    slot.setAttribute("aria-label", "下载目标槽位");
    slots.forEach((item, index) => slot.append(new Option("槽位 " + (index + 1) + (item.name ? " · " + item.name : ""), index)));
    if (!slots.length) slot.append(new Option("新增槽位", "-1"));
    slot.value = String(currentSlot);
    const download = make("button", "下载并加入槽位", {
        type: "button", disabled: true, className: "personal-lora-primary",
    });
    const center = make("button", "下载中心", { type: "button" });
    center.onclick = () => openDownloadCenter();
    const actions = make("nav");
    actions.append(slot, download, center);
    detail.append(detailHeader, versions, versionMeta, gallery, trigger, actions);

    const keys = make("details", "", { className: "personal-lora-civitai-key" });
    const key = make("input", "", { type: "password", placeholder: "Civitai API Key", autocomplete: "off" });
    key.setAttribute("aria-label", "Civitai API Key");
    const authorize = make("button", "使用密钥", { type: "button" });
    const clearKey = make("button", "清除", { type: "button" });
    const keyControls = make("nav", "", { className: "personal-lora-website-line" });
    keyControls.append(key, authorize, clearKey);
    const keyHelp = make("details", "", { className: "personal-lora-civitai-key-help" });
    const accountLink = make("a", "打开 Civitai 账户安全设置 ↗", {
        href: "https://civitai.com/user/account/security", target: "_blank", rel: "noopener noreferrer",
    });
    const steps = make("ol");
    const openAccount = make("li", "在浏览器登录后，");
    openAccount.append(accountLink, "。在「Security & Apps」中找到「API Keys」，点「Add API key」。");
    steps.append(openAccount,
        make("li", "名称可填「黑曜 LoRA」。如果有「Permission preset」，选「Read Only（只读）」。点「Save」并复制完整密钥，密钥只显示一次。"),
        make("li", "把密钥粘贴到上方的「Civitai API Key」，点「使用密钥」。然后回到所选版本，点「下载并加入槽位」或「下载并切换槽位」。"));
    const keyNote = make("small", "标为「免登录可下载」的版本可直接下载。重启 ComfyUI 后需重新填入密钥，也可点「清除」移除本次设置。");
    keyHelp.append(make("summary", "如何获取和使用 API Key"), steps, keyNote);
    keys.append(make("summary", "Civitai 下载授权"), keyControls, keyHelp);
    const status = make("output");
    status.setAttribute("aria-live", "polite");
    const progress = make("div", "", { className: "personal-lora-download-progress", hidden: true });
    form.append(header, browse, detail, keys, status, progress);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    query.focus();

    let searchRequest;
    let detailRequest;
    let filters;
    let cursor;
    let currentModel;
    let downloading = false;
    let returnFocus;
    const cardIds = new Set();
    dialog.addEventListener("close", () => {
        searchRequest?.abort();
        detailRequest?.abort();
        dialog.remove();
    }, { once: true });

    async function searchCatalog(append = false) {
        if (append && !cursor) return;
        searchRequest?.abort();
        const work = searchRequest = new AbortController();
        if (!append) {
            cardIds.clear();
            list.replaceChildren();
            list.hidden = true;
            more.hidden = true;
            filters = { q: query.value.trim(), base: base.value.trim(), mature: String(mature.checked),
                anonymous: String(anonymous.checked) };
            cursor = "";
        }
        const params = new URLSearchParams({ ...filters, cursor: append ? cursor : "" });
        more.disabled = true;
        status.textContent = filters.anonymous === "true" ? "正在核对本页的免登录下载权限…" : "正在查询 Civitai…";
        try {
            const result = await websiteRequest(path + "search?" + params, undefined, work.signal);
            if (work.signal.aborted) return;
            for (const item of result.items) {
                if (cardIds.has(item.id)) continue;
                cardIds.add(item.id);
                list.append(catalogCard(make, item, {
                    metadata: [item.base, item.author, item.anonymousVersion ? accessLabels.public : ""]
                        .filter(Boolean).join(" · "),
                    onOpen: (event) => openDetail(item, event.currentTarget),
                }));
            }
            cursor = result.cursor || "";
            list.hidden = !list.childElementCount;
            more.hidden = !cursor;
            if (filters.anonymous === "true" && !result.items.length) {
                status.textContent = cursor ? "本页没有确认可免登录下载的 LoRA，可加载更多"
                    : "没有找到确认可免登录下载的 LoRA";
            } else {
                status.textContent = cardIds.size ? "" : "没有找到符合条件的 LoRA";
            }
        } catch (error) {
            if (!work.signal.aborted) status.textContent = error.message;
        } finally {
            if (searchRequest === work) more.disabled = false;
        }
    }

    const selectedVersion = () => currentModel?.versions[versions.selectedIndex];
    const optionText = (version) => [version.title, version.base, accessLabels[version.access]]
        .filter(Boolean).join(" · ");
    const needsKey = (version) => (version?.access === "key" || version?.access === "restricted")
        && !currentModel?.hasKey;

    function showAccess() {
        const version = selectedVersion();
        versionMeta.textContent = version
            ? [version.base, version.file, version.bytes ? sizeText(version.bytes) : "", accessLabels[version.access]]
                .filter(Boolean).join(" · ")
            : "此模型暂无可用版本";
        download.disabled = downloading || !version?.sha256 || ["pending", "unavailable"].includes(version?.access);
        download.textContent = needsKey(version) ? "设置 API Key"
            : slots[Number(slot.value)]?.name ? "下载并切换槽位" : "下载并加入槽位";
    }

    function showVersion() {
        const version = selectedVersion();
        const preview = (version?.images || []).map((url, index) => {
            const link = make("a", "", { href: url, target: "_blank", rel: "noopener noreferrer" });
            link.setAttribute("aria-label", "放大示例图 " + (index + 1));
            const image = make("img", "", {
                src: url.replace(/\/width=\d+\//, "/width=384/"), alt: "示例图 " + (index + 1),
                loading: "lazy", decoding: "async", referrerPolicy: "no-referrer",
            });
            image.addEventListener("error", () => link.replaceChildren(make("small", "示例图加载失败")), { once: true });
            link.append(image);
            return link;
        });
        gallery.replaceChildren(...(preview.length ? preview : [make("small", "此版本暂无可预览的示例图")]));
        trigger.value = version?.prompt || "";
        showAccess();
    }

    async function checkAccess(model, signal) {
        const first = selectedVersion();
        const pending = [first, ...model.versions.filter((version) => version !== first)]
            .filter((version) => version?.fileId);
        let size = 1;
        while (pending.length && !signal.aborted) {
            const batch = pending.splice(0, size);
            size = 12;
            let statuses;
            try {
                const result = await websiteRequest(path + "access", {
                    versions: batch.map(({ id, fileId }) => ({ id, fileId })),
                }, signal);
                statuses = result.versions;
            } catch {
                if (signal.aborted) return;
            }
            if (signal.aborted || currentModel !== model) return;
            for (const version of batch) {
                version.access = statuses?.[version.id] ?? "unknown";
                versions.options[model.versions.indexOf(version)].textContent = optionText(version);
            }
            showAccess();
        }
    }

    async function openDetail(item, card) {
        detailRequest?.abort();
        const work = detailRequest = new AbortController();
        returnFocus = card;
        browse.hidden = true;
        detail.hidden = false;
        currentModel = undefined;
        detailTitle.textContent = item.title;
        original.href = "https://civitai.red/models/" + item.id;
        versions.replaceChildren();
        versions.disabled = true;
        showVersion();
        back.focus();
        status.textContent = "正在读取版本和示例图…";
        try {
            const result = await websiteRequest(path + "model/" + item.id + "?" + new URLSearchParams({
                mature: filters.mature,
            }), undefined, work.signal);
            if (work.signal.aborted) return;
            currentModel = result;
            for (const version of result.versions) {
                version.access = version.fileId ? "pending" : "unavailable";
                versions.append(new Option(optionText(version), version.id));
            }
            let index = result.versions.findIndex((version) => version.id === item.anonymousVersion);
            if (index < 0) index = result.versions.findIndex((version) => !filters.base || version.base === filters.base);
            if (index >= 0) versions.selectedIndex = index;
            versions.disabled = !result.versions.length;
            showVersion();
            status.textContent = "";
            void checkAccess(result, work.signal);
        } catch (error) {
            if (!work.signal.aborted) status.textContent = error.message;
        }
    }

    back.onclick = () => {
        detailRequest?.abort();
        detail.hidden = true;
        browse.hidden = false;
        status.textContent = "";
        returnFocus?.focus();
    };
    form.onsubmit = (event) => {
        event.preventDefault();
        if (!browse.hidden) void searchCatalog();
    };
    more.onclick = () => searchCatalog(true);
    mature.onchange = () => searchCatalog();
    anonymous.onchange = () => searchCatalog();
    versions.onchange = () => {
        status.textContent = "";
        showVersion();
    };
    slot.onchange = showAccess;

    async function saveKey(value) {
        authorize.disabled = clearKey.disabled = true;
        try {
            const result = await websiteRequest(path + "key", { key: value });
            if (currentModel) currentModel.hasKey = result.configured;
            showAccess();
            status.textContent = result.configured ? "已为本次 ComfyUI 会话设置密钥" : "已清除 Civitai 密钥";
            if (result.configured) keys.open = false;
        } catch (error) {
            status.textContent = error.message;
        } finally {
            key.value = "";
            authorize.disabled = clearKey.disabled = false;
        }
    }
    authorize.onclick = () => {
        if (key.value.trim()) void saveKey(key.value.trim());
    };
    clearKey.onclick = () => saveKey("");
    key.onkeydown = (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            authorize.click();
        }
    };

    download.onclick = async () => {
        const version = selectedVersion();
        if (!version?.sha256 || downloading) return;
        if (needsKey(version)) {
            keys.open = true;
            key.focus();
            status.textContent = version.access === "restricted" ? "请使用有此版本下载权限的账号密钥"
                : "此版本需要 Civitai API Key";
            return;
        }
        const index = Number(slot.value);
        downloading = true;
        slot.disabled = versions.disabled = back.disabled = download.disabled = true;
        status.textContent = "正在下载并校验权重…";
        try {
            const result = await websiteDownload(path + "download", {
                id: version.id, sha256: version.sha256, download: true,
            }, progress, currentModel.title + " · " + version.title + " · Civitai");
            onImport(result, slots[index]);
            if (dialog.open) dialog.close();
        } catch (error) {
            if (!dialog.open) return;
            status.textContent = error.message;
            if (error.code === "CIVITAI_AUTH_REQUIRED") {
                if (version.access === "public" || version.access === "unknown") {
                    version.access = "key";
                    versions.options[versions.selectedIndex].textContent = optionText(version);
                }
                keys.open = true;
                key.focus();
            }
        } finally {
            downloading = false;
            slot.disabled = versions.disabled = back.disabled = false;
            showAccess();
        }
    };
    void searchCatalog();
}
