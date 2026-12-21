"""Generate the GA workflow as a native Draw.io diagram and a slide-ready PNG."""

from html import escape
from math import hypot
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


OUTPUT = Path(__file__).resolve().parent / "ma35-ga-optimization-workflow"
WIDTH, HEIGHT, SCALE = 1460, 755, 3
NAVY, BLUE, INK = "#082456", "#214886", "#122743"
LIGHT, BORDER, WHITE = "#EAF0F8", "#9EB1CC", "#FFFFFF"
RED, RED_LIGHT = "#9F392A", "#FBF1EF"
FONT_DIR = Path("C:/Windows/Fonts")

image = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), WHITE)
draw = ImageDraw.Draw(image)
document = ET.Element("mxfile")
page = ET.SubElement(document, "diagram", id="ga-workflow", name="多保真度优化流程")
model = ET.SubElement(page, "mxGraphModel", page="1", pageWidth=str(WIDTH),
                      pageHeight=str(HEIGHT), grid="0")
root = ET.SubElement(model, "root")
ET.SubElement(root, "mxCell", id="0")
ET.SubElement(root, "mxCell", id="1", parent="0")
bounds = {}


def pixels(points):
    return [(x * SCALE, y * SCALE) for x, y in points]


def write_text(x, y, text, size, color, max_width, *, bold=False):
    font = ImageFont.truetype(str(FONT_DIR / ("msyhbd.ttc" if bold else "msyh.ttc")), size * SCALE)
    assert font.getlength(text) <= max_width * SCALE, text
    draw.text((x * SCALE, y * SCALE), text, fill=color, font=font, anchor="mm")


def node(id_, box, title, *details, diamond=False, header=False, highlight=False):
    x, y, w, h = bounds[id_] = box
    fill, line = (NAVY, NAVY) if header else (RED_LIGHT, RED) if highlight else (LIGHT, BORDER)
    color = WHITE if header else RED if highlight else INK
    size = 25 if header else 23
    spacing = 25
    if diamond:
        line = BLUE
        outline = [(x + w/2, y), (x + w, y + h/2), (x + w/2, y + h), (x, y + h/2)]
        draw.polygon(pixels(outline), fill=fill, outline=line, width=2 * SCALE)
    else:
        draw.rectangle(pixels([(x, y), (x + w, y + h)]), fill=fill, outline=line, width=2*SCALE)
    center_y = y + h/2 - len(details) * spacing/2
    write_text(x + w/2, center_y, title, size, color, w - 22, bold=True)
    for index, detail in enumerate(details, 1):
        write_text(x + w/2, center_y + index * spacing, detail, 17, color, w - 22)
    detail_html = "".join(f'<div style="font-size:17px">{escape(item)}</div>' for item in details)
    label = f'<div style="font-size:{size}px;font-weight:bold">{escape(title)}</div>{detail_html}'
    style = f"{'rhombus;' if diamond else ''}rounded=0;html=1;whiteSpace=nowrap;"
    style += (f"fillColor={fill};strokeColor={line};strokeWidth=2;fontColor={color};"
              "fontFamily=Microsoft YaHei;verticalAlign=middle;align=center;")
    cell = ET.SubElement(root, "mxCell", id=id_, parent="1", vertex="1", value=label, style=style)
    ET.SubElement(cell, "mxGeometry", x=str(x), y=str(y), width=str(w), height=str(h),
                  attrib={"as": "geometry"})


def arrow(id_, source, target, points, color=BLUE, label=""):
    draw.line(pixels(points), fill=color, width=2 * SCALE)
    (px, py), (x, y) = points[-2:]
    distance = hypot(x - px, y - py)
    dx, dy = (x - px)/distance, (y - py)/distance
    draw.polygon(pixels([(x, y), (x - 11*dx - 5*dy, y - 11*dy + 5*dx),
                         (x - 11*dx + 5*dy, y - 11*dy - 5*dx)]), fill=color)
    style = (f"rounded=0;endArrow=block;endFill=1;strokeWidth=2;strokeColor={color};"
             f"fontColor={color};fontSize=17;fontFamily=Microsoft YaHei;labelBackgroundColor={WHITE};")
    for key, node_id, (px, py) in [("exit", source, points[0]), ("entry", target, points[-1])]:
        bx, by, bw, bh = bounds[node_id]
        style += f"{key}X={(px-bx)/bw:.6g};{key}Y={(py-by)/bh:.6g};{key}Perimeter=0;"
    cell = ET.SubElement(root, "mxCell", id=id_, parent="1", edge="1", source=source,
                         target=target, value=label, style=style)
    geometry = ET.SubElement(cell, "mxGeometry", relative="1", attrib={"as": "geometry"})
    if points[1:-1]:
        waypoints = ET.SubElement(geometry, "Array", attrib={"as": "points"})
        for px, py in points[1:-1]:
            ET.SubElement(waypoints, "mxPoint", x=str(px), y=str(py))
    if label:
        ox, oy = (19, 0) if x == points[0][0] and len(points) == 2 else (0, -17)
        ET.SubElement(geometry, "mxPoint", x=str(ox), y=str(oy), attrib={"as": "offset"})
        write_text((points[0][0] + x)/2 + ox, (points[0][1] + y)/2 + oy,
                   label, 17, color, 34)


node("screen-phase", (28, 33, 320, 58), "低保真初筛", header=True)
node("ga-phase", (422, 33, 620, 58), "遗传算法优化", header=True)
node("cfd-phase", (1110, 33, 322, 58), "高保真 CFD 验证", header=True)

node("sampling", (28, 154, 320, 82), "生成候选样本", "Ma35v4 基准与设计变量")
node("screen-aero", (28, 300, 320, 111), "评估乘波体前体与机翼",
     "前体压力积分", "机翼按来流速域选用方法")
node("shortlist", (28, 473, 320, 84), "筛选入选方案", "按几何约束与分部气动指标筛选")

node("population", (422, 125, 420, 72), "初始化种群", "将入选方案作为种群种子")
node("rebuild", (422, 234, 420, 66), "重建 CST 几何")
node("fitness", (422, 340, 420, 110), "检查约束并计算适应度",
     "可行方案用低保真气动指标评分", "不满足约束的候选降级")
node("stop", (457, 480, 350, 112), "达到终止条件？", "收敛或达到代数上限", diamond=True)
node("breed", (865, 494, 177, 84), "生成新一代", "选择、交叉、变异", highlight=True)
node("candidate", (422, 643, 420, 77), "输出最优可行候选", "无可行候选时报告原因")

node("mesh", (1110, 145, 322, 92), "重建全机并生成网格", "统一工况与气动参考量")
node("solve", (1110, 291, 322, 92), "执行高保真 CFD", "检查网格及求解收敛性")
node("review", (1110, 437, 322, 92), "复核气动目标与约束", "比较气动力与力矩并记录偏差")
node("verdict", (1110, 583, 322, 94), "输出验证结论", "报告是否通过及原因")

arrow("sampling-screen", "sampling", "screen-aero", [(188, 236), (188, 300)])
arrow("aero-shortlist", "screen-aero", "shortlist", [(188, 411), (188, 473)])
arrow("seed-population", "shortlist", "population", [(348, 515), (376, 515), (376, 161), (422, 161)])
arrow("population-rebuild", "population", "rebuild", [(632, 197), (632, 234)])
arrow("rebuild-fitness", "rebuild", "fitness", [(632, 300), (632, 340)])
arrow("fitness-stop", "fitness", "stop", [(632, 450), (632, 480)])
arrow("stop-breed", "stop", "breed", [(807, 536), (865, 536)], RED, "否")
arrow("next-generation", "breed", "rebuild", [(1042, 536), (1057, 536), (1057, 267), (842, 267)], RED)
arrow("stop-candidate", "stop", "candidate", [(632, 592), (632, 643)], label="是")
arrow("candidate-mesh", "candidate", "mesh", [(842, 681.5), (1083, 681.5), (1083, 191), (1110, 191)])
arrow("mesh-solve", "mesh", "solve", [(1271, 237), (1271, 291)])
arrow("solve-review", "solve", "review", [(1271, 383), (1271, 437)])
arrow("review-verdict", "review", "verdict", [(1271, 529), (1271, 583)])

ET.indent(document)
ET.ElementTree(document).write(OUTPUT.with_suffix(".drawio"), encoding="utf-8", xml_declaration=True)
image.save(OUTPUT.with_suffix(".png"), dpi=(300, 300))
