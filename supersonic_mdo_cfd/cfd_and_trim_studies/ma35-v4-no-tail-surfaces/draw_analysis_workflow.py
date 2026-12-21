"""Export a reporting diagram as PNG and editable diagrams.net XML."""

from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


OUTPUT = Path(__file__).resolve().parent
FONT_FOLDER = Path("C:/Windows/Fonts")
WIDTH, HEIGHT, SCALE = 880, 574, 3
NAVY = "#082456"
BLUE = "#214886"
INK = "#122743"
MUTED = "#405672"
LIGHT = "#EAF0F8"
BORDER = "#B6C6DB"
WHITE = "#FFFFFF"

image = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), WHITE)
draw = ImageDraw.Draw(image)
document = ET.Element("mxfile")
tab = ET.SubElement(document, "diagram", id="ma35-workflow", name="建模与分析")
model = ET.SubElement(tab, "mxGraphModel", page="1", pageWidth=str(WIDTH),
                      pageHeight=str(HEIGHT), grid="0")
root = ET.SubElement(model, "root")
ET.SubElement(root, "mxCell", id="0")
ET.SubElement(root, "mxCell", id="1", parent="0")


def vertex(name, bounds, value, style):
    x, y, w, h = bounds
    cell = ET.SubElement(root, "mxCell", id=name, value=value, vertex="1",
                         parent="1", style=style)
    ET.SubElement(cell, "mxGeometry", {"as": "geometry", "x": str(x), "y": str(y),
                                     "width": str(w), "height": str(h)})


def rectangle(name, bounds, fill, stroke=None):
    x, y, w, h = bounds
    draw.rectangle(tuple(value * SCALE for value in (x, y, x + w, y + h)),
                   fill=fill, outline=stroke, width=SCALE)
    vertex(name, bounds, "", f"rounded=0;fillColor={fill};strokeColor={stroke or 'none'};")


def text(name, bounds, label, font_size, color, *, bold=False, align="center"):
    x, y, w, h = bounds
    font = ImageFont.truetype(str(FONT_FOLDER / ("msyhbd.ttc" if bold else "msyh.ttc")),
                              font_size * SCALE)
    horizontal = x if align == "left" else x + w / 2
    draw.text((horizontal * SCALE, (y + h / 2) * SCALE), label, font=font, fill=color,
              anchor="lm" if align == "left" else "mm")
    assert font.getlength(label) <= w * SCALE, label
    vertex(name, bounds, label, f"text;html=0;align={align};verticalAlign=middle;"
           f"spacing=0;fontFamily=Microsoft YaHei;fontSize={font_size};"
           f"fontColor={color};fontStyle={int(bold)};")


def arrow(name, start, end, bends):
    points = (start, *bends, end)
    draw.line([(x * SCALE, y * SCALE) for x, y in points], fill=BLUE, width=2 * SCALE)
    x, y = end
    draw.polygon([(x * SCALE, y * SCALE), ((x - 5) * SCALE, (y - 9) * SCALE),
                  ((x + 5) * SCALE, (y - 9) * SCALE)], fill=BLUE)
    edge = ET.SubElement(root, "mxCell", id=name, parent="1", edge="1",
                         style=f"endArrow=block;endFill=1;strokeColor={BLUE};strokeWidth=2;")
    geometry = ET.SubElement(edge, "mxGeometry", {"as": "geometry", "relative": "1"})
    for key, (px, py) in (("sourcePoint", start), ("targetPoint", end)):
        ET.SubElement(geometry, "mxPoint", {"as": key, "x": str(px), "y": str(py)})
    waypoints = ET.SubElement(geometry, "Array", {"as": "points"})
    for px, py in bends:
        ET.SubElement(waypoints, "mxPoint", x=str(px), y=str(py))


rectangle("input", (100, 24, 680, 108), LIGHT, BORDER)
text("input-title", (100, 38, 680, 42), "基准几何与设计参数", 30, NAVY, bold=True)
text("input-detail", (100, 83, 680, 35), "OpenVSP 基准 · CST 参数 · 货舱包络", 22, MUTED)

arrow("geometry-arrow", (440, 132), (226, 192), ((440, 162), (226, 162)))
arrow("analysis-arrow", (440, 132), (654, 192), ((440, 162), (654, 162)))

lanes = (
    ("geometry", 26, "全机几何建模", (
        ("参数化重建", "前体、机身、翼身融合段与主翼"),
        ("几何检查与导出", "检查外壳闭合性和货舱包络"),
    ), "外表面网格与几何检查记录"),
    ("analysis", 454, "分部气动评估", (
        ("前体压力积分", "独立估算前体压力载荷"),
        ("RCAIDE 机翼分析", "亚声速采用 VLM，超声速待对标"),
    ), "统一参考量下的分部结果与状态"),
)
for key, x, title, steps, outcome in lanes:
    rectangle(f"{key}-panel", (x, 192, 400, 355), "#F8FAFD", BORDER)
    rectangle(f"{key}-heading", (x, 192, 400, 67), NAVY)
    text(f"{key}-title", (x, 192, 400, 67), title, 30, WHITE, bold=True)
    for idx, (heading, detail) in enumerate(steps):
        y = 275 + idx * 99
        text(f"{key}-{idx}-heading", (x + 24, y, 352, 38), heading, 25, INK,
             bold=True, align="left")
        text(f"{key}-{idx}-detail", (x + 24, y + 42, 352, 29), detail, 21, MUTED, align="left")
    rectangle(f"{key}-output", (x + 1, 478, 398, 68), LIGHT)
    text(f"{key}-outcome", (x + 10, 478, 380, 68), outcome, 22, BLUE, bold=True)

ET.indent(document)
ET.ElementTree(document).write(OUTPUT / "ma35-rcaide-workflow.drawio",
                               encoding="utf-8", xml_declaration=True)
image.save(OUTPUT / "ma35-rcaide-workflow.png", dpi=(300, 300))
