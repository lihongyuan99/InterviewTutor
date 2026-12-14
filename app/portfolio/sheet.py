"""Local printable one-pager from explicitly chosen, reviewed diagram facts."""

from html import escape
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.prep import store

WIDTH = 794
HEIGHT = 1123
LEFT = 56
CONTENT = WIDTH - LEFT * 2
FONT = "Inter, PingFang SC, Hiragino Sans GB, Microsoft YaHei, Arial, sans-serif"
INK = "#172e2b"
MUTED = "#48625b"


class SheetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    card_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    title: str = Field(min_length=2, max_length=52)
    modules: list[int] = Field(min_length=1, max_length=6)
    uncertainties: list[int] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_selection(self):
        if not clean_line(self.title) or any(
            len(indices) != len(set(indices)) or any(i < 0 for i in indices)
            for indices in (self.modules, self.uncertainties)
        ):
            raise ValueError("请检查一页纸标题和选择项")
        return self


def clean_line(value: str) -> str:
    # Normal spaces, no XML-invalid or bidirectional-control characters.
    return " ".join("".join(c if not unicodedata.category(c).startswith("C") else " " for c in value).split())


def _width(text: str, font_size: int) -> float:
    # Conservative layout that works without server-installed CJK fonts.
    return sum(font_size if unicodedata.east_asian_width(c) in {"F", "W", "A"} else font_size * .68
               for c in text)


def _wrap(text: str, font_size: int, width: int) -> list[str]:
    """Do not truncate confirmed evidence. Break long words only when required."""
    lines = []
    line = ""
    for word in clean_line(text).split(" "):
        combined = f"{line} {word}".strip()
        if _width(combined, font_size) <= width:
            line = combined
            continue
        if line:
            lines.append(line)
            line = ""
        for char in word:
            if _width(line + char, font_size) > width:
                lines.append(line)
                line = ""
            line += char
    if line:
        lines.append(line)
    return lines


def _text(x, y, value, *, size=16, color=INK, weight=400):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}">{escape(value)}</text>')


def _block(svg, x, y, values, *, size=16, leading=24, color=INK, weight=400):
    for line in values:
        svg.append(_text(x, y, line, size=size, color=color, weight=weight))
        y += leading
    return y


def select(spec: SheetSpec, confirmed: dict) -> tuple[list[dict], list[str]]:
    modules, limits = confirmed["modules"], confirmed["uncertainties"]
    if any(i >= len(modules) for i in spec.modules) or any(i >= len(limits) for i in spec.uncertainties):
        raise store.PrepError("题卡内容已变化，请重新打开题卡后选择", 409)
    subset = [
        {"label": clean_line(modules[i]["label"]), "evidence": clean_line(modules[i]["evidence"])}
        for i in sorted(spec.modules)
    ]
    limits_subset = [clean_line(limits[i]) for i in sorted(spec.uncertainties)]
    if any(not item["label"] or not item["evidence"] for item in subset) or not all(limits_subset):
        raise store.PrepError("选中条目包含空事实，请先返回架构题卡核对", 422)
    return subset, limits_subset


def render_document(document: dict) -> str:
    title = document["title"]
    modules, limits = document["modules"], document["uncertainties"]

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img">',
        f'<title>{escape(title)}：架构一页纸</title>',
        '<desc>只包含用户选定的已确认事实与尚未确认项，不补画连接。</desc>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f9faf7"/>',
        f'<g font-family="{FONT}">',
        '<rect x="56" y="59" width="32" height="4" rx="2" fill="#0c806a"/>',
        _text(98, 66, "架构一页纸   /   ARCHITECTURE BRIEF", size=13, color="#166753", weight=700),
    ]
    y = _block(parts, LEFT, 116, _wrap(title, 35, CONTENT), size=35, leading=44, weight=700)
    parts.append(_text(LEFT, y + 5, "以下只包含从已确认题卡中选取的事实。未在依据里写明的连线不会补画。", size=14, color=MUTED))
    y += 48
    parts.append(_text(LEFT, y, "01   已确认组件及可见依据", size=18, weight=700))
    y += 16
    for num, item in enumerate(modules, 1):
        titles = _wrap(item["label"], 17, CONTENT - 91)
        rows = _wrap(item["evidence"], 15, CONTENT - 91)
        inner_height = 25 + len(titles) * 23 + len(rows) * 21
        parts.append(f'<rect x="{LEFT}" y="{y}" width="{CONTENT}" height="{inner_height}" rx="12" fill="#ffffff" stroke="#cddbd4"/>')
        parts.append(_text(LEFT + 20, y + 27, f"{num:02d}", size=13, color="#166753", weight=700))
        next_y = _block(parts, LEFT + 57, y + 26, titles, size=17, leading=23, weight=700)
        _block(parts, LEFT + 57, next_y + 1, rows, size=15, leading=21, color=MUTED)
        y += inner_height + 8

    y += 28
    parts.append(_text(LEFT, y, "02   尚未确认", size=18, weight=700))
    y += 24
    if limits:
        for limit in limits:
            parts.append(_text(LEFT + 3, y, "•", size=16, color="#a0651e"))
            y = _block(parts, LEFT + 22, y, _wrap(limit, 15, CONTENT - 30), size=15, leading=22, color=MUTED)
    else:
        y = _block(parts, LEFT, y, ["此页未选入不确定项；不代表其余流程已经确认。"], size=15, color=MUTED)

    if y > HEIGHT - 86:
        raise store.PrepError("当前内容超过一页。请少选几条组件或不确定项；已确认的文字不会被自动截断。", 422)
    parts.extend([
        f'<line x1="{LEFT}" x2="{WIDTH-LEFT}" y1="1056" y2="1056" stroke="#cbd7d1"/>',
        _text(LEFT, 1080, "仅基于已确认题卡 · 本机排版 · 未使用生成模型", size=12, color=MUTED),
        _text(WIDTH-86, 1080, "1 / 1", size=12, color=MUTED),
        "</g></svg>",
    ])
    return "".join(parts)


def printable(svg: str) -> str:
    """One static A4 document. No script, remotely hosted font, or user HTML."""
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">'
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">"""
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>架构一页纸 · 打印版</title><style>'
        '@page{size:A4 portrait;margin:0}body{margin:0;background:#eef3ef}'
        'main{max-width:210mm;margin:auto}svg{width:100%;height:auto;display:block}'
        '@media print{body{background:white;-webkit-print-color-adjust:exact;print-color-adjust:exact}'
        'main,svg{width:210mm;height:297mm;max-width:none}}'
        '</style></head><body><main>' + svg + '</main></body></html>'
    )
