import { websiteEvents } from "./website_api.js";

export function catalogCard(make, item, { checked, onSelect, onDetails, onOpen, metadata, status } = {}) {
    const card = make("li", "", { className: "personal-lora-catalog-card" });
    const trigger = make(onOpen ? "button" : onSelect ? "label" : "div", "",
        { className: "personal-lora-catalog-cover" });
    if (onOpen) {
        trigger.type = "button";
        trigger.setAttribute("aria-label", "查看 " + item.title);
        trigger.onclick = onOpen;
        if (!item.poster) trigger.textContent = "暂无封面";
    }
    if (item.poster) {
        const image = make("img", "", { alt: "", loading: "lazy", decoding: "async", referrerPolicy: "no-referrer" });
        image.addEventListener("error", () => {
            image.remove();
            if (onOpen) trigger.textContent = "暂无封面";
        }, { once: true });
        image.src = item.poster;
        trigger.append(image);
    }
    if (onSelect) {
        const input = make("input", "", { type: "checkbox", value: item.id, checked });
        input.setAttribute("aria-label", "选择 " + item.title);
        input.onchange = () => onSelect(input.checked);
        trigger.append(input);
    }
    if (status) trigger.append(make("span", status, { className: "personal-lora-catalog-state" }));
    const title = make("strong", item.title);
    title.title = item.title;
    const meta = metadata ?? [item.version, item.bytes > 0 ? (item.bytes / 1024 ** 2).toFixed(1) + " MiB" : ""]
        .filter(Boolean).join(" · ");
    card.append(trigger, title);
    if (meta) card.append(make("small", meta));
    if (onDetails) {
        const details = make("button", "预览触发词", { type: "button", className: "personal-lora-catalog-detail" });
        details.setAttribute("aria-label", "预览 " + item.title + " 的触发词");
        details.onclick = onDetails;
        card.append(details);
    }
    return card;
}

export function catalogFilters(make, onChange) {
    const definitions = [["work", "全部作品"], ["kind", "全部类型"], ["base", "全部底模"]];
    const bar = make("div", "", { className: "personal-lora-catalog-filters" });
    const choices = definitions.map(([field, label]) => {
        const select = make("select");
        select.setAttribute("aria-label", label);
        select.append(new Option(label, ""));
        select.onchange = onChange;
        bar.append(select);
        return { field, label, select };
    });

    function setOptions(items) {
        for (const { field, label, select } of choices) {
            const previous = select.value;
            const options = Array.from(new Set(items.map((item) => item[field]).filter(Boolean)))
                .sort((a, b) => a.localeCompare(b, "zh-CN"));
            select.replaceChildren(new Option(label, ""), ...options.map((option) => new Option(option, option)));
            if (options.includes(previous)) select.value = previous;
        }
    }

    return { bar, setOptions, work: () => choices[0].select.value,
        matches: (item) => choices.every(({ field, select }) => (
        !select.value || item[field] === select.value
    )), disable: (disabled) => choices.forEach(({ select }) => { select.disabled = disabled; }) };
}

export function catalogFavorites(make, filters, request, onChange, onError, onlyFavorites = false) {
    const bar = make("div", "", { className: "personal-lora-favorite-tools" });
    const only = make("input", "", { type: "checkbox", checked: onlyFavorites });
    const label = make("label", "", { className: "personal-lora-selection" });
    label.append(only, "只看收藏作品");
    const toggle = make("button", "收藏作品", { type: "button", disabled: true });
    bar.append(label, toggle);
    let works = new Set();
    let ready = false;
    let busy = false;
    let locked = false;

    function apply(worksList) {
        works = new Set(worksList);
        ready = true;
        onChange();
        render();
    }

    const onFavorites = (event) => apply(event.detail);
    websiteEvents.addEventListener("favorites", onFavorites);

    function render() {
        const work = filters.work();
        const valid = work && work !== "未注明";
        toggle.textContent = valid ? (works.has(work) ? "取消收藏《" : "收藏《") + work + "》" : "收藏作品";
        toggle.title = valid ? "" : "先在作品筛选中选一个作品";
        toggle.disabled = !ready || !valid || busy || locked;
        only.disabled = !ready || locked;
    }

    async function load() {
        try {
            const result = await request("favorites");
            apply(result.works);
        } catch (error) {
            onError(error);
        } finally {
            render();
        }
    }

    toggle.onclick = async () => {
        const work = filters.work();
        busy = true;
        render();
        try {
            const result = await request("favorites", { work, favorited: !works.has(work) });
            websiteEvents.dispatchEvent(new CustomEvent("favorites", { detail: result.works }));
        } catch (error) {
            onError(error);
        } finally {
            busy = false;
            render();
        }
    };
    only.onchange = onChange;

    return {
        bar, load, render,
        dispose: () => websiteEvents.removeEventListener("favorites", onFavorites),
        get only() { return only.checked; },
        matches: (item) => !only.checked || works.has(item.work),
        disable: (disabled) => { locked = disabled; render(); },
    };
}
