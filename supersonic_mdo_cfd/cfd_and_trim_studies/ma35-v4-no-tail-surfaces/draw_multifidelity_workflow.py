"""Export a proposed two-stage optimization loop as PNG and diagrams.net XML."""

from math import hypot
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo


OUTPUT = Path(__file__).resolve().parent
FONTS = Path("C:/Windows/Fonts")
WIDTH, HEIGHT, SCALE = 1200, 695, 3
NAVY, BLUE, INK = "#082456", "#214886", "#122743"
LIGHT, BORDER, WHITE = "#EAF0F8", "#9EB1CC", "#FFFFFF"
ACCENT, ACCENT_FILL = "#9F392A", "#FBF1EF"

image = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), WHITE)
draw = ImageDraw.Draw(image)
document = ET.Element("mxfile")
page = ET.SubElement(document, "diagram", id="multifidelity", name="多保真度优化流程")
graph = ET.SubElement(page, "mxGraphModel", page="1", pageWidth=str(WIDTH),
                      pageHeight=str(HEIGHT), grid="0")
root = ET.SubElement(graph, "root")
ET.SubElement(root, "mxCell", id="0")
ET.SubElement(root, "mxCell", id="1", parent="0")
node_bounds = {}


def vertex(name, bounds, *, value="", style, parent="1"):
    x, y, width, height = bounds
    if parent != "1":
        parent_x, parent_y, _, _ = node_bounds[parent]
        x, y = x - parent_x, y - parent_y
        style += "connectable=0;part=1;"
    else:
        node_bounds[name] = bounds
    cell = ET.SubElement(root, "mxCell", id=name, parent=parent, vertex="1",
                         value=value, style=style)
    ET.SubElement(cell, "mxGeometry", {"as": "geometry", "x": str(x), "y": str(y),
                                     "width": str(width), "height": str(height)})


def shape(name, bounds, fill, stroke, *, diamond=False, parent="1"):
    x, y, width, height = bounds
    if diamond:
        points = [(x + width / 2, y), (x + width, y + height / 2),
                  (x + width / 2, y + height), (x, y + height / 2)]
        draw.polygon([(px * SCALE, py * SCALE) for px, py in points],
                     fill=fill, outline=stroke, width=2 * SCALE)
    else:
        draw.rectangle(tuple(p * SCALE for p in (x, y, x + width, y + height)),
                       fill=fill, outline=stroke, width=2 * SCALE)
    vertex(name, bounds, parent=parent, style=f"{'rhombus;' if diamond else ''}rounded=0;"
                               f"fillColor={fill};strokeColor={stroke};strokeWidth=2;")


def text(name, bounds, label, size=22, *, bold=False, color=INK, parent="1"):
    x, y, width, height = bounds
    font = ImageFont.truetype(str(FONTS / ("msyhbd.ttc" if bold else "msyh.ttc")), size * SCALE)
    assert font.getlength(label) <= width * SCALE, label
    draw.text(((x + width / 2) * SCALE, (y + height / 2) * SCALE),
              label, font=font, fill=color, anchor="mm")
    vertex(name, bounds, value=label, parent=parent,
           style="text;html=0;align=center;verticalAlign=middle;"
           f"spacing=0;fontFamily=Microsoft YaHei;fontSize={size};fontStyle={int(bold)};"
           f"fontColor={color};")


def arrow(name, source, target, points, color=BLUE, *, head=True):
    draw.line([(x * SCALE, y * SCALE) for x, y in points], fill=color, width=2 * SCALE)
    if head:
        (a, b), (x, y) = points[-2:]
        length = hypot(x - a, y - b)
        dx, dy = (x - a) / length, (y - b) / length
        triangle = [(x, y), (x - 10 * dx - 5 * dy, y - 10 * dy + 5 * dx),
                    (x - 10 * dx + 5 * dy, y - 10 * dy - 5 * dx)]
        draw.polygon([(px * SCALE, py * SCALE) for px, py in triangle], fill=color)
    end = "block" if head else "none"
    cell = ET.SubElement(root, "mxCell", id=name, parent="1", edge="1",
                         source=source, target=target,
                         style=f"endArrow={end};endFill=1;strokeColor={color};strokeWidth=2;")
    geometry = ET.SubElement(cell, "mxGeometry", {"as": "geometry", "relative": "1"})
    if len(points) > 2:
        waypoints = ET.SubElement(geometry, "Array", {"as": "points"})
        for px, py in points[1:-1]:
            ET.SubElement(waypoints, "mxPoint", x=str(px), y=str(py))
    for prefix, node, (px, py) in (("exit", source, points[0]), ("entry", target, points[-1])):
        x, y, w, h = node_bounds[node]
        cell.attrib["style"] += (
            f"{prefix}X={(px-x)/w:.6g};{prefix}Y={(py-y)/h:.6g};{prefix}Perimeter=0;"
        )


for name, y in (("screening-return-junction", 493), ("geometry-return-junction", 184)):
    vertex(name, (51, y - 1, 2, 2), style="opacity=0;resizable=0;")


shape("optimizer", (404, 24, 392, 90), LIGHT, BORDER)
text("optimizer-title", (404, 31, 392, 44), "优化器生成候选", 29, bold=True, color=NAVY,
     parent="optimizer")
text("optimizer-detail", (404, 75, 392, 28), "输入设计变量、目标与约束", 19,
     parent="optimizer")

shape("geometry", (404, 148, 392, 72), LIGHT, BORDER)
text("geometry-label", (404, 148, 392, 72), "CST 几何重建与可行性检查", 25, bold=True,
     parent="geometry")
arrow("optimizer-geometry", "optimizer", "geometry", [(600, 114), (600, 148)])
text("stage-label", (611, 220, 225, 26), "通过，按当前阶段分流", 17, color=BLUE)

for name, x, title, middle, detail, outcome in (
    ("low", 133, "初期低保真筛选", "仅评估乘波体前体与机翼",
     "前体压力积分，机翼按速域选法", "按分部气动力指标筛选候选"),
    ("high", 693, "后期高保真优化", "当前构型的全机 CFD",
     "生成网格、求解并检查结果", "用有效结果评价目标与约束"),
):
    shape(name, (x, 271, 374, 135), "#F8FAFD", BORDER)
    shape(name + "-header", (x, 271, 374, 44), NAVY, NAVY, parent=name)
    text(name + "-title", (x, 271, 374, 44), title, 25, bold=True, color=WHITE, parent=name)
    text(name + "-method", (x + 10, 318, 354, 32), middle, 23, bold=True, parent=name)
    text(name + "-detail", (x + 10, 350, 354, 25), detail, 19, parent=name)
    text(name + "-outcome", (x + 10, 375, 354, 25), outcome, 19, parent=name)

arrow("geometry-low", "geometry", "low", [(600, 220), (600, 247), (320, 247), (320, 271)])
arrow("geometry-high", "geometry", "high", [(600, 220), (600, 247), (880, 247), (880, 271)])
shape("screening-gate", (174, 438, 292, 110), LIGHT, BLUE, diamond=True)
text("screening-gate-label", (202, 475, 236, 36), "初步筛选完成？", 23, bold=True,
     parent="screening-gate")
shape("final-gate", (734, 438, 292, 110), LIGHT, BLUE, diamond=True)
text("final-gate-label-1", (772, 463, 216, 32), "达到终止条件？", 21, bold=True,
     parent="final-gate")
text("final-gate-label-2", (772, 493, 216, 32), "收敛或预算用尽", 17, parent="final-gate")
arrow("low-check", "low", "screening-gate", [(320, 406), (320, 438)])
arrow("high-check", "high", "final-gate", [(880, 406), (880, 438)])

arrow("low-repeat", "screening-gate", "screening-return-junction", [(174, 493), (52, 493)],
      head=False)
arrow("low-return", "screening-return-junction", "geometry-return-junction", [(52, 493), (52, 184)],
      head=False)
arrow("geometry-return", "geometry-return-junction", "optimizer", [(52, 184), (52, 69), (404, 69)])
text("low-no-label", (67, 456, 105, 31), "否，继续筛选", 16, color=BLUE)
arrow("geometry-reject", "geometry", "geometry-return-junction", [(404, 184), (52, 184)])
text("geometry-reject-label", (139, 153, 178, 27), "几何检查未通过", 17, color=BLUE)
arrow("high-repeat", "final-gate", "optimizer", [(1026, 493), (1148, 493), (1148, 69), (796, 69)],
      color=ACCENT)
text("high-no-label", (1028, 456, 110, 31), "否，反馈结果", 16, color=ACCENT)
arrow("high-failure", "high", "final-gate", [(1067, 365), (1107, 365), (1107, 425),
                       (950, 425), (950, 464)], color=ACCENT)
text("high-failure-label", (1070, 322, 74, 40), "仅报失败", 16, color=ACCENT)

shape("switch", (178, 589, 284, 72), ACCENT_FILL, ACCENT)
text("switch-title", (178, 592, 284, 36), "将入选方案转入后期", 24, bold=True, color=ACCENT,
     parent="switch")
text("switch-detail", (178, 628, 284, 25), "以入选方案继续更新候选", 17, parent="switch")
arrow("promote", "screening-gate", "switch", [(320, 548), (320, 589)])
text("promote-label", (333, 552, 42, 32), "是", 17, color=BLUE)
arrow("switch-return", "switch", "screening-return-junction", [(178, 625), (52, 625), (52, 493)],
      color=ACCENT)

shape("result", (738, 589, 284, 72), LIGHT, BLUE)
text("result-title", (738, 592, 284, 36), "输出可行方案与 CFD 记录", 21,
     bold=True, color=NAVY, parent="result")
text("result-detail", (738, 628, 284, 25), "无可行解时报告原因", 17, parent="result")
arrow("finish", "final-gate", "result", [(880, 548), (880, 589)])
text("finish-label", (893, 552, 42, 32), "是", 17, color=BLUE)

ET.indent(document)
ET.ElementTree(document).write(OUTPUT / "ma35-multifidelity-optimization.drawio",
                               encoding="utf-8", xml_declaration=True)
info = PngInfo()
info.add_text("Description", "Proposed two-stage optimization loop, adapted from "
              "the iteration structure of Fig. 17 in Guo et al. The CFD stage is planned.")
image.save(OUTPUT / "ma35-multifidelity-optimization.png", dpi=(300, 300), pnginfo=info)
