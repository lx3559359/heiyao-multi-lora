import { make, websiteEvents, websiteRequest } from "./website_api.js";

export function openFavoriteWorks(onSync) {
    const dialog = make("dialog", "", { className: "personal-lora-dialog personal-lora-website personal-lora-gallery" });
    dialog.setAttribute("aria-label", "作品收藏");
    const form = make("form");
    form.addEventListener("submit", (event) => event.preventDefault());
    const controls = make("div", "", { className: "personal-lora-website-line" });
    const choose = make("select");
    choose.setAttribute("aria-label", "官网作品");
    choose.append(new Option("选择官网作品", ""));
    const add = make("button", "收藏作品", { type: "button", disabled: true });
    controls.append(choose, add);
    const list = make("ul", "", { className: "personal-lora-queue-list" });
    list.setAttribute("aria-label", "已收藏作品");
    const empty = make("p", "还没有收藏作品", { className: "personal-lora-empty" });
    const status = make("output", "正在读取官网作品…");
    status.setAttribute("aria-live", "polite");
    const actions = make("nav");
    const sync = make("button", "同步收藏作品", { type: "button", disabled: true });
    const close = make("button", "关闭作品收藏", { type: "button" });
    actions.append(sync, close);
    form.append(make("strong", "作品收藏"), controls, list, empty, status, actions);
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();

    let works = [];
    let busy = true;

    function render() {
        choose.disabled = busy;
        add.disabled = busy || !choose.value || works.includes(choose.value);
        sync.disabled = busy || !works.length;
        empty.hidden = Boolean(works.length);
        list.replaceChildren(...works.map((work) => {
            const row = make("li", "", { className: "personal-lora-queue-row" });
            const remove = make("button", "取消收藏", { type: "button", disabled: busy });
            remove.setAttribute("aria-label", "取消收藏《" + work + "》");
            remove.onclick = () => change(work, false);
            row.append(make("strong", "《" + work + "》"), remove);
            return row;
        }));
    }

    async function change(work, favorited) {
        busy = true;
        render();
        try {
            const result = await websiteRequest("favorites", { work, favorited });
            works = result.works;
            websiteEvents.dispatchEvent(new CustomEvent("favorites", { detail: works }));
            status.textContent = (favorited ? "已收藏《" : "已取消收藏《") + work + "》";
        } catch (error) {
            status.textContent = error.message;
        } finally {
            busy = false;
            render();
        }
    }

    const updateFromAnotherWindow = (event) => {
        works = event.detail;
        render();
    };
    websiteEvents.addEventListener("favorites", updateFromAnotherWindow);
    dialog.addEventListener("close", () => {
        websiteEvents.removeEventListener("favorites", updateFromAnotherWindow);
        dialog.remove();
    }, { once: true });

    choose.onchange = render;
    add.onclick = () => change(choose.value, true);
    close.onclick = () => dialog.close();
    sync.onclick = () => { dialog.close(); onSync(); };
    void Promise.allSettled([websiteRequest("favorites"), websiteRequest("search")]).then(([saved, catalog]) => {
        if (!dialog.open) return;
        if (saved.status === "fulfilled") works = saved.value.works;
        if (catalog.status === "fulfilled") {
            const names = new Set(catalog.value.items.map((item) => item.work).filter((work) => work && work !== "未注明"));
            choose.append(...Array.from(names).sort((a, b) => a.localeCompare(b, "zh-CN")).map((work) => new Option(work, work)));
        }
        status.textContent = [saved, catalog].filter((result) => result.status === "rejected")
            .map((result) => result.reason.message).join(" · ");
        busy = false;
        render();
    });
}
