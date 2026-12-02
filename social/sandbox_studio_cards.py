"""Structured Pillow templates shared by the Linux and development runtimes."""
import inspect
import math

from social.sandbox_studio_runtime import _font_path


THEMES = {
    "neon_dark": ["#131426", "#21223b", "#faf7ff", "#bdc0df", "#c4a1ff", "#73e7ce"],
    "pastel_pink": ["#fff3f6", "#ffe1eb", "#492d40", "#714659", "#a93265", "#855b94"],
    "cyber_cyan": ["#09202a", "#123440", "#f0fcff", "#abced7", "#64e2e9", "#f6bd77"],
    "warm_cream": ["#fff6e5", "#f5e5cc", "#422f28", "#715749", "#ac482e", "#547155"],
}


def _string(value, maximum):
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ValueError("工坊模板文字格式或长度无效")
    return value.strip()


def _items(items, template, chart):
    if items is None and template not in ("comparison", "chart"):
        return []
    if not isinstance(items, (list, tuple)) or len(items) > 8:
        raise ValueError("模板数据须为至多 8 项的列表")
    if template == "comparison" and not 2 <= len(items) <= 4:
        raise ValueError("请提供两到四项对比数据")
    if template == "chart" and not items:
        raise ValueError("请提供图表数据")
    result = []
    for item in items:
        if isinstance(item, str):
            item = {"label": item}
        if not isinstance(item, dict):
            raise ValueError("模板数据项无效")
        label = _string(item.get("label", item.get("name", item.get("title", ""))), 40)
        description = _string(item.get("text", item.get("description", "")), 80)
        value = item.get("value", item.get("score"))
        if not label or (template == "chart" and value is None):
            raise ValueError("模板数据缺少标签或数值")
        if value is not None:
            if (isinstance(value, bool) or not isinstance(value, (float, int))
                    or abs(value) > 1e9 or not math.isfinite(value)):
                raise ValueError("模板数据的数值无效")
        result.append({"label": label, "value": value, "text": description})
    if template == "chart" and chart == "pie":
        if min(i["value"] for i in result) < 0 or not any(i["value"] for i in result):
            raise ValueError("饼图数据须非负且总和大于零")
    return result


def _paint(spec, font_path):
    # This function executes inside the child, with no access to the application.
    from PIL import Image, ImageDraw, ImageFont
    bg, panel, fg, muted, accent, second = spec["palette"]
    page = Image.new("RGB", (1000, 640), bg)
    draw = ImageDraw.Draw(page)
    fonts = {}

    def font(size):
        if size not in fonts:
            try:
                fonts[size] = ImageFont.truetype(font_path or "DejaVuSans.ttf", size)
            except OSError:
                try:
                    fonts[size] = ImageFont.load_default(size=size)
                except TypeError:
                    fonts[size] = ImageFont.load_default()
        return fonts[size]

    def lines(value, size, width, maximum):
        face = font(size)
        try:
            face.getbbox(value[:100])
        except UnicodeEncodeError:
            value = value.encode("latin-1", "replace").decode("latin-1")
        wrapped = []
        for part in value.splitlines():
            line = ""
            for char in part:
                if line and draw.textlength(line + char, font=face) > width:
                    wrapped.append(line)
                    line = ""
                line += char
            wrapped.append(line)
        if len(wrapped) > maximum:
            last = wrapped[maximum - 1]
            while last and draw.textlength(last + "...", font=face) > width:
                last = last[:-1]
            wrapped = wrapped[:maximum - 1] + [last + "..."]
        return wrapped

    def text(x, y, value, size, color, width, maximum=1):
        for line in lines(value, size, width, maximum):
            draw.text((x, y), line, font=font(size), fill=color, anchor="lt")
            y += int(size * 1.35)
        return y

    kind = spec["template"]
    items = spec["items"]
    headline, body, footer = spec["title"], spec["text"], spec["caption"]
    if kind in ("card", "meme") and not body:
        if footer:
            body, footer = footer, ""
        else:
            body, headline = headline, ""
    draw.rounded_rectangle((34, 32, 966, 608), radius=30, fill=panel)
    draw.rounded_rectangle((65, 60, 112, 68), radius=4, fill=accent)
    text(65, 88, headline, 42, fg, 870, 1)
    if kind == "card":
        draw.line((68, 186, 68, 483), fill=accent, width=5)
        wrapped = lines(body, 34, 810, 6)
        text(98, max(184, 332 - len(wrapped) * 23), "\n".join(wrapped), 34, fg, 810, 6)
    elif kind == "meme":
        draw.polygon([(185, 447), (163, 508), (256, 447)], fill=accent)
        draw.rounded_rectangle((78, 171, 920, 461), radius=38, fill=accent)
        wrapped = lines(body, 46, 750, 4)
        text(124, max(205, 330 - len(wrapped) * 31), "\n".join(wrapped), 46, bg, 750, 4)
    elif kind == "comparison":
        width = 860 / len(items)
        for n, item in enumerate(items):
            x = round(70 + n * width)
            ink = accent if n % 2 == 0 else second
            draw.rounded_rectangle((x, 179, x + width - 12, 496), radius=17, fill=bg)
            text(x + 18, 207, item["label"], 25, fg, width - 49, 2)
            if item["value"] is not None:
                text(x + 18, 304, f"{item['value']:g}", 42, ink, width - 49)
            text(x + 18, 387, item["text"], 20, muted, width - 49, 3)
    else:
        values = [i["value"] for i in items]
        chart = spec["chart_type"]
        low, high = min(0, min(values)), max(0, max(values))
        span = high - low or 1
        if chart == "bar":
            step = min(59, 341 / len(items))
            origin = 279 - low * 531 / span
            for n, item in enumerate(items):
                y = round(175 + n * step)
                end = origin + item["value"] * 531 / span
                text(68, y + 3, item["label"], 20, fg, 188)
                draw.rectangle((min(origin, end), y + 4, max(origin, end), y + 21),
                               fill=second if end < origin else accent)
                text(830, y + 2, f"{item['value']:g}", 20, muted, 105)
        elif chart == "line":
            points = [(104 + i * 788 / max(1, len(values) - 1),
                       453 - (v - low) * 244 / span) for i, v in enumerate(values)]
            draw.line((92, 454, 914, 454), fill=muted, width=2)
            if len(points) > 1:
                draw.line(points, fill=accent, width=5)
            for (x, y), item in zip(points, items):
                draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=second)
                text(x - 18, y - 29, f"{item['value']:g}", 17, fg, 91)
                text(x - 25, 475, item["label"], 17, muted, min(140, 765 / len(items)), 2)
        else:
            colors = [accent, second, "#e68a75", "#87adb9", "#dfb45b", "#84aa83", "#9f89bf", "#cb93ae"]
            start = -90
            for n, item in enumerate(items):
                end = start + item["value"] * 360 / sum(values)
                if end > start:
                    draw.pieslice((94, 172, 422, 500), start, end, fill=colors[n])
                y = 185 + n * 39
                draw.ellipse((485, y + 2, 497, y + 14), fill=colors[n])
                text(516, y, item["label"], 20, fg, 279)
                text(813, y, f"{item['value']:g}", 19, muted, 115)
                start = end
    if footer:
        draw.line((66, 526, 934, 526), fill=muted, width=1)
        text(67, 545, footer, 19, muted, 858, 2)
    page.save("card.png", format="PNG")


def render_card_in_run(runtime, run_dir, *, template="card", theme="neon_dark", title="",
                       caption="", text="", items=None, chart_type="bar", guest=False):
    if template not in ("card", "comparison", "chart", "meme") or theme not in THEMES:
        raise ValueError("工坊模板或主题无效")
    if chart_type not in ("bar", "line", "pie"):
        raise ValueError("图表类型无效")
    spec = {"template": template, "palette": THEMES[theme], "chart_type": chart_type,
            "title": _string(title, 160), "caption": _string(caption, 500),
            "text": _string(text, 1200), "items": _items(items, template, chart_type)}
    return runtime._execute(run_dir, {"operation": "render", "spec": spec, "font_path": _font_path(),
                                      "program": inspect.getsource(_paint) + "\n_paint(spec, font_path)"},
                            guest)
