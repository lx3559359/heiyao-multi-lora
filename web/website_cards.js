export function catalogCard(make, item, { checked, onSelect, onDetails, status } = {}) {
    const card = make("li", "", { className: "personal-lora-catalog-card" });
    const trigger = make(onSelect ? "label" : "div", "", { className: "personal-lora-catalog-cover" });
    if (item.poster) {
        const image = make("img", "", { alt: "", loading: "lazy", decoding: "async", referrerPolicy: "no-referrer" });
        image.addEventListener("error", () => image.remove(), { once: true });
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
    const meta = [item.version, item.bytes > 0 ? (item.bytes / 1024 ** 2).toFixed(1) + " MiB" : ""]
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

    return { bar, setOptions, matches: (item) => choices.every(({ field, select }) => (
        !select.value || item[field] === select.value
    )), disable: (disabled) => choices.forEach(({ select }) => { select.disabled = disabled; }) };
}
